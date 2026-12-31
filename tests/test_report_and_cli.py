"""The report, the JSON export, the command line, and response validation."""

import io
import json
import unittest
from contextlib import redirect_stdout

from supply_shock.cli import main
from supply_shock.engine import evaluate
from supply_shock.model import ConfigError, load_company
from supply_shock.report import analysis_to_dict, money, pct, render_analysis
from supply_shock.responses import load_response
from supply_shock.shocks import load_scenario

from .fixtures import company, company_dict, scenario, shock


class ResponseValidationTest(unittest.TestCase):
    def setUp(self):
        self.company = company()

    def test_unknown_kind(self):
        with self.assertRaisesRegex(ConfigError, "unknown kind"):
            load_response(
                {"id": "r", "kind": "wishful_thinking", "params": {"product": "widget"}},
                self.company, "test",
            )

    def test_share_out_of_range(self):
        with self.assertRaisesRegex(ConfigError, "share"):
            load_response(
                {"id": "r", "kind": "dual_source",
                 "params": {"product": "widget", "supplier": "primary", "share": 1.5}},
                self.company, "test",
            )

    def test_reroute_to_the_same_lane(self):
        with self.assertRaisesRegex(ConfigError, "same lane"):
            load_response(
                {"id": "r", "kind": "reroute",
                 "params": {"product": "widget", "from_lane": "main", "to_lane": "main",
                            "share": 0.5}},
                self.company, "test",
            )

    def test_unknown_product(self):
        with self.assertRaisesRegex(ConfigError, "unknown product"):
            load_response(
                {"id": "r", "kind": "buffer_stock",
                 "params": {"product": "gizmo", "units": 10}},
                self.company, "test",
            )

    def test_unknown_supplier(self):
        with self.assertRaisesRegex(ConfigError, "unknown supplier"):
            load_response(
                {"id": "r", "kind": "dual_source",
                 "params": {"product": "widget", "supplier": "ghost", "share": 0.5}},
                self.company, "test",
            )

    def test_deactivate_before_activate(self):
        with self.assertRaisesRegex(ConfigError, "deactivate_week"):
            load_response(
                {"id": "r", "kind": "buffer_stock",
                 "params": {"product": "widget", "units": 10, "activation_week": 5},
                 "deactivate_week": 3},
                self.company, "test",
            )

    def test_negative_setup_cost(self):
        with self.assertRaisesRegex(ConfigError, "setup_cost"):
            load_response(
                {"id": "r", "kind": "buffer_stock",
                 "params": {"product": "widget", "units": 10}, "setup_cost": -5},
                self.company, "test",
            )

    def test_active_window(self):
        resp = load_response(
            {"id": "r", "kind": "buffer_stock",
             "params": {"product": "widget", "units": 10, "activation_week": 4},
             "deactivate_week": 8},
            self.company, "test",
        )
        self.assertFalse(resp.active_in(3))
        self.assertTrue(resp.active_in(4))
        self.assertTrue(resp.active_in(7))
        self.assertFalse(resp.active_in(8))


class FormattingTest(unittest.TestCase):
    def test_money(self):
        self.assertEqual(money(1234.4), "USD 1,234")
        self.assertEqual(money(12.5), "USD 13")
        self.assertEqual(money(-4000), "-USD 4,000")
        self.assertEqual(money(5, "EUR"), "EUR 5")

    def test_pct(self):
        self.assertEqual(pct(0.9512), "95.1%")


class ReportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        company_obj = company(horizon=12, demand=100, on_hand=150, reorder_point=300)
        closure = shock("port_closure", target={"lane": "main"}, severity=[1.0, 1.0],
                        start_week=2, duration_weeks=6, name="Port closure")
        buffer = load_response(
            {"id": "buf", "kind": "buffer_stock", "name": "Build a buffer",
             "params": {"product": "widget", "units": 600, "activation_week": 1},
             "setup_cost": 0},
            company_obj, "test",
        )
        cls.analysis = evaluate(
            company_obj, scenario([closure], [buffer], name="Port closure",
                                  description="The port shuts for six weeks."),
            trials=10, seed=6,
        )

    def test_report_has_the_sections_a_person_needs(self):
        text = render_analysis(self.analysis)
        for heading in ("SUPPLY SHOCK REPORT", "WHAT HAPPENS IF YOU DO NOTHING",
                        "WHERE IT BREAKS", "WHAT YOU CAN DO, CHEAPEST FIRST",
                        "HOW TO READ THIS"):
            self.assertIn(heading, text)
        self.assertIn("Port closure", text)
        self.assertIn("Widget", text)
        self.assertIn("USD", text)

    def test_report_hides_products_when_asked(self):
        text = render_analysis(self.analysis, show_products=False)
        self.assertNotIn("units short", text)

    def test_json_export_round_trips(self):
        payload = analysis_to_dict(self.analysis)
        encoded = json.dumps(payload)
        decoded = json.loads(encoded)
        self.assertEqual(decoded["scenario"]["name"], "Port closure")
        self.assertEqual(decoded["company"]["name"], "Test Importer")
        self.assertIn("mean_cost", decoded["shocked"])
        self.assertEqual(decoded["responses"][0]["id"], "buf")
        self.assertGreater(decoded["cost_delta"], 0)

    def test_json_export_includes_a_portfolio_when_one_pays_off(self):
        payload = analysis_to_dict(self.analysis)
        self.assertIsNotNone(payload["portfolio"])
        self.assertGreater(payload["portfolio"]["net_benefit"], 0)


class CliTest(unittest.TestCase):
    def run_cli(self, argv):
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            code = main(argv)
        return code, buffer.getvalue()

    def test_list(self):
        code, output = self.run_cli(["list"])
        self.assertEqual(code, 0)
        self.assertIn("Northwind Home Goods", output)
        self.assertIn("tariff_regime_change", output)

    def test_run_one_scenario_as_json(self):
        code, output = self.run_cli(["run", "supplier_failure", "--trials", "5", "--json"])
        self.assertEqual(code, 0)
        payload = json.loads(output)
        self.assertIn("shocked", payload)
        self.assertGreater(len(payload["responses"]), 0)

    def test_run_one_scenario_as_report(self):
        code, output = self.run_cli(["run", "route_conflict", "--trials", "5"])
        self.assertEqual(code, 0)
        self.assertIn("SUPPLY SHOCK REPORT", output)

    def test_run_all(self):
        code, output = self.run_cli(["all", "--trials", "4"])
        self.assertEqual(code, 0)
        self.assertIn("EVERY SCENARIO AT ONCE", output)
        self.assertIn("Red Sea route cut", output)

    def test_unknown_scenario_exits_with_two(self):
        with redirect_stdout(io.StringIO()):
            code = main(["run", "no_such_scenario"])
        self.assertEqual(code, 2)

    def test_bad_company_file_exits_with_two(self):
        with redirect_stdout(io.StringIO()):
            code = main(["run", "port_closure", "--company", "/nope.json"])
        self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main()
