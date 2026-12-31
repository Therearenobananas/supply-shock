"""The engine: inventory, capacity, costs, and what a shock does to them."""

import random
import unittest

from supply_shock.engine import (
    Trial,
    _percentile,
    draw_trials,
    evaluate,
    run_trials,
    simulate,
)
from supply_shock.responses import load_response
from supply_shock.shocks import load_shock

from .fixtures import company, company_dict, scenario, shock

TWO_SOURCE = {
    "primary": {
        "name": "Primary Factory",
        "country": "CN",
        "unit_cost": 10.0,
        "lead_time_weeks": 1,
        "weekly_capacity": 1000,
    },
    "backup": {
        "name": "Backup Factory",
        "country": "VN",
        "unit_cost": 14.0,
        "lead_time_weeks": 2,
        "weekly_capacity": 1000,
    },
}

TWO_LANES = {
    "main": {
        "name": "Main Lane",
        "mode": "ocean",
        "origin_country": "CN",
        "transit_weeks": 1,
        "freight_per_unit": 1.0,
        "weekly_capacity": 1000,
    },
    "alt": {
        "name": "Alternate Lane",
        "mode": "ocean",
        "origin_country": "VN",
        "transit_weeks": 2,
        "freight_per_unit": 2.0,
        "weekly_capacity": 1000,
    },
}


def two_source_company(**kwargs):
    kwargs.setdefault("suppliers", TWO_SOURCE)
    kwargs.setdefault("lanes", TWO_LANES)
    return company(**kwargs)


def trial_for(company_obj, shocks=(), seed=1):
    return draw_trials(company_obj, shocks, 1, seed)[0]


def response(company_obj, **body):
    return load_response(body, company_obj, "test response")


class InventoryTest(unittest.TestCase):
    def test_orders_arrive_after_lead_time_plus_transit(self):
        company_obj = company(horizon=6, demand=100, on_hand=0, reorder_point=200)
        result = simulate(company_obj, trial_for(company_obj))
        outcome = result.products["widget"]
        # First order leaves in week 0 and lands in week 2, so weeks 0 and 1 are short.
        self.assertEqual(outcome.lost, 200)
        self.assertEqual(outcome.sold, 400)

    def test_full_stock_never_goes_short(self):
        company_obj = company(horizon=8, demand=100, on_hand=5000)
        result = simulate(company_obj, trial_for(company_obj))
        self.assertEqual(result.products["widget"].lost, 0)
        self.assertAlmostEqual(result.fill_rate, 1.0)

    def test_no_orders_when_stock_is_deep(self):
        company_obj = company(horizon=8, demand=100, on_hand=5000)
        result = simulate(company_obj, trial_for(company_obj))
        self.assertEqual(result.products["widget"].units_ordered, 0)

    def test_holding_and_capital_costs_are_charged(self):
        company_obj = company(horizon=4, demand=100, on_hand=1000)
        result = simulate(company_obj, trial_for(company_obj))
        outcome = result.products["widget"]
        self.assertGreater(outcome.holding, 0)
        self.assertGreater(outcome.capital, 0)
        # 1,000 units falling by 100 a week at $0.01 a unit a week.
        expected_holding = sum((1000 - 100 * week) * 0.01 for week in range(1, 5))
        self.assertAlmostEqual(outcome.holding, expected_holding)

    def test_stockout_penalty_matches_lost_units(self):
        company_obj = company(horizon=4, demand=100, on_hand=0, reorder_point=200)
        result = simulate(company_obj, trial_for(company_obj))
        outcome = result.products["widget"]
        self.assertAlmostEqual(outcome.stockout, outcome.lost * 20.0)

    def test_demand_with_no_variance_is_flat(self):
        company_obj = company(horizon=10, demand=123, on_hand=0)
        trial = trial_for(company_obj)
        self.assertEqual(trial.demand["widget"], [123] * 10)


