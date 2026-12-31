"""Shocks: the bad things that happen to a supply chain.

A shock is a named event with a start week, a duration, a target (a country, a
supplier or a lane) and a severity drawn from a range. Each week the engine
asks which shocks are active and what they do to costs, capacity and demand.
"""

from __future__ import annotations

import json
import random
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .model import Company, ConfigError, _field, _integer, _number, _text

SHOCK_KINDS = (
    "tariff",
    "port_closure",
    "supplier_failure",
    "route_cut",
    "freight_spike",
    "demand_surge",
)

# Sensible default severity ranges, so a scenario file can leave them out.
DEFAULT_SEVERITY = {
    "tariff": (0.15, 0.35),
    "port_closure": (1.0, 1.0),
    "supplier_failure": (1.0, 1.0),
    "route_cut": (0.5, 0.9),
    "freight_spike": (0.3, 0.8),
    "demand_surge": (0.2, 0.6),
}

KIND_HELP = {
    "tariff": "raises the unit cost of goods from the targeted suppliers",
    "port_closure": "cuts lane capacity and adds transit delay",
    "supplier_failure": "cuts the targeted supplier's output",
    "route_cut": "cuts lane capacity, adds a detour and raises freight",
    "freight_spike": "raises the freight rate on the targeted lanes",
    "demand_surge": "raises demand across every product",
}


@dataclass(frozen=True)
class Shock:
    id: str
    name: str
    kind: str
    description: str
    start_week: int
    duration_weeks: Optional[int]
    target: Dict[str, str]
    severity_range: Tuple[float, float]
    jitter_weeks: int = 0
    delay_weeks: int = 0
    freight_increase: float = 0.0

    def draw(self, rng: random.Random) -> "ShockInstance":
        """Pick one concrete version of this shock for a single simulation run."""

        jitter = 0
        if self.jitter_weeks:
            jitter = rng.randint(-self.jitter_weeks, self.jitter_weeks)
        start = max(0, self.start_week + jitter)
        low, high = self.severity_range
        severity = rng.uniform(low, high) if high > low else low
        return ShockInstance(shock=self, start_week=start, severity=severity)


@dataclass(frozen=True)
class ShockInstance:
    shock: Shock
    start_week: int
    severity: float

    @property
    def end_week(self) -> Optional[int]:
        if self.shock.duration_weeks is None:
            return None
        return self.start_week + self.shock.duration_weeks

    def covers(self, week: int) -> bool:
        end = self.end_week
        if week < self.start_week:
            return False
        return end is None or week < end

    def describe(self) -> str:
        length = (
            "for the rest of the year"
            if self.shock.duration_weeks is None
            else f"for {self.shock.duration_weeks} weeks"
        )
        return f"{self.shock.name} from week {self.start_week} {length}"


@dataclass
class Effects:
    """What the active shocks do to the model in one week.

    Every dictionary holds a multiplier (1.0 = unchanged) keyed by id, so two
    shocks hitting the same supplier compound instead of overwriting.
    """

    supplier_cost: Dict[str, float] = field(default_factory=dict)
    supplier_capacity: Dict[str, float] = field(default_factory=dict)
    lane_capacity: Dict[str, float] = field(default_factory=dict)
    lane_delay: Dict[str, int] = field(default_factory=dict)
    freight: Dict[str, float] = field(default_factory=dict)
    demand_multiplier: float = 1.0
    active: Tuple[str, ...] = ()

    def supplier_cost_mult(self, supplier_id: str) -> float:
        return self.supplier_cost.get(supplier_id, 1.0)

    def supplier_capacity_mult(self, supplier_id: str) -> float:
        return self.supplier_capacity.get(supplier_id, 1.0)

    def lane_capacity_mult(self, lane_id: str) -> float:
        return self.lane_capacity.get(lane_id, 1.0)

    def lane_delay_weeks(self, lane_id: str) -> int:
        return self.lane_delay.get(lane_id, 0)

    def freight_mult(self, lane_id: str) -> float:
        return self.freight.get(lane_id, 1.0)


