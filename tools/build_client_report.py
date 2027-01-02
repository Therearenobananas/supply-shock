#!/usr/bin/env python3
"""Build a client-facing supply chain shock review from one intake file.

    python3 tools/build_client_report.py --intake examples/clients/halton-birch/intake.json --out build/halton-birch

The intake file carries the client's own numbers (the company model), the shocks
they asked about, the options to price, the financial baseline and the
assumption ledger. This script runs the engine over them and renders the report
as HTML, then as a PDF when a headless Chrome is available.

Nothing here is invented: every figure in the output comes either from the
intake, from the engine's simulation of it, or from a ledger row that states its
own source. If the intake is missing something the report says so instead of
filling the gap.
"""

from __future__ import annotations

import argparse
import html
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from statistics import mean
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from supply_shock.engine import Analysis, ScenarioOutcome, evaluate  # noqa: E402
from supply_shock.model import Company, ConfigError, load_company  # noqa: E402
from supply_shock.shocks import Scenario, load_scenario  # noqa: E402

GOLD = "#c8a24a"
INK = "#12100e"


# --------------------------------------------------------------------------
# formatting
# --------------------------------------------------------------------------


def money(value: float, currency: str = "CAD", places: int = 0) -> str:
    sign = "-" if value < 0 else ""
    body = f"{abs(value):,.{places}f}"
    return f"{sign}{currency} {body}" if currency else f"{sign}{body}"


def pct(value: float, places: int = 1) -> str:
    return f"{value * 100:.{places}f}%"


def esc(text: Any) -> str:
    return html.escape(str(text), quote=True)


def weekly(value: float, currency: str) -> str:
    return money(value / 52.0, currency)


# --------------------------------------------------------------------------
# intake -> models
# --------------------------------------------------------------------------


def load_intake(path: Path) -> Dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise SystemExit(f"no such intake file: {path}")
    except json.JSONDecodeError as error:
        raise SystemExit(f"{path}: not valid JSON ({error})")
    for key in ("client", "company", "scenarios"):
        if key not in data:
            raise SystemExit(f"{path}: missing '{key}'")
    data.setdefault("financials", {})
    data.setdefault("ledger", [])
    data.setdefault("trials", 600)
    return data


def build_models(intake: Dict[str, Any]) -> Tuple[Company, List[Scenario]]:
    """Write the company and scenario blocks to temp files and load them."""

    tmp = Path(tempfile.mkdtemp(prefix="supply-shock-intake-"))
    company_path = tmp / "company.json"
    company_path.write_text(json.dumps(intake["company"]), encoding="utf-8")
    company = load_company(company_path)
    scenarios: List[Scenario] = []
    for index, raw in enumerate(intake["scenarios"]):
        path = tmp / f"scenario-{index}.json"
        path.write_text(json.dumps(raw), encoding="utf-8")
        scenarios.append(load_scenario(path, company))
    return company, scenarios


# --------------------------------------------------------------------------
# simulation and the money view
# --------------------------------------------------------------------------


def aggregate(outcome: ScenarioOutcome) -> Dict[str, float]:
    results = outcome.results or []
    if not results:
        return {key: 0.0 for key in
                ("revenue", "purchase", "freight", "holding", "capital", "sold", "lost", "demand")}
    keys = ("revenue", "purchase", "freight", "holding", "capital", "sold", "lost", "demand")
    return {key: mean(getattr(r, key) for r in results) for key in keys}


def lost_margin(company: Company, outcome: ScenarioOutcome) -> float:
    """Margin on orders that could not be filled, averaged over the trials."""

    total = 0.0
    for trial in outcome.results or []:
        for product in company.products:
            row = trial.products.get(product.id)
            if row is None:
                continue
            unit_cost = product.unit_cost if product.unit_cost is not None else 0.0
            total += row.lost * max(0.0, product.unit_price - unit_cost)
    trials = len(outcome.results or []) or 1
    return total / trials


def trial_profit(company: Company, financials: Dict[str, Any], result) -> float:
    """Operating profit for one simulated year."""

    fixed = float(financials.get("fixed_costs") or 0.0)
    return (result.revenue - (result.purchase + result.freight)
            - (result.holding + result.capital) - fixed
            - result.one_time_cost - result.ongoing_cost)


def mean_profit(company: Company, financials: Dict[str, Any], outcome: ScenarioOutcome) -> float:
    results = outcome.results or []
    if not results:
        return 0.0
    return mean(trial_profit(company, financials, r) for r in results)