class CostTest(unittest.TestCase):
    def test_unit_cost_comes_from_the_supplier(self):
        company_obj = company(horizon=10, supplier_cost=10.0)
        result = simulate(company_obj, trial_for(company_obj))
        outcome = result.products["widget"]
        self.assertGreater(outcome.units_ordered, 0)
        self.assertAlmostEqual(outcome.purchase / outcome.units_ordered, 10.0)

    def test_freight_comes_from_the_lane(self):
        company_obj = company(horizon=10, lane_freight=1.25)
        result = simulate(company_obj, trial_for(company_obj))
        outcome = result.products["widget"]
        self.assertAlmostEqual(outcome.freight / outcome.units_ordered, 1.25)

    def test_setup_costs_are_counted_once(self):
        company_obj = two_source_company(horizon=10)
        resp = response(
            company_obj, id="r", kind="buffer_stock", name="Buffer",
            params={"product": "widget", "units": 100, "activation_week": 0},
            setup_cost=500,
        )
        with_plan = simulate(company_obj, trial_for(company_obj), [resp])
        without = simulate(company_obj, trial_for(company_obj))
        self.assertAlmostEqual(with_plan.one_time_cost, 500)
        self.assertAlmostEqual(
            with_plan.total_cost - without.total_cost,
            (with_plan.purchase + with_plan.freight + with_plan.holding
             + with_plan.capital + with_plan.stockout)
            - (without.purchase + without.freight + without.holding
               + without.capital + without.stockout)
            + 500,
        )


class ShockImpactTest(unittest.TestCase):
    def test_tariff_raises_the_unit_cost(self):
        company_obj = company(horizon=10, supplier_cost=10.0)
        tariff = shock("tariff", severity=[0.5, 0.5])
        result = simulate(company_obj, trial_for(company_obj, [tariff]))
        outcome = result.products["widget"]
        self.assertAlmostEqual(outcome.purchase / outcome.units_ordered, 15.0)

    def test_tariff_on_another_country_changes_nothing(self):
        company_obj = two_source_company(horizon=10, supplier_cost=10.0)
        tariff = shock("tariff", target={"country": "VN"}, severity=[0.5, 0.5])
        shocked = simulate(company_obj, trial_for(company_obj, [tariff]))
        calm = simulate(company_obj, trial_for(company_obj))
        self.assertAlmostEqual(shocked.total_cost, calm.total_cost)

    def test_port_closure_stops_ordering(self):
        company_obj = company(horizon=10)
        closure = shock("port_closure", target={"lane": "main"}, severity=[1.0, 1.0],
                        duration_weeks=10)
        result = simulate(company_obj, trial_for(company_obj, [closure]))
        self.assertEqual(result.products["widget"].units_ordered, 0)
        self.assertEqual(result.products["widget"].lost, 1000)

    def test_closure_that_ends_lets_orders_through_again(self):
        company_obj = company(horizon=12)
        closure = shock("port_closure", target={"lane": "main"}, severity=[1.0, 1.0],
                        duration_weeks=5)
        result = simulate(company_obj, trial_for(company_obj, [closure]))
        self.assertGreater(result.products["widget"].units_ordered, 0)

    def test_supplier_failure_stops_the_factory(self):
        company_obj = company(horizon=10)
        failure = shock("supplier_failure", target={"supplier": "primary"},
                        severity=[1.0, 1.0], duration_weeks=10)
        result = simulate(company_obj, trial_for(company_obj, [failure]))
        self.assertEqual(result.products["widget"].units_ordered, 0)

    def test_half_a_factory_is_half_the_output(self):
        company_obj = company(horizon=10, supplier_capacity=1000, demand=400,
                              reorder_point=800, order_quantity=1600, on_hand=0)
        failure = shock("supplier_failure", target={"supplier": "primary"},
                        severity=[0.5, 0.5], duration_weeks=10)
        result = simulate(company_obj, trial_for(company_obj, [failure]))
        # 500 units a week of capacity over ten weeks.
        self.assertLessEqual(result.products["widget"].units_ordered, 5000)
        self.assertGreater(result.products["widget"].units_ordered, 0)

    def test_route_cut_doubles_freight_and_slows_delivery(self):
        company_obj = company(horizon=14, lane_freight=1.0)
        cut = shock("route_cut", target={"lane": "main"}, severity=[0.5, 0.5],
                    duration_weeks=14, delay_weeks=3, freight_increase=1.0)
        result = simulate(company_obj, trial_for(company_obj, [cut]))
        outcome = result.products["widget"]
        self.assertAlmostEqual(outcome.freight / outcome.units_ordered, 2.0)
        self.assertGreater(outcome.lost, 0)

    def test_demand_surge_raises_sales_and_shortages(self):
        company_obj = company(horizon=8, on_hand=800)
        surge = shock("demand_surge", target={"country": "CN"}, severity=[1.0, 1.0])
        shocked = simulate(company_obj, trial_for(company_obj, [surge]))
        calm = simulate(company_obj, trial_for(company_obj))
        self.assertGreater(shocked.demand, calm.demand)
        self.assertGreater(shocked.lost, calm.lost)


