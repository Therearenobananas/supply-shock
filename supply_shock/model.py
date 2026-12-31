"""The company model: suppliers, shipping lanes, products, inventory policies.

Everything here is a plain dataclass built from JSON, so a company's supply
chain can be described in a config file instead of code.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


class ConfigError(ValueError):
    """A company or scenario file is missing something the simulator needs."""


def _field(raw: Dict[str, Any], key: str, where: str) -> Any:
    if key not in raw:
        raise ConfigError(f"{where}: missing required field '{key}'")
    return raw[key]


def _text(raw: Dict[str, Any], key: str, where: str, default: Optional[str] = None) -> str:
    if key not in raw:
        if default is None:
            raise ConfigError(f"{where}: missing required field '{key}'")
        return default
    value = raw[key]
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"{where}: '{key}' must be a non-empty string")
    return value


def _number(
    raw: Dict[str, Any],
    key: str,
    where: str,
    default: Optional[float] = None,
    minimum: Optional[float] = None,
    maximum: Optional[float] = None,
) -> float:
    if key not in raw:
        if default is None:
            raise ConfigError(f"{where}: missing required field '{key}'")
        value = default
    else:
        value = raw[key]
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigError(f"{where}: '{key}' must be a number, got {value!r}")
    value = float(value)
    if minimum is not None and value < minimum:
        raise ConfigError(f"{where}: '{key}' must be at least {minimum}, got {value}")
    if maximum is not None and value > maximum:
        raise ConfigError(f"{where}: '{key}' must be at most {maximum}, got {value}")
    return value


def _integer(raw: Dict[str, Any], key: str, where: str, default: Optional[int] = None,
             minimum: Optional[int] = None) -> int:
    value = _number(raw, key, where, default=default, minimum=minimum)
    if value != int(value):
        raise ConfigError(f"{where}: '{key}' must be a whole number, got {value}")
    return int(value)


@dataclass(frozen=True)
class Supplier:
    """A factory or vendor that makes one or more of your products."""

    id: str
    name: str
    country: str
    unit_cost: float
    lead_time_weeks: int
    weekly_capacity: int
    on_time_rate: float = 1.0
    min_order_qty: int = 1

    @classmethod
    def from_dict(cls, supplier_id: str, raw: Dict[str, Any]) -> "Supplier":
        where = f"supplier '{supplier_id}'"
        if not isinstance(raw, dict):
            raise ConfigError(f"{where}: must be an object")
        return cls(
            id=supplier_id,
            name=_text(raw, "name", where, default=supplier_id),
            country=_text(raw, "country", where),
            unit_cost=_number(raw, "unit_cost", where, minimum=0.01),
            lead_time_weeks=_integer(raw, "lead_time_weeks", where, minimum=0),
            weekly_capacity=_integer(raw, "weekly_capacity", where, minimum=1),
            on_time_rate=_number(raw, "on_time_rate", where, default=1.0, minimum=0.0, maximum=1.0),
            min_order_qty=_integer(raw, "min_order_qty", where, default=1, minimum=1),
        )


@dataclass(frozen=True)
class Lane:
    """A shipping route from a supplier's port to your warehouse."""

    id: str
    name: str
    mode: str
    origin_country: str
    transit_weeks: int
    freight_per_unit: float
    weekly_capacity: int
    reliability: float = 1.0

    @classmethod
    def from_dict(cls, lane_id: str, raw: Dict[str, Any]) -> "Lane":
        where = f"lane '{lane_id}'"
        if not isinstance(raw, dict):
            raise ConfigError(f"{where}: must be an object")
        return cls(
            id=lane_id,
            name=_text(raw, "name", where, default=lane_id),
            mode=_text(raw, "mode", where, default="ocean"),
            origin_country=_text(raw, "origin_country", where, default=""),
            transit_weeks=_integer(raw, "transit_weeks", where, minimum=0),
            freight_per_unit=_number(raw, "freight_per_unit", where, minimum=0.0),
            weekly_capacity=_integer(raw, "weekly_capacity", where, minimum=1),
            reliability=_number(raw, "reliability", where, default=1.0, minimum=0.0, maximum=1.0),
        )


@dataclass(frozen=True)
class InventoryPolicy:
    """How much stock you hold and when you reorder."""

    on_hand: int
    reorder_point: int
    order_quantity: int
    holding_cost_per_unit_week: float
    stockout_penalty_per_unit: float

    @classmethod
    def from_dict(cls, raw: Dict[str, Any], where: str) -> "InventoryPolicy":
        if not isinstance(raw, dict):
            raise ConfigError(f"{where}: 'inventory' must be an object")
        policy = cls(
            on_hand=_integer(raw, "on_hand", where, minimum=0),
            reorder_point=_integer(raw, "reorder_point", where, minimum=0),
            order_quantity=_integer(raw, "order_quantity", where, minimum=1),
            holding_cost_per_unit_week=_number(
                raw, "holding_cost_per_unit_week", where, minimum=0.0
            ),
            stockout_penalty_per_unit=_number(
                raw, "stockout_penalty_per_unit", where, minimum=0.0
            ),
        )
        return policy


