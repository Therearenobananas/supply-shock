"""The company file: what it accepts, what it refuses."""

import json
import tempfile
import unittest
from pathlib import Path

from supply_shock.model import Company, ConfigError, load_company

from .fixtures import company, company_dict


class CompanyLoadingTest(unittest.TestCase):
    def test_builds_a_company(self):
        company_obj = company()
        self.assertEqual(company_obj.name, "Test Importer")
        self.assertEqual(len(company_obj.products), 1)
        self.assertEqual(company_obj.product("widget").supplier_id, "primary")
        self.assertEqual(company_obj.supplier("primary").unit_cost, 10.0)
        self.assertEqual(company_obj.lane("main").transit_weeks, 1)

    def test_product_unit_cost_overrides_the_supplier_price(self):
        raw = company_dict(supplier_cost=10.0)
        raw["products"][0]["unit_cost"] = 7.5
        company_obj = Company.from_dict(raw)
        product = company_obj.product("widget")
        self.assertEqual(
            company_obj.unit_cost_for(product, company_obj.supplier("primary")), 7.5
        )

    def test_unknown_supplier_is_refused(self):
        raw = company_dict()
        raw["products"][0]["supplier"] = "nobody"
        with self.assertRaisesRegex(ConfigError, "unknown supplier"):
            Company.from_dict(raw)

    def test_unknown_lane_is_refused(self):
        raw = company_dict()
        raw["products"][0]["lane"] = "nowhere"
        with self.assertRaisesRegex(ConfigError, "unknown lane"):
            Company.from_dict(raw)

    def test_duplicate_product_ids_are_refused(self):
        raw = company_dict()
        raw["products"].append(dict(raw["products"][0]))
        with self.assertRaisesRegex(ConfigError, "duplicate product id"):
            Company.from_dict(raw)

    def test_missing_required_field_names_the_field(self):
        raw = company_dict()
        del raw["products"][0]["weekly_demand"]
        with self.assertRaisesRegex(ConfigError, "weekly_demand"):
            Company.from_dict(raw)

    def test_negative_cost_is_refused(self):
        raw = company_dict()
        raw["suppliers"]["primary"]["unit_cost"] = -1
        with self.assertRaisesRegex(ConfigError, "unit_cost"):
            Company.from_dict(raw)

    def test_seasonality_must_be_positive(self):
        raw = company_dict()
        raw["products"][0]["seasonality"] = [1.0, 0.0]
        with self.assertRaisesRegex(ConfigError, "seasonality"):
            Company.from_dict(raw)

    def test_short_horizon_is_refused(self):
        raw = company_dict()
        raw["horizon_weeks"] = 2
        with self.assertRaisesRegex(ConfigError, "horizon_weeks"):
            Company.from_dict(raw)

    def test_missing_file(self):
        with self.assertRaisesRegex(ConfigError, "no such file"):
            load_company("/nonexistent/company.json")

    def test_broken_json(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "broken.json"
            path.write_text("{not json", encoding="utf-8")
            with self.assertRaisesRegex(ConfigError, "not valid JSON"):
                load_company(path)

    def test_loads_the_demo_company(self):
        root = Path(__file__).resolve().parent.parent
        company_obj = load_company(root / "examples" / "demo_company.json")
        self.assertEqual(len(company_obj.products), 4)
        self.assertTrue(all(p.inventory.order_quantity > 0 for p in company_obj.products))
        for product in company_obj.products:
            self.assertIn(product.supplier_id, company_obj.suppliers)
            self.assertIn(product.lane_id, company_obj.lanes)

    def test_demo_scenarios_load_and_reference_real_things(self):
        from supply_shock.shocks import load_scenario

        root = Path(__file__).resolve().parent.parent
        company_obj = load_company(root / "examples" / "demo_company.json")
        files = sorted((root / "examples" / "scenarios").glob("*.json"))
        self.assertGreaterEqual(len(files), 4)
        for path in files:
            scenario = load_scenario(path, company_obj)
            self.assertTrue(scenario.shocks, path.name)
            product_ids = {product.id for product in company_obj.products}
            for response in scenario.responses:
                self.assertIn(response.product_id, product_ids)


if __name__ == "__main__":
    unittest.main()