class ResponseTest(unittest.TestCase):
    def test_dual_source_splits_volume_and_cost(self):
        company_obj = two_source_company(horizon=10, supplier_cost=10.0)
        resp = response(
            company_obj, id="dual", kind="dual_source", name="Dual",
            params={"product": "widget", "supplier": "backup", "lane": "alt",
                    "share": 0.5, "activation_week": 0},
        )
        result = simulate(company_obj, trial_for(company_obj), [resp])
        outcome = result.products["widget"]
        self.assertAlmostEqual(outcome.purchase / outcome.units_ordered, 12.0, places=1)
        self.assertAlmostEqual(outcome.freight / outcome.units_ordered, 1.5, places=1)

    def test_dual_source_waits_for_its_activation_week(self):
        company_obj = two_source_company(horizon=10)
        resp = response(
            company_obj, id="dual", kind="dual_source", name="Dual",
            params={"product": "widget", "supplier": "backup", "lane": "alt",
                    "share": 0.5, "activation_week": 6},
        )
        result = simulate(company_obj, trial_for(company_obj), [resp])
        outcome = result.products["widget"]
        self.assertGreater(outcome.purchase / outcome.units_ordered, 10.0)
        self.assertLess(outcome.purchase / outcome.units_ordered, 12.0)

    def test_reroute_moves_everything_to_the_other_lane(self):
        company_obj = two_source_company(horizon=10)
        resp = response(
            company_obj, id="rr", kind="reroute", name="Reroute",
            params={"product": "widget", "from_lane": "main", "to_lane": "alt",
                    "share": 1.0, "activation_week": 0},
        )
        result = simulate(company_obj, trial_for(company_obj), [resp])
        outcome = result.products["widget"]
        self.assertAlmostEqual(outcome.freight / outcome.units_ordered, 2.0)

    def test_reroute_can_stop_again(self):
        company_obj = two_source_company(horizon=10)
        resp = response(
            company_obj, id="rr", kind="reroute", name="Reroute",
            params={"product": "widget", "from_lane": "main", "to_lane": "alt",
                    "share": 1.0, "activation_week": 0},
            deactivate_week=3,
        )
        result = simulate(company_obj, trial_for(company_obj), [resp])
        outcome = result.products["widget"]
        self.assertGreater(outcome.freight / outcome.units_ordered, 1.0)
        self.assertLess(outcome.freight / outcome.units_ordered, 2.0)

    def test_buffer_stock_lands_on_the_activation_week(self):
        company_obj = company(horizon=4, demand=100, on_hand=0)
        resp = response(
            company_obj, id="buf", kind="buffer_stock", name="Buffer",
            params={"product": "widget", "units": 350, "activation_week": 1},
        )
        with_buffer = simulate(company_obj, trial_for(company_obj), [resp])
        without = simulate(company_obj, trial_for(company_obj))
        self.assertEqual(with_buffer.products["widget"].lost, 100)  # first week only
        self.assertAlmostEqual(
            with_buffer.products["widget"].purchase - without.products["widget"].purchase,
            350 * 10.0,
        )

    def test_prebuy_orders_early(self):
        company_obj = company(horizon=10, demand=100, on_hand=2000)
        resp = response(
            company_obj, id="pre", kind="prebuy", name="Prebuy",
            params={"product": "widget", "units": 500, "activation_week": 0},
        )
        result = simulate(company_obj, trial_for(company_obj), [resp])
        self.assertGreaterEqual(result.products["widget"].units_ordered, 500)

    def test_air_freight_expedites_when_cover_is_thin(self):
        company_obj = company(horizon=10, demand=100, on_hand=0, reorder_point=200)
        resp = response(
            company_obj, id="air", kind="air_freight", name="Air",
            params={"product": "widget", "share": 1.0, "cost_multiplier": 5.0,
                    "lead_time_weeks": 1, "max_units_per_week": 400,
                    "trigger_cover_weeks": 99.0, "activation_week": 0},
        )
        result = simulate(company_obj, trial_for(company_obj), [resp])
        outcome = result.products["widget"]
        self.assertGreater(outcome.expedited_units, 0)
        self.assertAlmostEqual(outcome.freight / outcome.units_ordered, 5.0)

    def test_air_freight_stays_grounded_when_cover_is_healthy(self):
        company_obj = company(horizon=10, demand=100, on_hand=5000)
        resp = response(
            company_obj, id="air", kind="air_freight", name="Air",
            params={"product": "widget", "share": 1.0, "cost_multiplier": 5.0,
                    "lead_time_weeks": 1, "max_units_per_week": 400,
                    "trigger_cover_weeks": 3.0, "activation_week": 0},
        )
        result = simulate(company_obj, trial_for(company_obj), [resp])
        self.assertEqual(result.products["widget"].expedited_units, 0)


