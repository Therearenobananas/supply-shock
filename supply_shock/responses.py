"""Responses: the moves a company can make when a shock hits.

Each response is a small, explicit change to how the company buys or ships,
plus what that change costs. The engine runs every response against the same
shock draws and reports the cheapest one first.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Optional

from .model import Company, ConfigError, _field, _integer, _number, _text

RESPONSE_KINDS = ("dual_source", "reroute", "buffer_stock", "prebuy", "air_freight")

KIND_HELP = {
    "dual_source": "split buying between your current supplier and a second one",
    "reroute": "send some volume over a different lane",
    "buffer_stock": "hold extra units so a gap cannot empty you out",
    "prebuy": "order extra early, at the old price",
    "air_freight": "fly the urgent units when cover runs thin",
}


@dataclass(frozen=True)
class Response:
    """One option the company can take, with its cost and timing."""

    id: str
    name: str
    kind: str
    description: str
    params: Dict[str, Any]
    setup_cost: float = 0.0
    ongoing_cost_per_week: float = 0.0
    assumptions: str = ""
    deactivate_week: Optional[int] = None

    @property
    def product_id(self) -> str:
        return str(self.params["product"])

    @property
    def activation_week(self) -> int:
        return int(self.params.get("activation_week", 0))

    def active_in(self, week: int) -> bool:
        if week < self.activation_week:
            return False
        return self.deactivate_week is None or week < self.deactivate_week


def load_response(raw: Dict[str, Any], company: Company, where: str) -> Response:
    if not isinstance(raw, dict):
        raise ConfigError(f"{where}: must be an object")
    response_id = _text(raw, "id", where)
    where = f"response '{response_id}'"
    kind = _text(raw, "kind", where)
    if kind not in RESPONSE_KINDS:
        raise ConfigError(
            f"{where}: unknown kind '{kind}' (use one of {', '.join(RESPONSE_KINDS)})"
        )
    params_raw = _field(raw, "params", where)
    if not isinstance(params_raw, dict):
        raise ConfigError(f"{where}: 'params' must be an object")
    params: Dict[str, Any] = dict(params_raw)

    product_id = _text(params, "product", f"{where} params")
    product = company.product(product_id)
    params["product"] = product.id
    params["activation_week"] = _integer(
        params, "activation_week", f"{where} params", default=0, minimum=0
    )

    if kind == "dual_source":
        supplier_id = _text(params, "supplier", f"{where} params")
        company.supplier(supplier_id)
        params["supplier"] = supplier_id
        lane_id = params.get("lane") or product.lane_id
        params["lane"] = company.lane(str(lane_id)).id
        params["share"] = _number(params, "share", f"{where} params", minimum=0.01, maximum=0.99)
    elif kind == "reroute":
        from_lane = _text(params, "from_lane", f"{where} params")
        to_lane = _text(params, "to_lane", f"{where} params")
        params["from_lane"] = company.lane(from_lane).id
        params["to_lane"] = company.lane(to_lane).id
        if params["from_lane"] == params["to_lane"]:
            raise ConfigError(f"{where}: from_lane and to_lane are the same lane")
        params["share"] = _number(params, "share", f"{where} params", minimum=0.01, maximum=1.0)
    elif kind == "buffer_stock":
        params["units"] = _integer(params, "units", f"{where} params", minimum=1)
    elif kind == "prebuy":
        params["units"] = _integer(params, "units", f"{where} params", minimum=1)
    elif kind == "air_freight":
        params["share"] = _number(params, "share", f"{where} params", default=1.0,
                                   minimum=0.01, maximum=1.0)
        params["cost_multiplier"] = _number(
            params, "cost_multiplier", f"{where} params", default=6.0, minimum=1.0
        )
        params["lead_time_weeks"] = _integer(
            params, "lead_time_weeks", f"{where} params", default=1, minimum=1
        )
        params["max_units_per_week"] = _integer(
            params, "max_units_per_week", f"{where} params", default=200, minimum=1
        )
        params["trigger_cover_weeks"] = _number(
            params, "trigger_cover_weeks", f"{where} params", default=3.0, minimum=0.0
        )

    deactivate_week = raw.get("deactivate_week")
    if deactivate_week is not None:
        deactivate_week = _integer(
            {"d": deactivate_week}, "d", where, minimum=1
        )
        if deactivate_week <= params["activation_week"]:
            raise ConfigError(
                f"{where}: deactivate_week must be after activation_week"
            )

    return Response(
        id=response_id,
        name=_text(raw, "name", where, default=response_id),
        kind=kind,
        description=_text(raw, "description", where, default=""),
        params=params,
        setup_cost=_number(raw, "setup_cost", where, default=0.0, minimum=0.0),
        ongoing_cost_per_week=_number(
            raw, "ongoing_cost_per_week", where, default=0.0, minimum=0.0
        ),
        assumptions=_text(raw, "assumptions", where, default=""),
        deactivate_week=deactivate_week,
    )
