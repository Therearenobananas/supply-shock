"""Turning an analysis into something a non-technical person can read."""

from __future__ import annotations

from typing import Any, Dict, List

from .engine import Analysis, ResponseResult, ScenarioOutcome

LINE = "=" * 74
THIN = "-" * 74


def money(amount: float, currency: str = "USD") -> str:
    """Whole units, because these are averages of simulated years, not invoices."""

    sign = "-" if amount < 0 else ""
    return f"{sign}{currency} {int(abs(amount) + 0.5):,}"


def pct(value: float) -> str:
    return f"{value * 100:.1f}%"


def _scenario_lines(analysis: Analysis) -> List[str]:
    return [analysis.scenario_description] if analysis.scenario_description else []


def _product_lines(analysis: Analysis, currency: str) -> List[str]:
    summary = analysis.shocked.product_summary()
    calm = analysis.calm.product_summary()
    lines = [
        f"{'product':<34}{'fill':>8}{'no shock':>11}{'units short':>14}{'landed cost':>16}",
        THIN,
    ]
    for product in analysis.company.products:
        row = summary.get(product.id, {})
        base = calm.get(product.id, {})
        name = product.name[:32]
        lines.append(
            f"{name:<34}{pct(row.get('fill_rate', 0)):>8}"
            f"{pct(base.get('fill_rate', 0)):>11}"
            f"{row.get('lost_units', 0):>14,.0f}"
            f"{money(row.get('landed_cost', 0), currency):>16}"
        )
    return lines


def _exposure_lines(analysis: Analysis) -> List[str]:
    exposed = [e for e in analysis.exposure if e["exposed"]]
    if not exposed:
        return ["Nothing you buy runs through what this shock hits. The pain is indirect."]
    share = sum(e["share_of_volume_exposed"] for e in analysis.exposure) / max(
        1, len(analysis.exposure)
    )
    lines = [f"{pct(share)} of your product lines depend on something this shock hits:"]
    for entry in exposed:
        lines.append(f"  - {entry['product_name']}: {', '.join(entry['reasons'])}")
    return lines


def _response_table(analysis: Analysis, currency: str) -> List[str]:
    if not analysis.responses:
        return ["No responses were configured for this scenario."]
    lines = [
        f"{'#':<3}{'response':<46}{'net benefit':>13}{'cost to run':>13}{'fill':>7}",
        THIN,
    ]
    for index, result in enumerate(analysis.responses, start=1):
        response = result.response
        lines.append(
            f"{index:<3}{response.name[:44]:<46}"
            f"{money(result.net_benefit, currency):>13}"
            f"{money(response.setup_cost, currency):>13}"
            f"{pct(result.outcome.mean_fill_rate):>7}"
        )
    return lines


def render_analysis(analysis: Analysis, show_products: bool = True) -> str:
    company = analysis.company
    currency = company.currency
    calm = analysis.calm
    shocked = analysis.shocked
    target = company.service_target
    out: List[str] = []

    out.append(LINE)
    out.append(f" SUPPLY SHOCK REPORT  |  {company.name}")
    out.append(f" Scenario: {analysis.scenario_name}")
    out.append(f" {shocked.trials} simulated years, {company.horizon_weeks} weeks each")
    out.append(LINE)
    out.append("")

    description = _scenario_lines(analysis)
    if description:
        out.extend(_wrap(description[0]))
        out.append("")

    cost_delta = analysis.cost_delta
    fill = shocked.mean_fill_rate
    out.append("WHAT HAPPENS IF YOU DO NOTHING")
    out.append(THIN)
    out.append(
        f"  Extra cost:        {money(cost_delta, currency)} a year on average "
        f"({pct(cost_delta / calm.mean_cost) if calm.mean_cost else 'n/a'} more)"
    )
    out.append(
        f"  Range:            {money(shocked.p10_cost - calm.p10_cost, currency)} in a good year, "
        f"{money(shocked.p90_cost - calm.p90_cost, currency)} in a bad one"
    )
    out.append(
        f"  Service level:    {pct(fill)} of demand shipped "
        f"(was {pct(calm.mean_fill_rate)}, target {pct(target)})"
    )
    out.append(
        f"  Lost sales:       {shocked.mean_lost:,.0f} units a year, "
        f"about {money(shocked.mean_lost * _average_margin(analysis), currency)} of margin"
    )
    if fill < target:
        out.append(f"  Verdict:          misses your {pct(target)} service target by "
                   f"{(target - fill) * 100:.1f} points")
    else:
        out.append(f"  Verdict:          holds your {pct(target)} service target, at a price")
    out.append("")

    out.append("WHERE IT BREAKS")
    out.append(THIN)
    out.extend(_wrap_lines(_exposure_lines(analysis)))
    out.append("")
    if show_products:
        out.extend(_product_lines(analysis, currency))
        out.append("")

    out.append("WHAT YOU CAN DO, CHEAPEST FIRST")
    out.append(THIN)
    out.extend(_response_table(analysis, currency))
    out.append("")

    if analysis.portfolio is not None and analysis.portfolio.net_benefit > 0:
        plan = analysis.portfolio
        names = [r.response.name for r in analysis.responses
                 if r.response.id in plan.outcome.plan_ids]
        out.append("RECOMMENDED PLAN")
        out.append(THIN)
        out.extend(_wrap("Do these together: " + "; ".join(names) + "."))
        out.append(
            f"  Net benefit:      {money(plan.net_benefit, currency)} a year"
        )
        out.append(
            f"  Service level:    {pct(plan.outcome.mean_fill_rate)} "
            f"(vs {pct(fill)} doing nothing)"
        )
        plan_worst = plan.outcome.p90_cost - calm.p90_cost
        direction = "down from" if plan_worst < analysis.worst_cost else "against"
        out.append(
            f"  Bad year:         {money(plan_worst, currency)} extra cost, "
            f"{direction} {money(analysis.worst_cost, currency)}"
        )
        out.append("")
    elif analysis.responses:
        best = analysis.responses[0]
        out.append("RECOMMENDED PLAN")
        out.append(THIN)
        out.append(
            f"  None of these options pays for itself under this shock. The cheapest is "
            f"{best.response.name} at {money(-best.net_benefit, currency)} a year of extra cost."
        )
        out.append("")

    out.append("HOW TO READ THIS")
    out.append(THIN)
    out.extend(
        _wrap_lines(
            [
                "Costs cover what you pay suppliers, freight, holding, the cost of the cash "
                "tied up in stock, and the margin you lose on sales you cannot fill.",
                "Each simulated year redraws demand and the severity of the shock, so the "
                "range matters more than any single number.",
                "A response only counts if it beats doing nothing across the same simulated "
                "years, after its own setup cost.",
            ]
        )
    )
    out.append("")
    return "\n".join(out)