class DeterminismTest(unittest.TestCase):
    def test_same_seed_same_result(self):
        company_obj = company(horizon=12, demand=100, on_hand=300, reorder_point=400)
        shocks = [shock("demand_surge", target={"country": "CN"}, severity=[0.1, 0.4])]
        trial = trial_for(company_obj, shocks, seed=99)
        first = simulate(company_obj, trial, seed=trial.seed)
        second = simulate(company_obj, trial, seed=trial.seed)
        self.assertAlmostEqual(first.total_cost, second.total_cost)
        self.assertEqual(first.lost, second.lost)

    def test_different_seeds_differ(self):
        company_obj = company(horizon=12, demand=100, on_hand=300, reorder_point=400)
        shocks = [shock("demand_surge", target={"country": "CN"}, severity=[0.1, 0.6])]
        trials = draw_trials(company_obj, shocks, 5, seed=3)
        costs = {round(simulate(company_obj, t, seed=t.seed).total_cost, 4) for t in trials}
        self.assertGreater(len(costs), 1)


class MonteCarloTest(unittest.TestCase):
    def test_percentiles(self):
        values = [1, 2, 3, 4, 5]
        self.assertAlmostEqual(_percentile(values, 0.5), 3.0)
        self.assertAlmostEqual(_percentile(values, 0.0), 1.0)
        self.assertAlmostEqual(_percentile(values, 1.0), 5.0)
        self.assertAlmostEqual(_percentile([7], 0.9), 7.0)
        self.assertAlmostEqual(_percentile([], 0.5), 0.0)

    def test_outcome_summary(self):
        company_obj = company(horizon=8, demand=100, on_hand=200)
        trials = draw_trials(company_obj, [], 6, seed=11)
        outcome = run_trials(company_obj, trials, label="calm")
        self.assertEqual(outcome.trials, 6)
        self.assertLessEqual(outcome.p10_cost, outcome.p50_cost)
        self.assertLessEqual(outcome.p50_cost, outcome.p90_cost)
        self.assertIn("widget", outcome.product_summary())

    def test_calm_run_has_no_shock_damage(self):
        company_obj = company(horizon=10, demand=100, on_hand=2000)
        trials = draw_trials(company_obj, [], 4, seed=5)
        calm_trials = [Trial(seed=t.seed, demand=t.demand, shocks=()) for t in trials]
        calm = run_trials(company_obj, calm_trials)
        shocked = run_trials(company_obj, trials)
        self.assertAlmostEqual(calm.mean_cost, shocked.mean_cost)


