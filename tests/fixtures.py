"""Small companies and scenarios the tests build on."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from supply_shock.model import Company
from supply_shock.shocks import Scenario, Shock


def company_dict(
    horizon: int = 12,
    demand: int = 100,
    supplier_cost: float = 10.0,
    lead_time: int = 1,
    supplier_capacity: int = 1000,
    lane_transit: int = 1,
    lane_freight: float = 1.0,
    lane_capacity: int = 1000,
    on_hand: int = 0,
    reorder_point: int = 200,
    order_quantity: int = 400,
    products: Optional[List[Dict[str, Any]]] = None,
    suppliers: Optional[Dict[str, Dict[str, Any]]] = None,
    lanes: Optional[Dict[str, Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    return {
        "name": "Test Importer",
        "description": "A one-product company for tests.",
        "currency": "USD",
        "horizon_weeks": horizon,
        "service_target": 0.95,
        "capital_cost_rate": 0.08,
        "suppliers": suppliers
        or {
            "primary": {
                "name": "Primary Factory",
                "country": "CN",
                "unit_cost": supplier_cost,
                "lead_time_weeks": lead_time,
                "weekly_capacity": supplier_capacity,
            }
        },
        "lanes": lanes
        or {
            "main": {
                "name": "Main Lane",
                "mode": "ocean",
                "origin_country": "CN",
                "transit_weeks": lane_transit,
                "freight_per_unit": lane_freight,
                "weekly_capacity": lane_capacity,
            }
        },
        "products": products
        or [
            {
                "id": "widget",
                "name": "Widget",
                "unit_price": 30.0,
                "unit_cost": supplier_cost,
                "weekly_demand": demand,
                "demand_cv": 0.0,
                "supplier": "primary",
                "lane": "main",
                "inventory": {
                    "on_hand": on_hand,
                    "reorder_point": reorder_point,
                    "order_quantity": order_quantity,
                    "holding_cost_per_unit_week": 0.01,
                    "stockout_penalty_per_unit": 20.0,
                },
            }
        ],
    }


def company(**kwargs: Any) -> Company:
    return Company.from_dict(company_dict(**kwargs))


def scenario(
    shocks: List[Shock],
    responses: List[Any] = (),
    name: str = "Test shock",
    description: str = "A shock built in a test.",
) -> Scenario:
    return Scenario(
        id="test",
        name=name,
        description=description,
        shocks=tuple(shocks),
        responses=tuple(responses),
    )


def shock(kind: str = "tariff", **kwargs: Any) -> Shock:
    body = {
        "id": kwargs.pop("id", "s1"),
        "kind": kind,
        "name": kwargs.pop("name", "Shock"),
        "description": "Built in a test.",
        "start_week": kwargs.pop("start_week", 0),
        "target": kwargs.pop("target", {"country": "CN"}),
    }
    body.update(kwargs)
    from supply_shock.shocks import load_shock

    return load_shock(body)