def _average_margin(analysis: Analysis) -> float:
    company = analysis.company
    margins = []
    for product in company.products:
        cost = company.unit_cost_for(product, company.supplier(product.supplier_id))
        margins.append(max(0.0, product.unit_price - cost))
    return sum(margins) / len(margins) if margins else 0.0


def _wrap(text: str, width: int = 72) -> List[str]:
    words = text.split()
    lines: List[str] = []
    current = ""
    for word in words:
        if not current:
            current = word
        elif len(current) + 1 + len(word) <= width:
            current += " " + word
        else:
            lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines


def _wrap_lines(lines: List[str], width: int = 70) -> List[str]:
    out: List[str] = []
    for line in lines:
        if line.startswith("  ") or len(line) <= width:
            out.append(line)
            continue
        for piece in _wrap(line, width):
            out.append(piece)
    return out


def _outcome_dict(outcome: ScenarioOutcome) -> Dict[str, Any]:
    return {
        "label": outcome.label,
        "trials": outcome.trials,
        "mean_cost": round(outcome.mean_cost, 2),
        "p10_cost": round(outcome.p10_cost, 2),
        "p50_cost": round(outcome.p50_cost, 2),
        "p90_cost": round(outcome.p90_cost, 2),
        "mean_fill_rate": round(outcome.mean_fill_rate, 4),
        "p10_fill_rate": round(outcome.p10_fill_rate, 4),
        "p90_fill_rate": round(outcome.p90_fill_rate, 4),
        "mean_lost_units": round(outcome.mean_lost, 1),
        "mean_weeks_in_stock": round(
            sum(r.weeks_in_stock for r in outcome.results) / max(1, outcome.trials), 4
        ),
        "plan": list(outcome.plan_ids),
        "products": {
            product_id: {key: round(value, 4) for key, value in row.items()}
            for product_id, row in outcome.product_summary().items()
        },
    }


def _response_dict(result: ResponseResult) -> Dict[str, Any]:
    return {
        "id": result.response.id,
        "name": result.response.name,
        "kind": result.response.kind,
        "description": result.response.description,
        "setup_cost": result.response.setup_cost,
        "net_benefit": round(result.net_benefit, 2),
        "fill_rate": round(result.outcome.mean_fill_rate, 4),
        "fill_delta": round(result.fill_delta, 4),
        "p90_cost": round(result.outcome.p90_cost, 2),
        "payback_ratio": (
            round(result.payback_ratio, 2) if result.payback_ratio is not None else None
        ),
        "assumptions": result.response.assumptions,
    }


def analysis_to_dict(analysis: Analysis) -> Dict[str, Any]:
    company = analysis.company
    payload: Dict[str, Any] = {
        "company": {"name": company.name, "currency": company.currency,
                    "horizon_weeks": company.horizon_weeks,
                    "service_target": company.service_target},
        "scenario": {
            "name": analysis.scenario_name,
            "description": analysis.scenario_description,
        },
        "calm": _outcome_dict(analysis.calm),
        "shocked": _outcome_dict(analysis.shocked),
        "cost_delta": round(analysis.cost_delta, 2),
        "cost_delta_p90": round(analysis.worst_cost, 2),
        "fill_delta": round(analysis.fill_delta, 4),
        "exposure": analysis.exposure,
        "responses": [_response_dict(r) for r in analysis.responses],
        "portfolio": _response_dict(analysis.portfolio) if analysis.portfolio else None,
    }
    return payload


def render_summary_row(analysis: Analysis) -> str:
    currency = analysis.company.currency
    return (
        f"{analysis.scenario_name[:34]:<36}"
        f"{money(analysis.cost_delta, currency):>14}"
        f"{pct(analysis.shocked.mean_fill_rate):>9}"
        f"{pct(analysis.fill_delta):>9}"
        f"{money(analysis.portfolio.net_benefit, currency) if analysis.portfolio else '-':>14}"
    )
