from __future__ import annotations

import json
from copy import deepcopy
from functools import lru_cache
from pathlib import Path
from typing import Any

from .config import get_settings


def load_rules_config(path: str | None = None) -> dict[str, Any]:
    cfg_path = Path(path or get_settings().rules_config_path)
    with cfg_path.open("r", encoding="utf-8") as fh:
        return json.load(fh)


@lru_cache
def get_rules_config() -> dict[str, Any]:
    return load_rules_config()


def reset_rules_cache() -> None:
    get_rules_config.cache_clear()


def with_threshold_override(
    config: dict[str, Any],
    metric: str,
    threshold_pct: float | None = None,
    min_base: dict[str, float] | None = None,
) -> dict[str, Any]:
    """Return a copy of the config with changed thresholds (used by config-driven tests)."""
    clone = deepcopy(config)
    entry = clone.setdefault("significance", {}).setdefault("metrics", {}).setdefault(metric, {})
    if threshold_pct is not None:
        entry["threshold_pct"] = threshold_pct
    if min_base is not None:
        entry["min_base"] = min_base
    return clone


def metric_significance_settings(config: dict[str, Any], metric: str) -> tuple[float, dict[str, float]]:
    sig = config.get("significance", {})
    default_threshold = float(sig.get("default_threshold_pct", 20))
    default_min = dict(sig.get("default_min_base", {}))
    entry = sig.get("metrics", {}).get(metric, {})
    threshold = float(entry.get("threshold_pct", default_threshold))
    if "min_base" in entry and entry["min_base"] is not None:
        min_base = dict(entry["min_base"])
    else:
        min_base = dict(default_min)
    return threshold, min_base
