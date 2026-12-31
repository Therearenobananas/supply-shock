"""The simulation engine.

A week at a time: demand arrives, stock is sold, orders placed weeks ago
arrive, holding and capital costs are charged, and a reorder goes out if the
inventory position has fallen to the reorder point. Orders are limited by
supplier capacity and lane capacity, which is where the shocks bite. Whatever
capacity refuses waits as an open order and ships as soon as there is room,
the way a real purchase order behaves.

Demand and shock severity are drawn once per trial and then reused by every
intervention, so comparing two runs compares the intervention and not the
weather.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .model import Company, ConfigError, Product
from .responses import Response
from .shocks import Effects, Shock, ShockInstance, effects_for_week, resolve_target


# --------------------------------------------------------------------------
# Trials
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Trial:
    """One draw of the future: a demand series and a severity for each shock."""

    seed: int
    demand: Dict[str, List[int]]
    shocks: Tuple[ShockInstance, ...]


def draw_trial(company: Company, shocks: Sequence[Shock], rng: random.Random) -> Trial:
    instances = tuple(shock.draw(rng) for shock in shocks)
    target_cache: Dict[str, Tuple[List[str], List[str]]] = {}
    demand: Dict[str, List[int]] = {}
    for product in company.products:
        series: List[int] = []
        for week in range(company.horizon_weeks):
            seasonal = 1.0
            if product.seasonality:
                seasonal = product.seasonality[week % len(product.seasonality)]
            surge = effects_for_week(instances, week, company, target_cache).demand_multiplier
            noise = max(rng.gauss(1.0, product.demand_cv), 0.05)
            series.append(max(0, int(round(product.weekly_demand * seasonal * surge * noise))))
        demand[product.id] = series
    return Trial(seed=rng.randrange(2**31), demand=demand, shocks=instances)


# --------------------------------------------------------------------------
# Results
# --------------------------------------------------------------------------


@dataclass
class ProductOutcome:
    product_id: str
    demand: int = 0
    sold: int = 0
    lost: int = 0
    revenue: float = 0.0
    purchase: float = 0.0
    freight: float = 0.0
    holding: float = 0.0
    stockout: float = 0.0
    capital: float = 0.0
    units_ordered: int = 0
    expedited_units: int = 0
    stockout_weeks: int = 0
    inventory_end: List[int] = field(default_factory=list)

    @property
    def landed_cost(self) -> float:
        return self.purchase + self.freight

    @property
    def fill_rate(self) -> float:
        return self.sold / self.demand if self.demand else 1.0

@dataclass
class Result:
    products: Dict[str, ProductOutcome]
    one_time_cost: float = 0.0
    ongoing_cost: float = 0.0
    horizon_weeks: int = 52
    plan_ids: Tuple[str, ...] = ()

    @property
    def purchase(self) -> float:
        return sum(p.purchase for p in self.products.values())

    @property
    def freight(self) -> float:
        return sum(p.freight for p in self.products.values())

    @property
    def holding(self) -> float:
        return sum(p.holding for p in self.products.values())

    @property
    def stockout(self) -> float:
        return sum(p.stockout for p in self.products.values())

    @property
    def capital(self) -> float:
        return sum(p.capital for p in self.products.values())

    @property
    def total_cost(self) -> float:
        return (
            self.purchase
            + self.freight
            + self.holding
            + self.stockout
            + self.capital
            + self.one_time_cost
            + self.ongoing_cost
        )

    @property
    def revenue(self) -> float:
        return sum(p.revenue for p in self.products.values())

    @property
    def demand(self) -> int:
        return sum(p.demand for p in self.products.values())

    @property
    def sold(self) -> int:
        return sum(p.sold for p in self.products.values())

    @property
    def lost(self) -> int:
        return sum(p.lost for p in self.products.values())

    @property
    def fill_rate(self) -> float:
        return self.sold / self.demand if self.demand else 1.0

    @property
    def weeks_in_stock(self) -> float:
        if not self.horizon_weeks:
            return 1.0
        worst = max((p.stockout_weeks for p in self.products.values()), default=0)
        return 1.0 - worst / self.horizon_weeks


# --------------------------------------------------------------------------
# Sources: where an order goes this week
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Source:
    supplier_id: str
    lane_id: str
    weight: float
    air: bool = False
    air_lead_weeks: int = 0
    air_freight_multiplier: float = 1.0
    air_capacity: int = 0


@dataclass
class _ProductState:
    on_hand: int
    reorder_point: int
    order_quantity: int
    pipeline: List[Tuple[int, int]] = field(default_factory=list)
    pending: List[Tuple["Source", int]] = field(default_factory=list)


def resolve_sources(
    company: Company,
    product: Product,
    plan: Sequence[Response],
    week: int,
    cover_weeks: float,
) -> List[Source]:
    """Work out where this product's orders go, given the active responses."""

    sources = [Source(product.supplier_id, product.lane_id, 1.0)]
    for response in plan:
        if response.product_id != product.id or not response.active_in(week):
            continue
        params = response.params
        if response.kind == "dual_source":
            share = float(params["share"])
            sources = [
                Source(s.supplier_id, s.lane_id, s.weight * (1.0 - share)) for s in sources
            ]
            sources.append(Source(str(params["supplier"]), str(params["lane"]), share))
        elif response.kind == "reroute":
            share = float(params["share"])
            from_lane = str(params["from_lane"])
            to_lane = str(params["to_lane"])
            rebuilt: List[Source] = []
            for source in sources:
                if source.lane_id == from_lane and not source.air:
                    rebuilt.append(
                        Source(source.supplier_id, from_lane, source.weight * (1.0 - share))
                    )
                    rebuilt.append(Source(source.supplier_id, to_lane, source.weight * share))
                else:
                    rebuilt.append(source)
            sources = rebuilt
        elif response.kind == "air_freight":
            if cover_weeks < float(params["trigger_cover_weeks"]):
                share = float(params["share"])
                rebuilt = []
                for source in sources:
                    if source.air:
                        rebuilt.append(source)
                        continue
                    rebuilt.append(
                        Source(source.supplier_id, source.lane_id, source.weight * (1.0 - share))
                    )
                    rebuilt.append(
                        Source(
                            source.supplier_id,
                            source.lane_id,
                            source.weight * share,
                            air=True,
                            air_lead_weeks=int(params["lead_time_weeks"]),
                            air_freight_multiplier=float(params["cost_multiplier"]),
                            air_capacity=int(params["max_units_per_week"]),
                        )
                    )
                sources = rebuilt
    return [s for s in sources if s.weight > 0]


