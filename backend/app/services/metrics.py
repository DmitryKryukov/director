"""Metric catalog, aggregation and derived metric formulas.

Definitions (fixed for the whole product):
- CTR = clicks / impressions * 100
- CPC = cost / clicks
- Отказы (bounce_rate) = weighted share of visits with bounce, in percent
- Глубина просмотра (depth) = pageviews / visits
- Время на сайте (avg_visit_duration) = weighted average visit duration, seconds
- CR = goal_visits / visits * 100 (доля визитов с достижением цели)
- CPA = cost / goal_visits (стоимость достижения цели)
- CPO = cost / goal_visitors (стоимость целевого посетителя)
- ROAS = revenue / cost * 100
- ROMI = (revenue - cost) / cost * 100
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class MetricDef:
    key: str
    label: str
    unit: str  # money | count | percent | seconds | ratio
    kind: str  # summable | relative
    precision: int = 0
    higher_is_better: bool | None = None
    description: str = ""
    short_label: str = ""


METRICS: dict[str, MetricDef] = {
    "cost": MetricDef("cost", "Расход", "money", "summable", 0, None, "Расходы на рекламу, ₽"),
    "impressions": MetricDef("impressions", "Показы", "count", "summable", 0, None, "Количество показов"),
    "clicks": MetricDef("clicks", "Клики", "count", "summable", 0, True, "Количество кликов"),
    "ctr": MetricDef("ctr", "CTR", "percent", "relative", 2, True, "clicks / impressions × 100"),
    "cpc": MetricDef("cpc", "CPC", "money", "relative", 0, False, "cost / clicks"),
    "visits": MetricDef("visits", "Визиты", "count", "summable", 0, True, "Визиты на сайт по данным Метрики"),
    "visitors": MetricDef("visitors", "Посетители", "count", "summable", 0, None, "Уникальные посетители"),
    "pageviews": MetricDef("pageviews", "Просмотры", "count", "summable", 0, None, "Просмотры страниц"),
    "bounce_rate": MetricDef("bounce_rate", "Отказы", "percent", "relative", 1, False, "Доля визитов с отказом, %"),
    "depth": MetricDef("depth", "Глубина", "ratio", "relative", 2, True, "pageviews / visits"),
    "avg_visit_duration": MetricDef("avg_visit_duration", "Время на сайте", "seconds", "relative", 0, True, "Среднее время визита, сек"),
    "goal_visits": MetricDef("goal_visits", "Достижения целей", "count", "summable", 0, True, "Количество достижений целей"),
    "goal_visitors": MetricDef("goal_visitors", "Целевые посетители", "count", "summable", 0, True, "Уникальные посетители, достигшие цели"),
    "cr": MetricDef("cr", "CR", "percent", "relative", 2, True, "goal_visits / visits × 100"),
    "cpa": MetricDef("cpa", "CPA", "money", "relative", 0, False, "cost / goal_visits"),
    "cpo": MetricDef("cpo", "CPO", "money", "relative", 0, False, "cost / goal_visitors"),
    "revenue": MetricDef("revenue", "Выручка", "money", "summable", 0, True, "Ценность достигнутых целей, ₽"),
    "roas": MetricDef("roas", "ROAS", "percent", "relative", 0, True, "revenue / cost × 100"),
    "romi": MetricDef("romi", "ROMI", "percent", "relative", 0, True, "(revenue − cost) / cost × 100"),
}

# Metrics shown on dashboard KPI cards by default.
DASHBOARD_KPIS: tuple[str, ...] = (
    "cost",
    "clicks",
    "ctr",
    "cpc",
    "visits",
    "goal_visitors",
    "cpa",
    "roas",
)

# Full ordered list for reports.
REPORT_METRICS: tuple[str, ...] = (
    "impressions",
    "clicks",
    "ctr",
    "cpc",
    "cost",
    "visits",
    "bounce_rate",
    "depth",
    "avg_visit_duration",
    "goal_visitors",
    "goal_visits",
    "cr",
    "cpa",
    "revenue",
    "roas",
)

# Metrics compared in weekly dynamics summary (T-019).
WEEKLY_METRICS: tuple[str, ...] = (
    "cost",
    "impressions",
    "clicks",
    "ctr",
    "cpc",
    "visits",
    "bounce_rate",
    "depth",
    "avg_visit_duration",
    "goal_visitors",
    "goal_visits",
    "cr",
    "cpa",
    "revenue",
    "roas",
)

CHART_METRICS: tuple[str, ...] = ("cost", "clicks", "visits", "goal_visitors", "cpa", "ctr")

SUMMABLE_FIELDS: tuple[str, ...] = (
    "impressions",
    "clicks",
    "cost",
    "visits",
    "visitors",
    "pageviews",
    "goal_visits",
    "goal_visitors",
    "revenue",
)


def empty_totals() -> dict[str, float]:
    data = {field: 0.0 for field in SUMMABLE_FIELDS}
    # Weighted accumulators for relative metrics.
    data["bounce_weighted"] = 0.0
    data["bounce_weight"] = 0.0
    data["duration_weighted"] = 0.0
    data["duration_weight"] = 0.0
    return data


def add_raw(totals: dict[str, float], raw: dict[str, Any]) -> None:
    """Accumulate one aggregate row (raw metric fields + weighted behavior)."""
    for field in SUMMABLE_FIELDS:
        if field in raw:
            totals[field] += float(raw.get(field) or 0.0)
    visits = float(raw.get("visits") or 0.0)
    if visits:
        totals["bounce_weighted"] += float(raw.get("bounce_rate") or 0.0) * visits
        totals["bounce_weight"] += visits
        totals["duration_weighted"] += float(raw.get("avg_visit_duration") or 0.0) * visits
        totals["duration_weight"] += visits


def add_totals(target: dict[str, float], source: dict[str, float]) -> None:
    for key in target:
        target[key] += float(source.get(key) or 0.0)


def scale_totals(totals: dict[str, float], factor: float) -> dict[str, float]:
    return {k: v * factor for k, v in totals.items()}


def averages(totals: dict[str, float]) -> dict[str, float]:
    out = dict(totals)
    out["bounce_rate"] = totals["bounce_weighted"] / totals["bounce_weight"] if totals["bounce_weight"] else 0.0
    out["avg_visit_duration"] = (
        totals["duration_weighted"] / totals["duration_weight"] if totals["duration_weight"] else 0.0
    )
    return out


def _safe_div(num: float, den: float) -> float | None:
    if not den:
        return None
    return num / den


def derive(totals: dict[str, float], *, has_revenue: bool | None = None) -> dict[str, float | None]:
    """Compute all metrics from aggregated raw totals."""
    avg = averages(totals)
    clicks = avg["clicks"]
    impressions = avg["impressions"]
    cost = avg["cost"]
    visits = avg["visits"]
    goal_visits = avg["goal_visits"]
    goal_visitors = avg["goal_visitors"]
    revenue = avg["revenue"]
    result: dict[str, float | None] = {key: avg.get(key) for key in SUMMABLE_FIELDS}
    result["bounce_rate"] = avg["bounce_rate"] * 100.0
    result["avg_visit_duration"] = avg["avg_visit_duration"]

    ctr = _safe_div(clicks, impressions)
    result["ctr"] = ctr * 100.0 if ctr is not None else None
    result["cpc"] = _safe_div(cost, clicks)
    result["depth"] = _safe_div(avg["pageviews"], visits)
    cr = _safe_div(goal_visits, visits)
    result["cr"] = cr * 100.0 if cr is not None else None
    result["cpa"] = _safe_div(cost, goal_visits)
    result["cpo"] = _safe_div(cost, goal_visitors)
    show_revenue = (revenue > 0) if has_revenue is None else has_revenue
    if show_revenue:
        roas = _safe_div(revenue, cost)
        result["roas"] = roas * 100.0 if roas is not None else None
        romi = _safe_div(revenue - cost, cost)
        result["romi"] = romi * 100.0 if romi is not None else None
    else:
        result["roas"] = None
        result["romi"] = None
    return result


def value_or_none(metrics: dict[str, float | None], key: str) -> float | None:
    value = metrics.get(key)
    if value is None:
        return None
    return float(value)


def totals_from_rows(rows: Iterable[dict[str, Any]]) -> dict[str, float]:
    totals = empty_totals()
    for row in rows:
        add_raw(totals, row)
    return totals
