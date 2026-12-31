"""Command line entry point.

    python -m supply_shock list
    python -m supply_shock run tariff_regime_change
    python -m supply_shock all --trials 500
    python -m supply_shock demo
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import List, Optional, Sequence

from .engine import Analysis, evaluate
from .model import Company, ConfigError, load_company
from .report import (
    LINE,
    analysis_to_dict,
    render_analysis,
    render_summary_row,
)
from .shocks import Scenario, load_scenario

PACKAGE_ROOT = Path(__file__).resolve().parent.parent
EXAMPLES = Path("examples")


def _search_roots() -> List[Path]:
    """Where to look for the bundled examples: here, then the repo checkout."""

    roots = [Path.cwd()]
    if PACKAGE_ROOT not in roots:
        roots.append(PACKAGE_ROOT)
    return roots


def default_company() -> Path:
    for root in _search_roots():
        candidate = root / EXAMPLES / "demo_company.json"
        if candidate.exists():
            return candidate
    raise ConfigError(
        "no demo company found. Run from the repository root, or pass --company"
    )


def default_scenario_dir() -> Path:
    for root in _search_roots():
        candidate = root / EXAMPLES / "scenarios"
        if candidate.is_dir():
            return candidate
    raise ConfigError(
        "no scenario directory found. Run from the repository root, or pass "
        "--scenarios-dir"
    )


def _scenario_files(directory: Path) -> List[Path]:
    return sorted(directory.glob("*.json"))


def _load_scenarios(directory: Path, company: Company) -> List[Scenario]:
    scenarios = []
    for path in _scenario_files(directory):
        scenarios.append(load_scenario(path, company))
    return scenarios


def _pick_scenarios(
    selector: str, directory: Path, company: Company
) -> List[Scenario]:
    if selector in ("all", "*"):
        return _load_scenarios(directory, company)
    candidate = Path(selector)
    if candidate.suffix == ".json" or candidate.exists():
        return [load_scenario(candidate, company)]
    for path in _scenario_files(directory):
        if path.stem == selector:
            return [load_scenario(path, company)]
    available = ", ".join(p.stem for p in _scenario_files(directory))
    raise ConfigError(f"unknown scenario '{selector}' (available: {available})")


def _resolve_company(path: Optional[str]) -> Company:
    return load_company(Path(path) if path else default_company())


def _resolve_dir(path: Optional[str]) -> Path:
    return Path(path) if path else default_scenario_dir()


def _cmd_list(args: argparse.Namespace) -> int:
    company = _resolve_company(args.company)
    directory = _resolve_dir(args.scenarios_dir)
    scenarios = _load_scenarios(directory, company)
    print(f"{company.name}: {len(company.products)} products, "
          f"{len(company.suppliers)} suppliers, {len(company.lanes)} lanes, "
          f"{company.horizon_weeks} weeks")
    print()
    for scenario in scenarios:
        print(f"  {scenario.id}")
        print(f"    {scenario.name}")
        if scenario.description:
            print(f"    {scenario.description}")
        print(f"    {len(scenario.shocks)} shock(s), {len(scenario.responses)} response(s) to test")
        print()
    return 0


def _run_one(
    company: Company, scenario: Scenario, trials: int, seed: int, as_json: bool,
    show_products: bool,
) -> Analysis:
    analysis = evaluate(company, scenario, trials=trials, seed=seed)
    if as_json:
        print(json.dumps(analysis_to_dict(analysis), indent=2))
    else:
        print(render_analysis(analysis, show_products=show_products))
    return analysis


def _cmd_run(args: argparse.Namespace) -> int:
    company = _resolve_company(args.company)
    directory = _resolve_dir(args.scenarios_dir)
    scenarios = _pick_scenarios(args.scenario, directory, company)
    for index, scenario in enumerate(scenarios):
        if index and not args.json:
            print()
        _run_one(company, scenario, args.trials, args.seed, args.json, not args.no_products)
    return 0


def _cmd_all(args: argparse.Namespace) -> int:
    company = _resolve_company(args.company)
    directory = _resolve_dir(args.scenarios_dir)
    scenarios = _load_scenarios(directory, company)
    analyses = [
        evaluate(company, scenario, trials=args.trials, seed=args.seed)
        for scenario in scenarios
    ]
    if args.json:
        print(json.dumps([analysis_to_dict(a) for a in analyses], indent=2))
        return 0
    currency = company.currency
    print(LINE)
    print(f" EVERY SCENARIO AT ONCE  |  {company.name}")
    print(f" {args.trials} simulated years per scenario, {company.horizon_weeks} weeks each")
    print(LINE)
    print(f"{'scenario':<36}{'extra cost':>14}{'service':>9}{'change':>9}{'best plan':>14}")
    print("-" * 82)
    for analysis in analyses:
        print(render_summary_row(analysis))
    print()
    for analysis in analyses:
        print(render_analysis(analysis, show_products=False))
    return 0


def _cmd_demo(args: argparse.Namespace) -> int:
    return _cmd_all(argparse.Namespace(
        company=args.company, scenarios_dir=args.scenarios_dir,
        trials=args.trials, seed=args.seed, json=args.json,
    ))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="supply_shock",
        description="Simulate supply chain shocks and price out the cheapest response.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    def add_common(target: argparse.ArgumentParser) -> None:
        target.add_argument("--company", help="path to the company JSON file")
        target.add_argument("--scenarios-dir", help="directory of scenario JSON files")
        target.add_argument("--trials", type=int, default=300,
                            help="simulated years per scenario (default 300)")
        target.add_argument("--seed", type=int, default=7, help="random seed (default 7)")
        target.add_argument("--json", action="store_true", help="print JSON instead of a report")

    list_cmd = sub.add_parser("list", help="list the example scenarios")
    list_cmd.add_argument("--company", help="path to the company JSON file")
    list_cmd.add_argument("--scenarios-dir", help="directory of scenario JSON files")
    list_cmd.set_defaults(func=_cmd_list)

    run_cmd = sub.add_parser("run", help="run one scenario (or 'all')")
    run_cmd.add_argument("scenario", help="scenario id, path, or 'all'")
    run_cmd.add_argument("--no-products", action="store_true",
                         help="leave the per-product table out of the report")
    add_common(run_cmd)
    run_cmd.set_defaults(func=_cmd_run)

    all_cmd = sub.add_parser("all", help="run every scenario and compare them")
    add_common(all_cmd)
    all_cmd.set_defaults(func=_cmd_all)

    demo_cmd = sub.add_parser("demo", help="alias for 'all'")
    add_common(demo_cmd)
    demo_cmd.set_defaults(func=_cmd_demo)
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except ConfigError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