# --------------------------------------------------------------------------
# The simulation
# --------------------------------------------------------------------------


def simulate(
    company: Company,
    trial: Trial,
    plan: Sequence[Response] = (),
    seed: int = 0,
) -> Result:
    """Run one trial of one company, optionally with a set of responses in place."""

    rng = random.Random(seed ^ 0x5EEDBEEF)
    target_cache: Dict[str, Tuple[List[str], List[str]]] = {}
    plan_by_product: Dict[str, List[Response]] = {p.id: [] for p in company.products}
    for response in plan:
        plan_by_product[response.product_id].append(response)

    outcomes = {p.id: ProductOutcome(p.id) for p in company.products}
    states = {
        p.id: _ProductState(
            on_hand=p.inventory.on_hand,
            reorder_point=p.inventory.reorder_point,
            order_quantity=p.inventory.order_quantity,
        )
        for p in company.products
    }
    one_time_cost = sum(r.setup_cost for r in plan)
    ongoing_cost = 0.0
    weekly_demand = {p.id: max(1.0, p.weekly_demand) for p in company.products}

    for week in range(company.horizon_weeks):
        effects = effects_for_week(trial.shocks, week, company, target_cache)
        supplier_used: Dict[str, int] = {}
        lane_used: Dict[str, int] = {}

        for product in company.products:
            state = states[product.id]
            outcome = outcomes[product.id]
            active = [r for r in plan_by_product[product.id] if r.active_in(week)]
            ongoing_cost += sum(r.ongoing_cost_per_week for r in active)

            # Open orders that capacity refused last week get another try.
            if state.pending:
                waiting: List[Tuple[Source, int]] = []
                for source, amount in state.pending:
                    placed = _place_one(
                        company, product, source, amount, week, effects, rng,
                        state, outcome, supplier_used, lane_used,
                    )
                    if placed < amount:
                        waiting.append((source, amount - placed))
                state.pending = waiting

            # Interventions that move stock on their activation week.
            for response in plan_by_product[product.id]:
                if week != response.activation_week:
                    continue
                if response.kind == "buffer_stock":
                    units = int(response.params["units"])
                    supplier = company.supplier(product.supplier_id)
                    lane = company.lane(product.lane_id)
                    unit_cost = company.unit_cost_for(product, supplier) * (
                        effects.supplier_cost_mult(supplier.id)
                    )
                    state.on_hand += units
                    outcome.purchase += units * unit_cost
                    outcome.freight += (
                        units * lane.freight_per_unit * effects.freight_mult(lane.id)
                    )
                    outcome.units_ordered += units
                elif response.kind == "prebuy":
                    _submit_order(
                        company, product, int(response.params["units"]), week,
                        effects, rng, state, outcome, supplier_used, lane_used,
                        resolve_sources(
                            company, product, plan_by_product[product.id], week, 0.0
                        ),
                    )

            # Stock that was ordered weeks ago arrives now.
            arriving = sum(qty for arrival, qty in state.pipeline if arrival <= week)
            if arriving:
                state.on_hand += arriving
                state.pipeline = [
                    (arrival, qty) for arrival, qty in state.pipeline if arrival > week
                ]

            # Sell what you can.
            demand = trial.demand[product.id][week]
            sold = min(state.on_hand, demand)
            lost = demand - sold
            state.on_hand -= sold
            outcome.demand += demand
            outcome.sold += sold
            outcome.lost += lost
            outcome.revenue += sold * product.unit_price
            outcome.stockout += lost * product.inventory.stockout_penalty_per_unit
            if lost > 0:
                outcome.stockout_weeks += 1

            # Hold it and pay for the cash tied up in it.
            outcome.holding += state.on_hand * product.inventory.holding_cost_per_unit_week
            outcome.capital += (
                state.on_hand
                * company.unit_cost_for(product, company.supplier(product.supplier_id))
                * company.capital_cost_rate
                / 52.0
            )
            outcome.inventory_end.append(state.on_hand)

            # Reorder if the position (on hand, on the water, on order) is low.
            position = (
                state.on_hand
                + sum(qty for _, qty in state.pipeline)
                + sum(qty for _, qty in state.pending)
            )
            if position < state.reorder_point:
                cover = state.on_hand / weekly_demand[product.id]
                sources = resolve_sources(
                    company, product, plan_by_product[product.id], week, cover
                )
                _submit_order(
                    company, product, state.order_quantity, week, effects, rng,
                    state, outcome, supplier_used, lane_used, sources,
                )

    return Result(
        products=outcomes,
        one_time_cost=one_time_cost,
        ongoing_cost=ongoing_cost,
        horizon_weeks=company.horizon_weeks,
        plan_ids=tuple(r.id for r in plan),
    )