@dataclass(frozen=True)
class Product:
    """One item you import, with its demand and its single primary source."""

    id: str
    name: str
    unit_price: float
    weekly_demand: float
    demand_cv: float
    supplier_id: str
    lane_id: str
    inventory: InventoryPolicy
    seasonality: Tuple[float, ...] = ()
    unit_cost: Optional[float] = None

    @classmethod
    def from_dict(cls, raw: Dict[str, Any], where: str) -> "Product":
        if not isinstance(raw, dict):
            raise ConfigError(f"{where}: must be an object")
        product_id = _text(raw, "id", where)
        where = f"product '{product_id}'"
        seasonality_raw = raw.get("seasonality", [])
        if not isinstance(seasonality_raw, list) or not seasonality_raw:
            seasonality: Tuple[float, ...] = ()
        else:
            values = []
            for index, value in enumerate(seasonality_raw):
                if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
                    raise ConfigError(
                        f"{where}: seasonality[{index}] must be a positive number"
                    )
                values.append(float(value))
            seasonality = tuple(values)
        return cls(
            id=product_id,
            name=_text(raw, "name", where, default=product_id),
            unit_price=_number(raw, "unit_price", where, minimum=0.01),
            weekly_demand=_number(raw, "weekly_demand", where, minimum=1.0),
            demand_cv=_number(raw, "demand_cv", where, default=0.2, minimum=0.0, maximum=1.5),
            supplier_id=_text(raw, "supplier", where),
            lane_id=_text(raw, "lane", where),
            inventory=InventoryPolicy.from_dict(_field(raw, "inventory", where), where),
            seasonality=seasonality,
            unit_cost=(
                _number(raw, "unit_cost", where, minimum=0.01) if "unit_cost" in raw else None
            ),
        )


@dataclass(frozen=True)
class Company:
    """A whole importer: its products, suppliers and lanes."""

    name: str
    description: str
    currency: str
    horizon_weeks: int
    service_target: float
    capital_cost_rate: float
    products: Tuple[Product, ...]
    suppliers: Dict[str, Supplier]
    lanes: Dict[str, Lane]

    @classmethod
    def from_dict(cls, raw: Dict[str, Any]) -> "Company":
        if not isinstance(raw, dict):
            raise ConfigError("company file must contain a JSON object")
        name = _text(raw, "name", "company")
        suppliers_raw = _field(raw, "suppliers", "company")
        lanes_raw = _field(raw, "lanes", "company")
        products_raw = _field(raw, "products", "company")
        if not isinstance(suppliers_raw, dict) or not suppliers_raw:
            raise ConfigError("company: 'suppliers' must be a non-empty object")
        if not isinstance(lanes_raw, dict) or not lanes_raw:
            raise ConfigError("company: 'lanes' must be a non-empty object")
        if not isinstance(products_raw, list) or not products_raw:
            raise ConfigError("company: 'products' must be a non-empty list")

        suppliers = {
            sid: Supplier.from_dict(sid, body) for sid, body in suppliers_raw.items()
        }
        lanes = {lid: Lane.from_dict(lid, body) for lid, body in lanes_raw.items()}
        products: List[Product] = []
        seen = set()
        for index, body in enumerate(products_raw):
            product = Product.from_dict(body, f"products[{index}]")
            if product.id in seen:
                raise ConfigError(f"company: duplicate product id '{product.id}'")
            seen.add(product.id)
            if product.supplier_id not in suppliers:
                raise ConfigError(
                    f"product '{product.id}': unknown supplier '{product.supplier_id}'"
                )
            if product.lane_id not in lanes:
                raise ConfigError(f"product '{product.id}': unknown lane '{product.lane_id}'")
            products.append(product)

        company = cls(
            name=name,
            description=_text(raw, "description", "company", default=""),
            currency=_text(raw, "currency", "company", default="USD"),
            horizon_weeks=_integer(raw, "horizon_weeks", "company", default=52, minimum=4),
            service_target=_number(raw, "service_target", "company", default=0.95,
                                    minimum=0.0, maximum=1.0),
            capital_cost_rate=_number(raw, "capital_cost_rate", "company", default=0.08,
                                       minimum=0.0),
            products=tuple(products),
            suppliers=suppliers,
            lanes=lanes,
        )
        return company

    # -- lookups ---------------------------------------------------------
    def product(self, product_id: str) -> Product:
        for product in self.products:
            if product.id == product_id:
                return product
        raise ConfigError(f"unknown product '{product_id}'")

    def supplier(self, supplier_id: str) -> Supplier:
        try:
            return self.suppliers[supplier_id]
        except KeyError:
            raise ConfigError(f"unknown supplier '{supplier_id}'") from None

    def lane(self, lane_id: str) -> Lane:
        try:
            return self.lanes[lane_id]
        except KeyError:
            raise ConfigError(f"unknown lane '{lane_id}'") from None

    def unit_cost_for(self, product: Product, supplier: Supplier) -> float:
        """What you pay per unit: the product's own price at its primary supplier,
        otherwise the supplier's standard price."""

        if product.unit_cost is not None and supplier.id == product.supplier_id:
            return product.unit_cost
        return supplier.unit_cost

    def supplier_ids_in(self, country: str) -> List[str]:
        return [sid for sid, s in self.suppliers.items() if s.country.lower() == country.lower()]


def load_company(path: str | Path) -> Company:
    """Read a company JSON file."""

    path = Path(path)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ConfigError(f"no such file: {path}") from None
    except json.JSONDecodeError as error:
        raise ConfigError(f"{path}: not valid JSON ({error})") from None
    return Company.from_dict(raw)