class EvaluateTest(unittest.TestCase):
    def test_a_response_that_beats_a_closure_ranks_first(self):
        company_obj = two_source_company(horizon=14, demand=100, on_hand=200)
        closure = shock("port_closure", target={"lane": "main"}, severity=[1.0, 1.0],
                        start_week=2, duration_weeks=8)
        reroute = response(
            company_obj, id="rr", kind="reroute", name="Reroute around it",
            params={"product": "widget", "from_lane": "main", "to_lane": "alt",
                    "share": 1.0, "activation_week": 2},
            setup_cost=100,
        )
        buffer = response(
            company_obj, id="buf", kind="buffer_stock", name="Buffer",
            params={"product": "widget", "units": 100, "activation_week": 1},
        )
        analysis = evaluate(company_obj, scenario([closure], [buffer, reroute]),
                            trials=12, seed=3)
        self.assertGreater(analysis.cost_delta, 0)
        self.assertEqual(analysis.responses[0].response.id, "rr")
        self.assertGreater(analysis.responses[0].net_benefit, 0)
        self.assertGreater(analysis.responses[0].fill_delta, 0)

    def test_portfolio_combines_two_winners(self):
        company_obj = two_source_company(horizon=14, demand=100, on_hand=100)
        closure = shock("port_closure", target={"lane": "main"}, severity=[1.0, 1.0],
                        start_week=2, duration_weeks=9)
        reroute = response(
            company_obj, id="rr", kind="reroute", name="Reroute around it",
            params={"product": "widget", "from_lane": "main", "to_lane": "alt",
                    "share": 1.0, "activation_week": 2},
        )
        buffer = response(
            company_obj, id="buf", kind="buffer_stock", name="Buffer",
            params={"product": "widget", "units": 400, "activation_week": 1},
        )
        analysis = evaluate(company_obj, scenario([closure], [buffer, reroute]),
                            trials=12, seed=4)
        self.assertIsNotNone(analysis.portfolio)
        winners = {r.response.id for r in analysis.responses if r.net_benefit > 0}
        self.assertTrue(set(analysis.portfolio.outcome.plan_ids) <= winners)
        self.assertGreaterEqual(
            analysis.portfolio.net_benefit, max(r.net_benefit for r in analysis.responses)
        )

    def test_exposure_flags_the_affected_products(self):
        company_obj = two_source_company(horizon=10)
        closure = shock("port_closure", target={"lane": "main"}, severity=[1.0, 1.0])
        analysis = evaluate(company_obj, scenario([closure], []), trials=4, seed=2)
        self.assertTrue(analysis.exposure[0]["exposed"])
        self.assertIn("Shock", analysis.exposure[0]["reasons"][0])

    def test_no_responses_is_still_an_analysis(self):
        company_obj = company(horizon=10)
        analysis = evaluate(company_obj, scenario([], []), trials=4, seed=2)
        self.assertEqual(analysis.responses, [])
        self.assertIsNone(analysis.portfolio)


if __name__ == "__main__":
    unittest.main()
