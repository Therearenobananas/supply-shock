"""Shocks: what they hit and how hard."""

import random
import unittest

from supply_shock.model import ConfigError
from supply_shock.shocks import (
    DEFAULT_SEVERITY,
    SHOCK_KINDS,
    effects_for_week,
    load_shock,
    resolve_target,
)

from .fixtures import company, shock


class TargetTest(unittest.TestCase):
    def test_country_hits_suppliers_and_their_lanes(self):
        company_obj = company()
        suppliers, lanes = resolve_target({"country": "CN"}, company_obj)
        self.assertEqual(suppliers, ["primary"])
        self.assertEqual(lanes, ["main"])

    def test_single_supplier_and_lane(self):
        company_obj = company()
        self.assertEqual(resolve_target({"supplier": "primary"}, company_obj)[0], ["primary"])
        self.assertEqual(resolve_target({"lane": "main"}, company_obj)[1], ["main"])

    def test_list_targets(self):
        company_obj = company()
        suppliers, lanes = resolve_target(
            {"lanes": ["main"], "suppliers": ["primary"]}, company_obj
        )
        self.assertEqual(suppliers, ["primary"])
        self.assertEqual(lanes, ["main"])

    def test_unknown_target_is_refused(self):
        company_obj = company()
        with self.assertRaises(ConfigError):
            resolve_target({"supplier": "ghost"}, company_obj)
        with self.assertRaisesRegex(ConfigError, "no supplier in country"):
            resolve_target({"country": "ZZ"}, company_obj)
        with self.assertRaises(ConfigError):
            resolve_target({}, company_obj)


class EffectTest(unittest.TestCase):
    def test_tariff_raises_cost_only_for_the_targeted_country(self):
        company_obj = company()
        tariff = shock("tariff", severity=[0.5, 0.5])
        instance = tariff.draw(random.Random(1))
        effects = effects_for_week([instance], 0, company_obj)
        self.assertAlmostEqual(effects.supplier_cost_mult("primary"), 1.5)
        self.assertEqual(effects.lane_capacity_mult("main"), 1.0)

    def test_effects_start_and_stop_on_time(self):
        company_obj = company()
        tariff = shock("tariff", start_week=3, duration_weeks=2, severity=[0.5, 0.5])
        instance = tariff.draw(random.Random(1))
        self.assertEqual(effects_for_week([instance], 2, company_obj).supplier_cost_mult("primary"), 1.0)
        self.assertEqual(effects_for_week([instance], 3, company_obj).supplier_cost_mult("primary"), 1.5)
        self.assertEqual(effects_for_week([instance], 4, company_obj).supplier_cost_mult("primary"), 1.5)
        self.assertEqual(effects_for_week([instance], 5, company_obj).supplier_cost_mult("primary"), 1.0)

    def test_permanent_shock_never_stops(self):
        company_obj = company(horizon=52)
        tariff = shock("tariff", start_week=3, severity=[0.5, 0.5])
        instance = tariff.draw(random.Random(1))
        self.assertAlmostEqual(
            effects_for_week([instance], 51, company_obj).supplier_cost_mult("primary"), 1.5
        )

    def test_port_closure_stops_the_lane(self):
        company_obj = company()
        closure = shock("port_closure", target={"lane": "main"}, severity=[1.0, 1.0],
                        delay_weeks=3)
        instance = closure.draw(random.Random(1))
        effects = effects_for_week([instance], 0, company_obj)
        self.assertEqual(effects.lane_capacity_mult("main"), 0.0)
        self.assertEqual(effects.lane_delay_weeks("main"), 3)

    def test_supplier_failure_stops_the_factory(self):
        company_obj = company()
        failure = shock("supplier_failure", target={"supplier": "primary"}, severity=[1.0, 1.0])
        instance = failure.draw(random.Random(1))
        self.assertEqual(
            effects_for_week([instance], 0, company_obj).supplier_capacity_mult("primary"), 0.0
        )

    def test_route_cut_adds_delay_and_freight(self):
        company_obj = company()
        cut = shock("route_cut", target={"lane": "main"}, severity=[0.5, 0.5],
                    delay_weeks=4, freight_increase=1.0)
        instance = cut.draw(random.Random(1))
        effects = effects_for_week([instance], 0, company_obj)
        self.assertEqual(effects.lane_capacity_mult("main"), 0.5)
        self.assertEqual(effects.lane_delay_weeks("main"), 4)
        self.assertAlmostEqual(effects.freight_mult("main"), 2.0)

    def test_two_shocks_on_one_supplier_compound(self):
        company_obj = company()
        first = shock("tariff", id="a", severity=[0.5, 0.5]).draw(random.Random(1))
        second = shock("tariff", id="b", severity=[0.5, 0.5]).draw(random.Random(2))
        effects = effects_for_week([first, second], 0, company_obj)
        self.assertAlmostEqual(effects.supplier_cost_mult("primary"), 2.25)
        self.assertEqual(sorted(effects.active), ["a", "b"])

    def test_demand_surge_raises_demand(self):
        company_obj = company()
        surge = shock("demand_surge", target={"country": "CN"}, severity=[0.5, 0.5])
        instance = surge.draw(random.Random(1))
        self.assertAlmostEqual(effects_for_week([instance], 0, company_obj).demand_multiplier, 1.5)


class ShockFileTest(unittest.TestCase):
    def test_every_kind_has_a_default_severity(self):
        self.assertEqual(set(DEFAULT_SEVERITY), set(SHOCK_KINDS))

    def test_unknown_kind_is_refused(self):
        with self.assertRaisesRegex(ConfigError, "unknown kind"):
            load_shock({"id": "x", "kind": "alien_invasion", "target": {"country": "CN"}})

    def test_inverted_severity_is_refused(self):
        with self.assertRaisesRegex(ConfigError, "inverted"):
            load_shock({"id": "x", "kind": "tariff", "target": {"country": "CN"},
                        "severity": [0.6, 0.2]})

    def test_severity_above_one_is_refused(self):
        with self.assertRaisesRegex(ConfigError, "severity"):
            load_shock({"id": "x", "kind": "tariff", "target": {"country": "CN"},
                        "start_week": 0, "severity": 1.5})

    def test_jitter_moves_the_start_week_within_bounds(self):
        company_obj = company(horizon=52)
        shk = shock("tariff", start_week=10, jitter_weeks=3, severity=[0.2, 0.2])
        starts = {shk.draw(random.Random(seed)).start_week for seed in range(60)}
        self.assertTrue(min(starts) >= 7)
        self.assertTrue(max(starts) <= 13)
        self.assertGreater(len(starts), 1)

    def test_severity_is_drawn_from_the_range(self):
        shk = shock("tariff", severity=[0.2, 0.4])
        values = [shk.draw(random.Random(seed)).severity for seed in range(50)]
        self.assertTrue(all(0.2 <= v <= 0.4 for v in values))
        self.assertGreater(max(values) - min(values), 0.05)


if __name__ == "__main__":
    unittest.main()