def resolve_target(target: Dict[str, str], company: Company) -> Tuple[List[str], List[str]]:
    """Turn a shock's target into the suppliers and lanes it hits."""

    suppliers: List[str] = []
    lanes: List[str] = []
    if not isinstance(target, dict) or not target:
        raise ConfigError("shock target must name a country, a supplier or a lane")
    if "country" in target:
        country = str(target["country"])
        suppliers = company.supplier_ids_in(country)
        if not suppliers:
            raise ConfigError(f"shock target: no supplier in country '{country}'")
        # A country-wide event also hits every lane that starts there.
        for lane in company.lanes.values():
            if lane.origin_country and lane.origin_country.lower() == country.lower():
                lanes.append(lane.id)
    if "supplier" in target:
        supplier_id = str(target["supplier"])
        company.supplier(supplier_id)  # raises if unknown
        suppliers.append(supplier_id)
    if "suppliers" in target:
        for supplier_id in target["suppliers"]:
            company.supplier(str(supplier_id))
            suppliers.append(str(supplier_id))
    if "lane" in target:
        lane_id = str(target["lane"])
        company.lane(lane_id)  # raises if unknown
        lanes.append(lane_id)
    if "lanes" in target:
        for lane_id in target["lanes"]:
            company.lane(str(lane_id))
            lanes.append(str(lane_id))
    if not suppliers and not lanes:
        raise ConfigError(f"shock target matched nothing: {target!r}")
    return sorted(set(suppliers)), sorted(set(lanes))


def effects_for_week(
    instances: Sequence[ShockInstance],
    week: int,
    company: Company,
    target_cache: Optional[Dict[str, Tuple[List[str], List[str]]]] = None,
) -> Effects:
    """Fold every active shock into one set of multipliers for this week."""

    effects = Effects()
    active: List[str] = []
    for instance in instances:
        if not instance.covers(week):
            continue
        shock = instance.shock
        severity = instance.severity
        if target_cache is not None and shock.id in target_cache:
            suppliers, lanes = target_cache[shock.id]
        else:
            suppliers, lanes = resolve_target(shock.target, company)
            if target_cache is not None:
                target_cache[shock.id] = (suppliers, lanes)
        active.append(shock.id)

        if shock.kind == "tariff":
            for supplier_id in suppliers:
                effects.supplier_cost[supplier_id] = (
                    effects.supplier_cost.get(supplier_id, 1.0) * (1.0 + severity)
                )
        elif shock.kind == "supplier_failure":
            for supplier_id in suppliers:
                effects.supplier_capacity[supplier_id] = (
                    effects.supplier_capacity.get(supplier_id, 1.0) * max(0.0, 1.0 - severity)
                )
        elif shock.kind == "port_closure":
            for lane_id in lanes:
                effects.lane_capacity[lane_id] = (
                    effects.lane_capacity.get(lane_id, 1.0) * max(0.0, 1.0 - severity)
                )
                effects.lane_delay[lane_id] = effects.lane_delay.get(lane_id, 0) + shock.delay_weeks
        elif shock.kind == "route_cut":
            for lane_id in lanes:
                effects.lane_capacity[lane_id] = (
                    effects.lane_capacity.get(lane_id, 1.0) * max(0.0, 1.0 - severity)
                )
                effects.lane_delay[lane_id] = effects.lane_delay.get(lane_id, 0) + shock.delay_weeks
                effects.freight[lane_id] = (
                    effects.freight.get(lane_id, 1.0) * (1.0 + shock.freight_increase)
                )
        elif shock.kind == "freight_spike":
            for lane_id in lanes:
                effects.freight[lane_id] = (
                    effects.freight.get(lane_id, 1.0) * (1.0 + severity)
                )
        elif shock.kind == "demand_surge":
            effects.demand_multiplier *= 1.0 + severity

    effects.active = tuple(active)
    return effects