def _split_order(quantity: int, sources: Sequence[Source]) -> List[int]:
    """Divide an order across sources by weight, giving rounding to the last."""

    total_weight = sum(s.weight for s in sources)
    if total_weight <= 0:
        return [0 for _ in sources]
    amounts: List[int] = []
    assigned = 0
    for index, source in enumerate(sources):
        if index == len(sources) - 1:
            amount = max(0, quantity - assigned)
        else:
            amount = int(round(quantity * source.weight / total_weight))
        amounts.append(amount)
        assigned += amount
    return amounts


def _submit_order(
    company: Company,
    product: Product,
    quantity: int,
    week: int,
    effects: Effects,
    rng: random.Random,
    state: _ProductState,
    outcome: ProductOutcome,
    supplier_used: Dict[str, int],
    lane_used: Dict[str, int],
    sources: Sequence[Source],
) -> int:
    """Place an order across its sources, keeping whatever capacity refused."""

    if quantity <= 0 or not sources:
        return 0
    placed_total = 0
    for source, amount in zip(sources, _split_order(quantity, sources)):
        if amount <= 0:
            continue
        placed = _place_one(
            company, product, source, amount, week, effects, rng,
            state, outcome, supplier_used, lane_used,
        )
        placed_total += placed
        if placed < amount:
            state.pending.append((source, amount - placed))
    return placed_total


