"""Slice reports (T-014).

Slices: social (gender, age), device (type, OS, browser), income (Direct-only),
geo (country → region → city). Up to 3 slice groups at once.

Income grade exists only in Direct reports, so when it is selected the report
switches to Direct-only metrics (impressions, clicks, CTR, CPC, cost,
Direct conversions and Direct CPA) and Metrica metrics are marked unavailable.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import DIM_COLUMNS, MartSliceDaily
from .comparison import (
    ResolvedBase,
    ResolvedPeriod,
    build_deltas,
    month_average_values,
    values_from_totals,
)
from .metrics import METRICS, derive, empty_totals

MAX_SLICES = 3
WARN_ROWS = 60
MAX_ROWS = 400
UNDEFINED = "Не определено"

SLICE_GROUPS: dict[str, dict[str, Any]] = {
    "social": {
        "label": "Соцдем",
        "description": "Пол и возраст аудитории",
        "dimensions": ["gender", "age"],
        "availability": "both",
    },
    "device": {
        "label": "Устройства",
        "description": "Тип устройства, ОС и браузер",
        "dimensions": ["device_type", "os", "browser"],
        "availability": "both",
    },
    "income": {
        "label": "Платёжеспособность",
        "description": "Топ 1%, 2–5%, 6–10%, остальные — только данные Директа",
        "dimensions": ["income_grade"],
        "availability": "direct",
    },
    "geo": {
        "label": "Гео",
        "description": "Страна → регион → город",
        "dimensions": ["geo_country", "geo_region", "geo_city"],
        "availability": "both",
    },
}

DIMENSION_LABELS: dict[str, str] = {
    "gender": "Пол",
    "age": "Возраст",
    "device_type": "Тип устройства",
    "os": "ОС",
    "browser": "Браузер",
    "income_grade": "Платёжеспособность",
    "geo_country": "Страна",
    "geo_region": "Регион",
    "geo_city": "Город",
}

FULL_METRIC_KEYS: tuple[str, ...] = (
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

DIRECT_METRIC_KEYS: tuple[str, ...] = (
    "impressions",
    "clicks",
    "ctr",
    "cpc",
    "cost",
    "goal_visits",
    "cpa",
)

DIRECT_LABEL_OVERRIDES = {
    "goal_visits": "Конверсии по Директу",
    "cpa": "CPA по Директу",
}

SLICE_ERRORS: dict[str, str] = {}


class SliceError(ValueError):
    pass


def parse_slices(raw: str | list[str] | None) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, str):
        items = [s.strip() for s in raw.split(",") if s.strip()]
    else:
        items = [str(s).strip() for s in raw if str(s).strip()]
    seen: list[str] = []
    for item in items:
        if item not in SLICE_GROUPS:
            raise SliceError(f"Неизвестный срез: {item}. Доступны: соцдем, устройства, платёжеспособность, гео.")
        if item not in seen:
            seen.append(item)
    if len(seen) > MAX_SLICES:
        raise SliceError("Можно выбрать не более 3 срезов одновременно.")
    if not seen:
        raise SliceError("Выберите хотя бы один срез.")
    return seen


def _selected_dimensions(slices: list[str]) -> list[str]:
    wanted: set[str] = set()
    for group in slices:
        wanted.update(SLICE_GROUPS[group]["dimensions"])
    return [d for d in DIM_COLUMNS if d in wanted]


def _metrics_meta(income_mode: bool) -> tuple[list[str], dict[str, dict[str, str]]]:
    keys = list(DIRECT_METRIC_KEYS) if income_mode else list(FULL_METRIC_KEYS)
    meta: dict[str, dict[str, str]] = {}
    for key in keys:
        metric = METRICS[key]
        meta[key] = {
            "key": key,
            "label": DIRECT_LABEL_OVERRIDES.get(key, metric.label) if income_mode else metric.label,
            "unit": metric.unit,
            "precision": metric.precision,
        }
    return keys, meta


def _accumulate_full(row: MartSliceDaily) -> dict[str, float]:
    return {
        "impressions": float(row.direct_impressions or 0.0),
        "clicks": float(row.direct_clicks or 0.0),
        "cost": float(row.direct_cost or 0.0),
        "visits": float(row.visits or 0.0),
        "visitors": float(row.visitors or 0.0),
        "pageviews": float(row.pageviews or 0.0),
        "bounce_weighted": float(row.bounce_rate or 0.0) * float(row.visits or 0.0),
        "duration_weighted": float(row.avg_visit_duration or 0.0) * float(row.visits or 0.0),
        "weight": float(row.visits or 0.0),
        "goal_visits": float(row.goal_visits or 0.0),
        "goal_visitors": float(row.goal_visitors or 0.0),
        "revenue": float(row.revenue or 0.0),
    }


def _accumulate_direct(row: MartSliceDaily) -> dict[str, float]:
    return {
        "impressions": float(row.direct_impressions or 0.0),
        "clicks": float(row.direct_clicks or 0.0),
        "cost": float(row.direct_cost or 0.0),
        "goal_visits": float(row.direct_conversions or 0.0),
    }


def _add_into(target: dict[str, float], source: dict[str, float]) -> None:
    for key, value in source.items():
        target[key] = target.get(key, 0.0) + value


def _totals_from_acc(acc: dict[str, float], income_mode: bool) -> dict[str, float]:
    totals = empty_totals()
    if income_mode:
        totals["impressions"] = acc.get("impressions", 0.0)
        totals["clicks"] = acc.get("clicks", 0.0)
        totals["cost"] = acc.get("cost", 0.0)
        totals["goal_visits"] = acc.get("goal_visits", 0.0)
        return totals
    for field in ("impressions", "clicks", "cost", "visits", "visitors", "pageviews", "goal_visits", "goal_visitors", "revenue"):
        totals[field] = acc.get(field, 0.0)
    weight = acc.get("weight", 0.0)
    if weight:
        totals["bounce_weighted"] = acc.get("bounce_weighted", 0.0)
        totals["bounce_weight"] = weight
        totals["duration_weighted"] = acc.get("duration_weighted", 0.0)
        totals["duration_weight"] = weight
    return totals


def _values_from_accumulator(acc: dict[str, float], income_mode: bool) -> dict[str, float | None]:
    derived = derive(_totals_from_acc(acc, income_mode))
    keys = DIRECT_METRIC_KEYS if income_mode else FULL_METRIC_KEYS
    return {key: derived.get(key) for key in keys}


def _group_key(row: MartSliceDaily, dims: list[str]) -> tuple[str, ...]:
    return tuple(getattr(row, d) or UNDEFINED for d in dims)


def slice_report(
    session: Session,
    account_id: int,
    period: ResolvedPeriod,
    bases: list[ResolvedBase],
    model: str,
    slices: list[str],
    campaign_ext: str | None = None,
) -> dict[str, Any]:
    dims = _selected_dimensions(slices)
    income_mode = "income" in slices
    metric_keys, metrics_meta = _metrics_meta(income_mode)
    warnings: list[str] = []
    if len(slices) >= MAX_SLICES:
        warnings.append(
            "Выбрано 3 среза одновременно — детализация может оказаться избыточной. Проверьте число строк и при необходимости уберите срез или задайте фильтр кампании."
        )

    def query_rows(start: date, end: date) -> list[MartSliceDaily]:
        stmt = select(MartSliceDaily).where(
            MartSliceDaily.account_id == account_id,
            MartSliceDaily.stat_date >= start,
            MartSliceDaily.stat_date <= end,
            MartSliceDaily.attribution_model == model,
        )
        if campaign_ext:
            stmt = stmt.where(MartSliceDaily.campaign_ext == campaign_ext)
        return list(session.scalars(stmt))

    def aggregate(rows: list[MartSliceDaily]) -> dict[tuple[str, ...], dict[str, float]]:
        out: dict[tuple[str, ...], dict[str, float]] = defaultdict(dict)
        for row in rows:
            key = _group_key(row, dims)
            bucket = out[key]
            acc = _accumulate_direct(row) if income_mode else _accumulate_full(row)
            _add_into(bucket, acc)
        return out

    current_rows = query_rows(period.start, period.end)
    current_agg = aggregate(current_rows)
    if not current_agg:
        return {
            "period": {"start": period.start.isoformat(), "end": period.end.isoformat(), "label": period.label},
            "slices": slices,
            "dimensions": [{"key": d, "label": DIMENSION_LABELS[d]} for d in dims],
            "model": model,
            "metric_scope": "direct" if income_mode else "full",
            "metric_keys": metric_keys,
            "metrics_meta": metrics_meta,
            "bases": [b.to_dict() for b in bases],
            "rows": [],
            "warnings": warnings,
            "note": (
                "Платёжеспособность есть только в данных Директа, поэтому метрики Метрики для этого среза недоступны."
                if income_mode
                else None
            ),
            "slice_groups": [
                {"key": k, **v} for k, v in SLICE_GROUPS.items()
            ],
        }

    # Prepare base aggregations.
    base_data: list[dict[str, Any]] = []
    for base in bases:
        base_rows = query_rows(base.start, base.end)
        if base.kind == "month_avg":
            by_day_group: dict[tuple[str, ...], dict[date, dict[str, float]]] = defaultdict(dict)
            per_day: dict[tuple[date, tuple[str, ...]], dict[str, float]] = defaultdict(dict)
            for row in base_rows:
                key = _group_key(row, dims)
                acc = _accumulate_direct(row) if income_mode else _accumulate_full(row)
                _add_into(per_day[(row.stat_date, key)], acc)
            for (stat_date, key), acc in per_day.items():
                # Convert accumulator into totals-compatible dict per day.
                if income_mode:
                    by_day_group[key][stat_date] = _day_totals_from_acc(acc, income_mode)
                else:
                    by_day_group[key][stat_date] = _day_totals_from_acc(acc, income_mode)
            values_by_group: dict[tuple[str, ...], dict[str, float | None]] = {}
            for key, daily in by_day_group.items():
                values_by_group[key] = month_average_values(daily, base.start, base.end, base.days, metric_keys)
            base_data.append({"base": base, "month_avg": values_by_group, "kind": "month_avg"})
        else:
            agg = aggregate(base_rows)
            values_by_group = {key: _values_from_accumulator(acc, income_mode) for key, acc in agg.items()}
            base_data.append({"base": base, "values": values_by_group, "kind": "range"})

    rows_payload: list[dict[str, Any]] = []
    for key, acc in current_agg.items():
        values = _values_from_accumulator(acc, income_mode)
        dims_dict = {dim: val for dim, val in zip(dims, key, strict=False)}
        base_items = []
        for entry in base_data:
            base: ResolvedBase = entry["base"]
            if entry["kind"] == "month_avg":
                base_values = entry["month_avg"].get(key)
            else:
                base_values = entry["values"].get(key)
            if base_values is None:
                deltas = build_deltas(values, {}, metric_keys)
                base_items.append(
                    {
                        "key": base.key,
                        "label": base.label,
                        "values": None,
                        "deltas": deltas,
                    }
                )
            else:
                base_items.append(
                    {
                        "key": base.key,
                        "label": base.label,
                        "values": base_values,
                        "deltas": build_deltas(values, base_values, metric_keys),
                    }
                )
        rows_payload.append(
            {
                "key": " · ".join(key),
                "dimensions": dims_dict,
                "values": values,
                "bases": base_items,
                "_sort": float(values.get("cost") or 0.0),
            }
        )
    rows_payload.sort(key=lambda r: (-r["_sort"], r["key"]))
    for row in rows_payload:
        row.pop("_sort", None)

    if len(rows_payload) > WARN_ROWS:
        warnings.append(
            f"Получилось {len(rows_payload)} строк — детализация слишком большая. Сузьте период, выберите кампанию или уберите часть срезов."
        )
    truncated = False
    if len(rows_payload) > MAX_ROWS:
        rows_payload = rows_payload[:MAX_ROWS]
        truncated = True
        warnings.append(f"Показаны первые {MAX_ROWS} строк. Уточните фильтры, чтобы увидеть остальные.")

    return {
        "period": {"start": period.start.isoformat(), "end": period.end.isoformat(), "label": period.label},
        "slices": slices,
        "dimensions": [{"key": d, "label": DIMENSION_LABELS[d]} for d in dims],
        "model": model,
        "metric_scope": "direct" if income_mode else "full",
        "metric_keys": metric_keys,
        "metrics_meta": metrics_meta,
        "bases": [b.to_dict() for b in bases],
        "rows": rows_payload,
        "warnings": warnings,
        "truncated": truncated,
        "note": (
            "Платёжеспособность есть только в данных Директа, поэтому для этого среза доступны только директовские метрики: показы, клики, CTR, CPC, расход и конверсии по данным Директа. Метрики Метрики (визиты, поведение, целевые посетители, выручка) недоступны."
            if income_mode
            else None
        ),
        "slice_groups": [{"key": k, **v} for k, v in SLICE_GROUPS.items()],
    }


def _day_totals_from_acc(acc: dict[str, float], income_mode: bool) -> dict[str, float]:
    return _totals_from_acc(acc, income_mode)


# Re-export helper for values_from_totals-based direct metric derivations in tests.
__all__ = ["SLICE_GROUPS", "DIRECT_METRIC_KEYS", "FULL_METRIC_KEYS", "SliceError", "parse_slices", "slice_report", "values_from_totals"]