def load_shock(raw: Dict[str, Any], where: str = "shock") -> Shock:
    if not isinstance(raw, dict):
        raise ConfigError(f"{where}: must be an object")
    shock_id = _text(raw, "id", where)
    where = f"shock '{shock_id}'"
    kind = _text(raw, "kind", where)
    if kind not in SHOCK_KINDS:
        raise ConfigError(
            f"{where}: unknown kind '{kind}' (use one of {', '.join(SHOCK_KINDS)})"
        )
    target = raw.get("target")
    if not isinstance(target, dict):
        raise ConfigError(f"{where}: 'target' must be an object naming a country, supplier or lane")

    default_low, default_high = DEFAULT_SEVERITY[kind]
    severity_raw = raw.get("severity", [default_low, default_high])

    def _severity(value: Any, label: str) -> float:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ConfigError(f"{where}: severity{label} must be a number")
        if not 0.0 <= float(value) <= 1.0:
            raise ConfigError(f"{where}: severity{label} must be between 0 and 1")
        return float(value)

    if isinstance(severity_raw, (int, float)) and not isinstance(severity_raw, bool):
        low = high = _severity(severity_raw, "")
    elif isinstance(severity_raw, list) and len(severity_raw) == 2:
        low = _severity(severity_raw[0], " low")
        high = _severity(severity_raw[1], " high")
    else:
        raise ConfigError(f"{where}: 'severity' must be a number or [low, high]")
    if high < low:
        raise ConfigError(f"{where}: severity range is inverted (low > high)")

    duration = raw.get("duration_weeks")
    if duration is not None:
        duration = _integer({"d": duration}, "d", where, minimum=1)

    return Shock(
        id=shock_id,
        name=_text(raw, "name", where, default=shock_id),
        kind=kind,
        description=_text(raw, "description", where, default=""),
        start_week=_integer(raw, "start_week", where, minimum=0),
        duration_weeks=duration,
        target=dict(target),
        severity_range=(low, high),
        jitter_weeks=_integer(raw, "jitter_weeks", where, default=0, minimum=0),
        delay_weeks=_integer(raw, "delay_weeks", where, default=2, minimum=0),
        freight_increase=_number(raw, "freight_increase", where, default=0.0, minimum=0.0),
    )


@dataclass(frozen=True)
class Scenario:
    """One shock (or a compound of several) plus the responses worth testing."""

    id: str
    name: str
    description: str
    shocks: Tuple[Shock, ...]
    responses: Tuple[Any, ...] = ()

    @classmethod
    def from_dict(cls, raw: Dict[str, Any], company: Company) -> "Scenario":
        from .responses import load_response

        if not isinstance(raw, dict):
            raise ConfigError("scenario file must contain a JSON object")
        scenario_id = _text(raw, "id", "scenario")
        where = f"scenario '{scenario_id}'"
        shocks_raw = _field(raw, "shocks", where)
        if not isinstance(shocks_raw, list) or not shocks_raw:
            raise ConfigError(f"{where}: 'shocks' must be a non-empty list")
        shocks = tuple(
            load_shock(body, f"{where} shocks[{index}]") for index, body in enumerate(shocks_raw)
        )
        responses_raw = raw.get("responses", [])
        if not isinstance(responses_raw, list):
            raise ConfigError(f"{where}: 'responses' must be a list")
        responses = tuple(
            load_response(body, company, f"{where} responses[{index}]")
            for index, body in enumerate(responses_raw)
        )
        return cls(
            id=scenario_id,
            name=_text(raw, "name", where, default=scenario_id),
            description=_text(raw, "description", where, default=""),
            shocks=shocks,
            responses=responses,
        )


def load_scenario(path: str | Path, company: Company) -> Scenario:
    path = Path(path)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ConfigError(f"no such file: {path}") from None
    except json.JSONDecodeError as error:
        raise ConfigError(f"{path}: not valid JSON ({error})") from None
    return Scenario.from_dict(raw, company)