def _place_one(
    company: Company,
    product: Product,
    source: Source,
    amount: int,
    week: int,
    effects: Effects,
    rng: random.Random,
    state: _ProductState,
    outcome: ProductOutcome,
    supplier_used: Dict[str, int],
    lane_used: Dict[str, int],
) -> int:
    supplier = company.supplier(source.supplier_id)
    lane = company.lane(source.lane_id)

    supplier_capacity = int(
        supplier.weekly_capacity * effects.supplier_capacity_mult(supplier.id)
    )
    if source.air:
        lane_capacity = source.air_capacity
    else:
        lane_capacity = int(lane.weekly_capacity * effects.lane_capacity_mult(lane.id))

    available_supplier = supplier_capacity - supplier_used.get(supplier.id, 0)
    available_lane = lane_capacity - lane_used.get(lane.id, 0)
    take = min(amount, available_supplier, available_lane)
    if take <= 0:
        return 0
    if take < supplier.min_order_qty:
        take = min(supplier.min_order_qty, available_supplier, available_lane)
    if take <= 0:
        return 0

    unit_cost = company.unit_cost_for(product, supplier) * effects.supplier_cost_mult(
        supplier.id
    )
    if source.air:
        freight_per_unit = lane.freight_per_unit * source.air_freight_multiplier
        transit = supplier.lead_time_weeks + source.air_lead_weeks
    else:
        freight_per_unit = lane.freight_per_unit * effects.freight_mult(lane.id)
        transit = (
            supplier.lead_time_weeks
            + lane.transit_weeks
            + effects.lane_delay_weeks(lane.id)
        )
        if rng.random() > supplier.on_time_rate:
            transit += 1
        if rng.random() > lane.reliability:
            transit += 1

    arrival = week + max(1, int(round(transit)))
    state.pipeline.append((arrival, take))
    outcome.purchase += take * unit_cost
    outcome.freight += take * freight_per_unit
    outcome.units_ordered += take
    if source.air:
        outcome.expedited_units += take
    supplier_used[supplier.id] = supplier_used.get(supplier.id, 0) + take
    lane_used[lane.id] = lane_used.get(lane.id, 0) + take
    return take


# --------------------------------------------------------------------------
# Monte Carlo
# --------------------------------------------------------------------------