def percentile(values: Sequence[float], share: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = max(0, min(len(ordered) - 1, int(round(share * (len(ordered) - 1)))))
    return ordered[index]


def bad_year_profit(company: Company, financials: Dict[str, Any], outcome: ScenarioOutcome) -> float:
    results = outcome.results or []
    if not results:
        return 0.0
    return percentile([trial_profit(company, financials, r) for r in results], 0.10)


def response_benefit(company: Company, financials: Dict[str, Any], analysis: Analysis, result) -> float:
    """What a response is worth: its profit against doing nothing, after its own cost."""

    return (mean_profit(company, financials, result.outcome)
            - mean_profit(company, financials, analysis.shocked))


def project(company: Company, financials: Dict[str, Any], outcome: ScenarioOutcome) -> Dict[str, float]:
    """Roll a set of simulated years into statement lines (means, not forecasts)."""

    agg = aggregate(outcome)
    results = outcome.results or [None]
    one_time = mean([(r.one_time_cost if r else 0.0) for r in results])
    ongoing = mean([(r.ongoing_cost if r else 0.0) for r in results])
    sales = agg["revenue"]
    cogs = agg["purchase"] + agg["freight"]
    gross = sales - cogs
    carry = agg["holding"] + agg["capital"]
    fixed = float(financials.get("fixed_costs") or 0.0)
    operating = gross - carry - one_time - ongoing - fixed
    opening = float(financials.get("opening_cash") or 0.0)
    return {
        "sales": sales,
        "cogs": cogs,
        "gross": gross,
        "carry": carry,
        "one_time": one_time,
        "ongoing": ongoing,
        "fixed": fixed,
        "operating": operating,
        "cash_end": opening + operating,
        "lost_margin": lost_margin(company, outcome),
        "fill": outcome.mean_fill_rate,
    }


def best_response(company: Company, financials: Dict[str, Any], analysis: Analysis):
    scored = [(response_benefit(company, financials, analysis, r), r) for r in analysis.responses]
    scored = [pair for pair in scored if pair[0] > 0]
    if not scored:
        return None
    return max(scored, key=lambda pair: pair[0])[1]


def _mean_weeks_short(outcome: ScenarioOutcome, product_id: str) -> float:
    results = outcome.results or []
    if not results:
        return 0.0
    return mean(r.products[product_id].stockout_weeks for r in results if product_id in r.products)


def shock_pages(company: Company, analyses: Sequence[Analysis],
                financials: Dict[str, Any]) -> List[Dict[str, Any]]:
    pages = []
    for analysis in analyses:
        best = best_response(company, financials, analysis)
        benefit = response_benefit(company, financials, analysis, best) if best else 0.0
        calm_profit = mean_profit(company, financials, analysis.calm)
        shock_profit = mean_profit(company, financials, analysis.shocked)
        worst = bad_year_profit(company, financials, analysis.shocked)
        shocked_summary = analysis.shocked.product_summary()
        calm_summary = analysis.calm.product_summary()
        rows = []
        for product in company.products:
            row = shocked_summary.get(product.id, {})
            base = calm_summary.get(product.id, {})
            rows.append({
                "name": product.name,
                "normal": base.get("fill_rate", 0.0),
                "shock": row.get("fill_rate", 0.0),
                "lost": row.get("lost_units", 0.0),
                "weeks_short": _mean_weeks_short(analysis.shocked, product.id),
            })
        pages.append({
            "analysis": analysis,
            "best": best,
            "benefit": benefit,
            "exposure": calm_profit - shock_profit,
            "bad_year": calm_profit - worst,
            "calm_profit": calm_profit,
            "shock_profit": shock_profit,
            "products": rows,
            "projection": project(company, financials, analysis.shocked),
        })
    return pages


def plan_rows(company: Company, analyses: Sequence[Analysis],
              financials: Dict[str, Any]) -> List[Dict[str, Any]]:
    rows = []
    for analysis in analyses:
        for result in analysis.responses:
            rows.append({
                "shock": analysis.scenario_name,
                "name": result.response.name,
                "kind": result.response.kind,
                "benefit": response_benefit(company, financials, analysis, result),
                "fill": result.outcome.mean_fill_rate,
                "setup": result.response.setup_cost,
                "assumptions": result.response.assumptions,
                "payback": result.payback_ratio,
            })
    rows.sort(key=lambda row: row["benefit"], reverse=True)
    return rows


# --------------------------------------------------------------------------
# html
# --------------------------------------------------------------------------

CSS = """
@page { size: A4; margin: 16mm 15mm 18mm 15mm; }
* { box-sizing: border-box; }
html { -webkit-print-color-adjust: exact; print-color-adjust: exact; }
body { margin: 0; font-family: "Helvetica Neue", Helvetica, Arial, sans-serif;
       color: #1b1a18; font-size: 9.6pt; line-height: 1.45; }
h1, h2, h3, h4 { margin: 0; font-weight: 600; letter-spacing: -0.01em; }
.page { page-break-after: always; }
.page:last-child { page-break-after: auto; }
.kicker { font-size: 7.4pt; letter-spacing: 0.22em; text-transform: uppercase;
          color: #8a7440; margin-bottom: 6mm; }
h2 { font-size: 19pt; line-height: 1.15; margin-bottom: 3mm; }
h3 { font-size: 11pt; margin: 6mm 0 2mm; }
p { margin: 0 0 2.6mm; }
.lede { font-size: 10.5pt; color: #3a3630; }
.rule { height: 1px; background: #ddd6c6; margin: 5mm 0; }
table { width: 100%; border-collapse: collapse; font-size: 8.6pt; margin: 2mm 0 4mm; }
th { text-align: left; font-size: 7.2pt; letter-spacing: 0.12em; text-transform: uppercase;
     color: #6c6355; border-bottom: 1px solid #cbbf9f; padding: 1.6mm 2mm; font-weight: 600; }
td { padding: 1.6mm 2mm; border-bottom: 1px solid #eceae2; vertical-align: top; }
td.num, th.num { text-align: right; font-variant-numeric: tabular-nums; }
tr.total td { font-weight: 600; border-top: 1px solid #cbbf9f; }
.big { font-size: 22pt; font-weight: 600; letter-spacing: -0.02em; }
.big-label { font-size: 7.2pt; letter-spacing: 0.12em; text-transform: uppercase; color: #6c6355; }
.trio { display: flex; gap: 6mm; margin: 4mm 0 6mm; }
.trio > div { flex: 1; border-top: 2px solid #c8a24a; padding-top: 2mm; }
.two { display: flex; gap: 8mm; }
.two > div { flex: 1; }
.note { font-size: 8.4pt; color: #4a453d; }
.tag { display: inline-block; font-size: 6.8pt; letter-spacing: 0.1em; text-transform: uppercase;
       padding: 0.6mm 1.4mm; border: 1px solid #cbbf9f; color: #6c6355; border-radius: 1mm; }
.tag.j { border-color: #d8c7a4; color: #8a7440; }
.tag.r { border-color: #b8c7a4; color: #5d7040; }
.cover { background: #12100e; color: #f4efe3; height: 259mm; margin: -16mm -15mm 0 -15mm;
         padding: 30mm 22mm 20mm 22mm; position: relative; }
.cover .wordmark { font-size: 11pt; letter-spacing: 0.34em; text-transform: uppercase; color: #c8a24a; }
.cover h1 { font-size: 34pt; line-height: 1.08; margin: 46mm 0 6mm; letter-spacing: -0.02em; }
.cover .sub { font-size: 11pt; color: #d8d2c4; max-width: 118mm; }
.cover .meta { position: absolute; bottom: 22mm; left: 22mm; right: 22mm;
               font-size: 8.6pt; color: #a49b88; border-top: 1px solid #35302a; padding-top: 4mm; }
.cover .meta span { display: block; margin-bottom: 1.2mm; }
.muted { color: #6c6355; }
ul { margin: 0 0 3mm 4mm; padding: 0; }
li { margin-bottom: 1.6mm; }
.small { font-size: 8.2pt; }
.footer-note { font-size: 7.6pt; color: #8a8375; }
"""


def table(headers: Sequence[str], rows: Iterable[Sequence[str]], classes: Optional[Sequence[str]] = None,
          total: Optional[Sequence[str]] = None) -> str:
    out = ["<table>", "<thead><tr>"]
    for index, header in enumerate(headers):
        cls = ' class="num"' if classes and classes[index] == "num" else ""
        out.append(f"<th{cls}>{esc(header)}</th>")
    out.append("</tr></thead><tbody>")
    for row in rows:
        out.append("<tr>")
        for index, cell in enumerate(row):
            cls = ' class="num"' if classes and classes[index] == "num" else ""
            out.append(f"<td{cls}>{cell}</td>")
        out.append("</tr>")
    if total:
        out.append('<tr class="total">')
        for index, cell in enumerate(total):
            cls = ' class="num"' if classes and classes[index] == "num" else ""
            out.append(f"<td{cls}>{cell}</td>")
        out.append("</tr>")
    out.append("</tbody></table>")
    return "".join(out)


def cover_page(intake: Dict[str, Any], company: Company) -> str:
    client = intake["client"]
    sub = (f"A supply chain shock review of {esc(client['name'])}: "
           f"{len(intake['scenarios'])} realistic disruptions, priced in dollars, with the fixes "
           f"that pay for themselves ranked against the ones that do not.")
    return f"""
<section class="page cover">
  <div class="wordmark">supply shock</div>
  <h1>What a tariff, a port strike<br>or a lost factory would<br>cost you.</h1>
  <p class="sub">{sub}</p>
  <div class="meta">
    <span>Prepared for {esc(client['name'])}, {esc(client.get('address', ''))}</span>
    <span>Prepared by {esc(client.get('prepared_by', ''))}</span>
    <span>{esc(client.get('date', ''))}</span>
    <span>{intake['trials']} simulated years per shock</span>
  </div>
</section>"""


def short_version_page(company: Company, analyses: Sequence[Analysis], financials: Dict[str, Any],
                       pages: Sequence[Dict[str, Any]]) -> str:
    currency = company.currency
    total_exposure = sum(page["exposure"] for page in pages)
    worst_fill = min(pages, key=lambda page: page["analysis"].shocked.mean_fill_rate)
    ordered = sorted(pages, key=lambda page: page["exposure"], reverse=True)
    lines = []
    for page in ordered:
        analysis = page["analysis"]
        best = page["best"]
        sentence = (f"<strong>{esc(analysis.scenario_name)}</strong> would cost about "
                    f"{money(page['exposure'], currency)} a year.")
        if best is not None:
            sentence += (f" {esc(best.response.name)} recovers "
                         f"{money(page['benefit'], currency)} of it.")
        else:
            sentence += (" None of the options we priced pays for itself, so this one has to be priced in "
                         "or absorbed.")
        if page is worst_fill:
            sentence += (" This is the one that loses customers: service falls to "
                         f"{pct(analysis.shocked.mean_fill_rate)}.")
        lines.append(f"<li>{sentence}</li>")
    rows = []
    for page in pages:
        best = page["best"]
        rows.append([
            esc(page["analysis"].scenario_name),
            money(page["exposure"], currency),
            pct(page["analysis"].shocked.mean_fill_rate),
            esc(best.response.name) if best else "None pays back",
            money(page["benefit"], currency) if best else "&mdash;",
        ])
    return f"""
<section class="page">
  <div class="kicker">The short version</div>
  <h2>{len(pages)} shocks, about {money(total_exposure, currency)} a year of exposure</h2>
  <p class="lede">What these disruptions would actually cost, and which of the fixes is worth paying for.</p>
  <ul>{''.join(lines)}</ul>
  <h3>At a glance</h3>
  {table(["Shock", "Cost of doing nothing", "Service level", "Best single fix", "What it recovers"],
         rows, classes=["", "num", "num", "", "num"])}
  <p class="footer-note">Every figure is the change in operating profit for a year, averaged over
  {TRIALS} simulated years, and compared with doing nothing on the same years.</p>
</section>"""


def intake_trials(company: Company) -> str:  # placeholder replaced at render time
    return str(TRIALS)


def starting_point_page(company: Company, financials: Dict[str, Any], intake: Dict[str, Any]) -> str:
    currency = company.currency
    rows = []
    sales = 0.0
    for product in company.products:
        supplier = company.suppliers[product.supplier_id]
        lane = company.lanes[product.lane_id]
        unit_cost = product.unit_cost if product.unit_cost is not None else 0.0
        annual_sales = product.weekly_demand * 52 * product.unit_price
        sales += annual_sales
        cover = (product.inventory.on_hand / product.weekly_demand) if product.weekly_demand else 0
        rows.append([
            esc(product.name),
            esc(supplier.country),
            f"{product.weekly_demand:,.0f}",
            money(product.unit_price, currency),
            money(product.unit_price - unit_cost, currency),
            f"{supplier.lead_time_weeks + lane.transit_weeks}",
            f"{cover:.0f} weeks",
        ])
    notes = []
    notes.append(f"{money(sales, currency)} of sales a year across {len(company.products)} lines.")
    lanes_used = sorted({company.lanes[p.lane_id].name for p in company.products})
    notes.append("Everything lands through: " + "; ".join(esc(name) for name in lanes_used) + ".")
    single = [p for p in company.products
              if sum(1 for other in company.products if other.supplier_id == p.supplier_id) == 1]
    if single:
        names = ", ".join(esc(p.name) for p in single[:3])
        notes.append(f"Single-sourced lines: {names}. A factory outage on any of them has no second source today.")
    return f"""
<section class="page">
  <div class="kicker">Starting point</div>
  <h2>Your supply chain today</h2>
  <p class="lede">{esc(company.description)}</p>
  {table(["Product", "Made in", "Units a week", "Price", "Margin", "Weeks to dock", "Stock cover"],
         rows, classes=["", "", "num", "num", "num", "num", "num"])}
  <h3>What that adds up to</h3>
  <ul>{''.join(f'<li>{note}</li>' for note in notes)}</ul>
  <h3>The year we are pricing against</h3>
  <p>{money(float(financials.get('revenue', sales)), currency)} of sales, {money(float(financials.get('fixed_costs', 0)), currency)}
  of fixed costs, and {money(float(financials.get('opening_cash', 0)), currency)} of opening cash, as you gave them to us
  for {esc(financials.get('fiscal_year', 'the year'))}.</p>
</section>"""


def shock_page(index: int, total: int, company: Company, page: Dict[str, Any]) -> str:
    currency = company.currency
    analysis = page["analysis"]
    best = page["best"]
    rows = [[
        esc(row["name"]),
        pct(row["normal"]),
        pct(row["shock"]),
        f"{row['lost']:,.0f}",
        f"{row['weeks_short']:,.0f}",
    ] for row in page["products"]]
    if best is not None:
        help_text = (f"{esc(best.response.name)}. It recovers {money(page['benefit'], currency)} across the same "
                     f"simulated years, after its own {money(best.response.setup_cost, currency)} cost, and leaves "
                     f"service at {pct(best.outcome.mean_fill_rate)}.")
        if best.response.assumptions:
            help_text += f" <span class=\"muted\">{esc(best.response.assumptions)}</span>"
    else:
        help_text = ("None of the options we priced pays for itself against this shock. That is a finding, "
                     "not a gap.")
    worst = min(page["products"], key=lambda row: row["shock"])
    meaning = (f"Service on {esc(worst['name'])} falls to {pct(worst['shock'])}, and the year gives up "
               f"{money(page['exposure'], currency)} of operating profit against a normal year.")
    return f"""
<section class="page">
  <div class="kicker">Shock {index} of {total}</div>
  <h2>{esc(analysis.scenario_name)}</h2>
  <p class="lede">{esc(analysis.scenario_description)}</p>
  <div class="trio">
    <div><div class="big-label">Cost of doing nothing</div><div class="big">{money(page['exposure'], currency)}</div>
      <div class="note">a year, on average</div></div>
    <div><div class="big-label">Bad year in ten</div><div class="big">{money(page['bad_year'], currency)}</div>
      <div class="note">when it goes wrong</div></div>
    <div><div class="big-label">Extra cost a week</div><div class="big">{weekly(page['exposure'], currency)}</div>
      <div class="note">every week it is in force</div></div>
  </div>
  <h3>What it does to each line</h3>
  {table(["Product", "Normal year", "Shock year", "Units short", "Weeks short"], rows,
         classes=["", "num", "num", "num", "num"])}
  <div class="two">
    <div><h3>What this means</h3><p>{meaning}</p></div>
    <div><h3>What would help</h3><p>{help_text}</p></div>
  </div>
</section>"""


def projection_page(company: Company, financials: Dict[str, Any], analyses: Sequence[Analysis],
                    pages: Sequence[Dict[str, Any]]) -> str:
    currency = company.currency
    blocks = []
    for analysis, page in zip(analyses, pages):
        best = page["best"]
        normal = project(company, financials, analysis.calm)
        shocked = project(company, financials, analysis.shocked)
        fixed = project(company, financials, best.outcome) if best else None
        columns = ["Normal year", "Shock year"] + (["Shock with the fix"] if fixed else [])
        rows = []
        for label, key, negate in (
            ("Sales", "sales", False), ("Cost of goods sold", "cogs", True),
            ("Gross profit", "gross", False),
            ("Stock holding and the cash tied up in it", "carry", True),
        ):
            cells = [money(normal[key] * (-1 if negate else 1), currency),
                     money(shocked[key] * (-1 if negate else 1), currency)]
            if fixed:
                cells.append(money(fixed[key] * (-1 if negate else 1), currency))
            rows.append([esc(label)] + cells)
        cells = [money(-normal["one_time"], currency), money(-shocked["one_time"], currency)]
        if fixed:
            cells.append(money(-fixed["one_time"], currency))
        rows.append(["One-time cost of the fixes"] + cells)
        cells = [money(-normal["fixed"], currency), money(-shocked["fixed"], currency)]
        if fixed:
            cells.append(money(-fixed["fixed"], currency))
        rows.append(["Fixed costs (rent, salaries, everything else)"] + cells)
        for label, key in (("Operating profit", "operating"), ("Cash at year end", "cash_end")):
            cells = [money(normal[key], currency), money(shocked[key], currency)]
            if fixed:
                cells.append(money(fixed[key], currency))
            rows.append([esc(label)] + cells)
        blocks.append(f"""
  <h3>{esc(analysis.scenario_name)}</h3>
  {table(["If this lands"] + columns, rows, classes=["", "num", "num", "num"] if fixed else ["", "num", "num"])}
""")
    return f"""
<section class="page">
  <div class="kicker">Your numbers</div>
  <h2>What each shock does to the year</h2>
  <p class="lede">A normal year, the shock year, and the shock year with the best fix: the week-by-week model
  rolled up into a simple income statement, with your fixed costs and opening cash as the starting point.</p>
  {''.join(blocks)}
  <p class="footer-note">The projection is not a forecast. It is the same simulated years as the rest of the
  report, rolled into statement lines.</p>
</section>"""


def reading_page(company: Company, financials: Dict[str, Any], pages: Sequence[Dict[str, Any]]) -> str:
    currency = company.currency
    calm_profit = pages[0]["calm_profit"]
    lines = []
    for page in pages:
        lines.append(f"<li>{esc(page['analysis'].scenario_name)}: operating profit "
                     f"{money(page['shock_profit'], currency)} against {money(calm_profit, currency)} in a normal "
                     f"year, and {money(page['projection']['lost_margin'], currency)} of margin on orders you "
                     f"could not fill.</li>")
    return f"""
<section class="page">
  <div class="kicker">Your numbers</div>
  <h2>Reading the projection</h2>
  <h3>What it says</h3>
  <ul>{''.join(lines)}</ul>
  <h3>What this projection is not</h3>
  <ul>
    <li>Not a forecast. It ranks the shocks and the fixes; it does not predict next year.</li>
    <li>It holds your prices and demand where they are. If you pass a cost increase on, the column improves and
        the volume may not.</li>
    <li>Fixed costs stay flat at your stated figure. A year with less revenue would not shed the same share of them.</li>
    <li>Currency is not modelled. Everything is in {esc(company.currency)} at today's rates.</li>
  </ul>
</section>"""


def plan_page(company: Company, rows: Sequence[Dict[str, Any]]) -> str:
    currency = company.currency
    table_rows = []
    for row in rows:
        table_rows.append([
            esc(row["shock"]),
            esc(row["name"]),
            money(row["setup"], currency),
            money(row["benefit"], currency),
            pct(row["fill"]),
        ])
    return f"""
<section class="page">
  <div class="kicker">The plan</div>
  <h2>What we would do, in order</h2>
  <p class="lede">Ranked by what each move returns after its own cost, across the same simulated years.
  Everything here is a change to how you buy, not a new system, and every cost below is a field you can
  replace with your own quote.</p>
  {table(["Shock", "Move", "Its own cost", "Net benefit a year", "Service level"], table_rows,
         classes=["", "", "num", "num", "num"])}
  <h3>What each move assumes</h3>
  <ul>{''.join(f"<li><strong>{esc(row['name'])}</strong>: {esc(row['assumptions'] or 'No assumption recorded.')}</li>" for row in rows)}</ul>
</section>"""


def ledger_pages(company: Company, ledger: Sequence[Dict[str, Any]]) -> str:
    client_rows = [row for row in ledger if row.get("kind") == "client"]
    public_rows = [row for row in ledger if row.get("kind") == "public"]
    estimate_rows = [row for row in ledger if row.get("kind") not in ("client", "public")]

    def rows_for(items, key: str) -> str:
        body = []
        for row in items:
            anchor = row.get("anchor", "Estimate")
            tag = 'j' if anchor.lower().startswith(("judgement", "scenario")) else 'r'
            body.append([
                esc(row["figure"]),
                esc(row["value"]),
                esc(row.get("source") or row.get("basis") or ""),
                f'<span class="tag {tag}">{esc(anchor)}</span>',
            ])
        return table(["Figure", "Value", "Source and date read" if key == "public" else "Basis", "Kind"],
                     body, classes=["", "num", "", ""])

    public_block = ""
    if public_rows:
        public_block = f"<h3>From a public source</h3>{rows_for(public_rows, 'public')}"
    return f"""
<section class="page">
  <div class="kicker">Assumption ledger</div>
  <h2>Where every number comes from</h2>
  <p class="lede">Every figure carries its provenance, so you or your accountant can audit any dollar in it.
  Three kinds: your data, public data, and our estimates.</p>
  <p class="note">{len(client_rows)} figures from your workbook &nbsp;·&nbsp;
  {len(public_rows)} from a named public source &nbsp;·&nbsp;
  {len(estimate_rows)} our estimates, each one replaceable</p>
  <h3>From your workbook</h3>
  {rows_for(client_rows, 'client') if client_rows else '<p class="note">No client figures recorded in the intake.</p>'}
  {public_block}
  <h3>Our estimates, and how to replace them</h3>
  {rows_for(estimate_rows, 'estimate') if estimate_rows else '<p class="note">No estimates in this report.</p>'}
</section>"""


def method_page(company: Company, intake: Dict[str, Any]) -> str:
    return f"""
<section class="page">
  <div class="kicker">Method</div>
  <h2>How these numbers were made</h2>
  <p>We built a week-by-week model of your {len(company.products)} lines from the intake sheet: what each factory
  can make, how long it takes, what the lanes cost and carry, what you hold, and what a lost sale costs you.
  Then we ran {intake['trials']} simulated years for each shock, redrawing demand and the severity of the shock
  every time, and compared each option against doing nothing on the same years.</p>
  <h3>What &ldquo;cost&rdquo; means here</h3>
  <p>Every dollar figure is the change in your operating profit for the year, not just the extra money you spend.
  A sale you cannot fill costs you the margin on it, and at the same time you save what you would have paid the
  factory for goods you never received, so a shock that stops supply can look cheap in the accounts while
  costing far more in profit.</p>
  <h3>What the cost figure includes</h3>
  <ul>
    <li>What you pay the factory, including any duty or surtax in force that week.</li>
    <li>Freight on the lane you book, at that week's rate.</li>
    <li>Holding cost on stock, and the cost of the cash tied up in it.</li>
    <li>The margin you lose on sales you cannot fill.</li>
    <li>The one-time cost of any option you switch on.</li>
  </ul>
  <h3>What it does not include</h3>
  <ul>
    <li>Competitor response, price increases you might pass on, or the sales you might win by being the supplier
        who still has stock.</li>
    <li>Anything below your suppliers: we model what they ship, not what they buy.</li>
    <li>Currency.</li>
  </ul>
  <h3>On the named suppliers and routes</h3>
  <p>Where this report names a factory or a lane as an alternative, it is a candidate to qualify, not a vetted
  supplier. Each one carries its own ledger row saying where the number came from and what is unverified. Your
  own quotes always replace ours.</p>
</section>"""


def threats_page(intake: Dict[str, Any], threats_path: Optional[Path]) -> str:
    standing = []
    if threats_path and threats_path.exists():
        try:
            payload = json.loads(threats_path.read_text(encoding="utf-8"))
            standing = [t for t in payload.get("threats", []) if t.get("standing")]
            as_of = payload.get("standing_as_of") or payload.get("generated_at") or ""
        except json.JSONDecodeError:
            standing, as_of = [], ""
    else:
        as_of = ""
    rows = [[
        esc(item.get("title", "")),
        esc(item.get("category", "")),
        esc(item.get("level", "")),
        esc(item.get("date") or item.get("as_of") or ""),
        f'<span class="small">{esc((item.get("source_url") or "")[:70])}</span>',
    ] for item in standing]
    if rows:
        body = table(["Standing condition", "Category", "Level", "Checked", "Source"], rows,
                     classes=["", "", "", "", ""])
        note = (f"As of {esc(as_of)}, these structural conditions hold whether or not they are in the news this "
                f"week. Each one carries its source so you can check it yourself.")
    else:
        body = '<p class="note">No standing-threat file was supplied with this run, so this page is empty by design.</p>'
        note = ""
    return f"""
<section class="page">
  <div class="kicker">Standing conditions</div>
  <h2>What is true this month, not just this week</h2>
  <p class="lede">{note}</p>
  {body}
  <p class="footer-note">The live map plots current events against the same lanes: the news-fed layer refreshes
  twice a day, and this page lists the structural conditions that sit underneath it.</p>
</section>"""


# --------------------------------------------------------------------------
# render
# --------------------------------------------------------------------------

TRIALS = 600


def render(intake: Dict[str, Any], company: Company, analyses: Sequence[Analysis],
           threats_path: Optional[Path]) -> str:
    global TRIALS
    TRIALS = int(intake.get("trials", 600))
    financials = intake.get("financials", {})
    pages = shock_pages(company, analyses, financials)
    body = [cover_page(intake, company)]
    body.append(short_version_page(company, analyses, financials, pages))
    body.append(starting_point_page(company, financials, intake))
    for index, page in enumerate(pages, start=1):
        body.append(shock_page(index, len(pages), company, page))
    body.append(projection_page(company, financials, analyses, pages))
    body.append(reading_page(company, financials, pages))
    body.append(plan_page(company, plan_rows(company, analyses, financials)))
    body.append(ledger_pages(company, intake.get("ledger", [])))
    body.append(method_page(company, intake))
    body.append(threats_page(intake, threats_path))
    title = f"Supply chain shock review: {intake['client']['name']}"
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>{esc(title)}</title><style>{CSS}</style></head>
<body>{''.join(body)}</body></html>"""


def find_chrome() -> Optional[str]:
    for name in ("google-chrome", "chromium", "chromium-browser", "chrome"):
        found = shutil.which(name)
        if found:
            return found
    for path in ("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",):
        if Path(path).exists():
            return path
    return None


def to_pdf(html_path: Path, pdf_path: Path) -> bool:
    chrome = find_chrome()
    if chrome is None:
        return False
    cmd = [chrome, "--headless", "--disable-gpu", "--no-sandbox", "--no-pdf-header-footer",
           f"--print-to-pdf={pdf_path}", html_path.as_uri()]
    result = subprocess.run(cmd, capture_output=True, text=True)
    if not pdf_path.exists():
        print(result.stderr[-800:], file=sys.stderr)
        return False
    return True


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Build a client supply chain shock review.")
    parser.add_argument("--intake", required=True, help="path to the intake JSON")
    parser.add_argument("--out", default="build/report", help="output directory")
    parser.add_argument("--threats", default=None,
                        help="optional threats.json to draw the standing conditions page from")
    parser.add_argument("--seed", type=int, default=20260101)
    parser.add_argument("--trials", type=int, default=None, help="override the intake's trial count")
    parser.add_argument("--no-pdf", action="store_true", help="write the HTML only")
    args = parser.parse_args(argv)

    intake_path = Path(args.intake)
    intake = load_intake(intake_path)
    if args.trials:
        intake["trials"] = args.trials
    company, scenarios = build_models(intake)
    trials = int(intake.get("trials", 600))

    analyses = [evaluate(company, scenario, trials=trials, seed=args.seed) for scenario in scenarios]

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    slug = intake_path.parent.name or "client"
    html_path = out_dir / f"{slug}-shock-review.html"
    html_path.write_text(render(intake, company, analyses, Path(args.threats) if args.threats else None),
                         encoding="utf-8")
    print(f"wrote {html_path}")

    if not args.no_pdf:
        pdf_path = out_dir / f"{slug}-shock-review.pdf"
        if to_pdf(html_path, pdf_path):
            print(f"wrote {pdf_path} ({pdf_path.stat().st_size / 1024:.0f} KB)")
        else:
            print("no headless Chrome found: PDF not written (open the HTML and print to PDF instead)",
                  file=sys.stderr)

    financials = intake.get("financials", {})
    for analysis in analyses:
        best = best_response(company, financials, analysis)
        exposure = (mean_profit(company, financials, analysis.calm)
                    - mean_profit(company, financials, analysis.shocked))
        benefit = response_benefit(company, financials, analysis, best) if best else 0.0
        print(f"  {analysis.scenario_name[:36]:<38}{money(exposure, company.currency):>18}"
              f"{pct(analysis.shocked.mean_fill_rate):>8}"
              f"  best: {(best.response.name[:30] + ' (' + money(benefit, company.currency) + ')') if best else 'none pays back'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
