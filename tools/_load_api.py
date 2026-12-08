"""Load HA-free modules without importing the Home Assistant package around them.

``custom_components/northumbrian_water/__init__.py`` imports Home Assistant, so
a plain ``import northumbrian_water.api`` would need HA installed. The API client
and the statistics planner have no such dependency, so load them straight from
their files instead.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

PACKAGE_DIR = (
    Path(__file__).resolve().parents[1] / "custom_components" / "northumbrian_water"
)
API_PATH = PACKAGE_DIR / "api.py"


def _load(name: str, path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Could not load {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def load_api() -> ModuleType:
    """Import and return the api module."""
    return _load("nwl_api", API_PATH)


def load_statistics_plan() -> ModuleType:
    """Import and return the statistics_plan module."""
    return _load("nwl_statistics_plan", PACKAGE_DIR / "statistics_plan.py")