def _mean(values: Sequence[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def _percentile(values: Sequence[float], fraction: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    position = fraction * (len(ordered) - 1)
    low = int(math.floor(position))
    high = min(low + 1, len(ordered) - 1)
    weight = position - low
    return ordered[low] * (1 - weight) + ordered[high] * weight


@dataclass
class ScenarioOutcome:
    """The distribution of results over many trials."""

    label: str
    results: List[Result] = field(default_factory=list)
    plan_ids: Tuple[str, ...] = ()

    @property
    def trials(self) -> int:
        return len(self.results)

    @property
    def costs(self) -> List[float]:
        return [r.total_cost for r in self.results]

    @property
    def fill_rates(self) -> List[float]:
        return [r.fill_rate for r in self.results]

    @property
    def lost_units(self) -> List[float]:
        return [float(r.lost) for r in self.results]

    @property
    def mean_cost(self) -> float:
        return _mean(self.costs)

    @property
    def mean_fill_rate(self) -> float:
        return _mean(self.fill_rates)

    @property
    def mean_lost(self) -> float:
        return _mean(self.lost_units)

    @property
    def p10_cost(self) -> float:
        return _percentile(self.costs, 0.10)

    @property
    def p50_cost(self) -> float:
        return _percentile(self.costs, 0.50)

    @property
    def p90_cost(self) -> float:
        return _percentile(self.costs, 0.90)

    @property
    def p10_fill_rate(self) -> float:
        return _percentile(self.fill_rates, 0.10)

    @property
    def p90_fill_rate(self) -> float:
        return _percentile(self.fill_rates, 0.90)

    def product_summary(self) -> Dict[str, Dict[str, float]]:
        summary: Dict[str, Dict[str, float]] = {}
        product_ids = list(self.results[0].products) if self.results else []
        for product_id in product_ids:
            fill = _mean([r.products[product_id].fill_rate for r in self.results])
            lost = _mean([float(r.products[product_id].lost) for r in self.results])
            cost = _mean([r.products[product_id].landed_cost for r in self.results])
            summary[product_id] = {"fill_rate": fill, "lost_units": lost, "landed_cost": cost}
        return summary


def run_trials(
    company: Company,
    trials: Sequence[Trial],
    plan: Sequence[Response] = (),
    label: str = "",
) -> ScenarioOutcome:
    results = [simulate(company, trial, plan, seed=trial.seed) for trial in trials]
    return ScenarioOutcome(label=label, results=results, plan_ids=tuple(r.id for r in plan))


def draw_trials(
    company: Company, shocks: Sequence[Shock], trials: int, seed: int = 7
) -> List[Trial]:
    if trials < 1:
        raise ConfigError("trials must be at least 1")
    rng = random.Random(seed)
    return [draw_trial(company, shocks, rng) for _ in range(trials)]


@dataclass
class ResponseResult:
    response: Response
    outcome: ScenarioOutcome
    net_benefit: float
    cost_delta: float
    fill_delta: float
    p90_cost_delta: float

    @property
    def payback_ratio(self) -> Optional[float]:
        if self.response.setup_cost <= 0:
            return None
        return self.net_benefit / self.response.setup_cost


@dataclass
class Analysis:
    company: Company
    scenario_name: str
    scenario_description: str
    calm: ScenarioOutcome
    shocked: ScenarioOutcome
    responses: List[ResponseResult] = field(default_factory=list)
    portfolio: Optional[ResponseResult] = None
    exposure: List[Dict[str, Any]] = field(default_factory=list)
    trial_seeds: Tuple[int, ...] = ()

    @property
    def cost_delta(self) -> float:
        return self.shocked.mean_cost - self.calm.mean_cost

    @property
    def fill_delta(self) -> float:
        return self.shocked.mean_fill_rate - self.calm.mean_fill_rate

    @property
    def worst_cost(self) -> float:
        return self.shocked.p90_cost - self.calm.p90_cost


def exposure_report(company: Company, shocks: Sequence[Shock]) -> List[Dict[str, Any]]:
    """How much of each product's volume runs through what the shocks hit."""

    hit_suppliers: Dict[str, List[str]] = {}
    hit_lanes: Dict[str, List[str]] = {}
    for shock in shocks:
        suppliers, lanes = resolve_target(shock.target, company)
        for supplier_id in suppliers:
            hit_suppliers.setdefault(supplier_id, []).append(shock.name)
        for lane_id in lanes:
            hit_lanes.setdefault(lane_id, []).append(shock.name)

    report: List[Dict[str, Any]] = []
    for product in company.products:
        reasons: List[str] = []
        if product.supplier_id in hit_suppliers:
            reasons.extend(hit_suppliers[product.supplier_id])
        if product.lane_id in hit_lanes:
            reasons.extend(hit_lanes[product.lane_id])
        report.append(
            {
                "product_id": product.id,
                "product_name": product.name,
                "exposed": bool(reasons),
                "share_of_volume_exposed": 1.0 if reasons else 0.0,
                "reasons": sorted(set(reasons)),
            }
        )
    return report


def evaluate(
    company: Company,
    scenario: Any,
    trials: int = 300,
    seed: int = 7,
    include_portfolio: bool = True,
) -> Analysis:
    """Run the calm year, the shock, every response, and the best combination."""

    drawn = draw_trials(company, scenario.shocks, trials, seed)
    calm_trials = [Trial(seed=t.seed, demand=t.demand, shocks=()) for t in drawn]
    calm = run_trials(company, calm_trials, label="no shock")
    shocked = run_trials(company, drawn, label=scenario.name)

    response_results: List[ResponseResult] = []
    for response in scenario.responses:
        outcome = run_trials(company, drawn, [response], label=response.name)
        net = shocked.mean_cost - outcome.mean_cost
        response_results.append(
            ResponseResult(
                response=response,
                outcome=outcome,
                net_benefit=net,
                cost_delta=net,
                fill_delta=outcome.mean_fill_rate - shocked.mean_fill_rate,
                p90_cost_delta=shocked.p90_cost - outcome.p90_cost,
            )
        )
    response_results.sort(key=lambda r: r.net_benefit, reverse=True)

    portfolio: Optional[ResponseResult] = None
    if include_portfolio and response_results:
        chosen: List[Response] = []
        best_net = 0.0
        best_outcome: Optional[ScenarioOutcome] = None
        candidates = [r.response for r in response_results if r.net_benefit > 0][:3]
        if not candidates:
            candidates = [response_results[0].response]
        for response in candidates:
            trial_plan = chosen + [response]
            outcome = run_trials(company, drawn, trial_plan, label="combined plan")
            net = shocked.mean_cost - outcome.mean_cost
            if net > best_net + 1.0:
                chosen = trial_plan
                best_net = net
                best_outcome = outcome
        if chosen and best_outcome is not None:
            portfolio = ResponseResult(
                response=Response(
                    id="portfolio",
                    name="Combined plan",
                    kind=chosen[0].kind,
                    description=" + ".join(r.name for r in chosen),
                    params={"product": chosen[0].product_id},
                ),
                outcome=best_outcome,
                net_benefit=best_net,
                cost_delta=best_net,
                fill_delta=best_outcome.mean_fill_rate - shocked.mean_fill_rate,
                p90_cost_delta=shocked.p90_cost - best_outcome.p90_cost,
            )

    return Analysis(
        company=company,
        scenario_name=scenario.name,
        scenario_description=scenario.description,
        calm=calm,
        shocked=shocked,
        responses=response_results,
        portfolio=portfolio,
        exposure=exposure_report(company, scenario.shocks),
        trial_seeds=tuple(t.seed for t in drawn),
    )
