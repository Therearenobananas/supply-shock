"""supply_shock: a Monte Carlo supply chain shock simulator.

Describe your suppliers, lanes, inventory and demand in a JSON file, describe
the bad thing that happens in another, and get back what breaks, what it
costs, and which response is worth paying for.
"""

from .engine import (
    Analysis,
    ResponseResult,
    Result,
    ScenarioOutcome,
    Trial,
    draw_trial,
    draw_trials,
    evaluate,
    run_trials,
    simulate,
)
from .model import Company, ConfigError, Lane, Product, Supplier, load_company
from .report import analysis_to_dict, render_analysis
from .responses import Response, load_response
from .shocks import Scenario, Shock, load_scenario, load_shock

__version__ = "0.1.0"

__all__ = [
    "Analysis",
    "Company",
    "ConfigError",
    "Lane",
    "Product",
    "Response",
    "ResponseResult",
    "Result",
    "Scenario",
    "ScenarioOutcome",
    "Shock",
    "Supplier",
    "Trial",
    "analysis_to_dict",
    "draw_trial",
    "draw_trials",
    "evaluate",
    "load_company",
    "load_response",
    "load_scenario",
    "load_shock",
    "render_analysis",
    "run_trials",
    "simulate",
]
