from __future__ import annotations

from datetime import date

from fastapi import HTTPException

from ..models import ATTRIBUTION_MODEL_LABELS, ATTRIBUTION_MODELS
from ..services.comparison import (
    ComparisonError,
    ResolvedBase,
    ResolvedPeriod,
    resolve_bases,
    resolve_period,
)
from ..services.metrics import METRICS
from ..timeutil import today_msk


def period_and_bases(
    period: str = "week",
    date_from: date | None = None,
    date_to: date | None = None,
    base: str = "default",
    base_from: date | None = None,
    base_to: date | None = None,
    today: date | None = None,
) -> tuple[ResolvedPeriod, list[ResolvedBase]]:
    today = today or today_msk()
    try:
        resolved_period = resolve_period(today, period, date_from, date_to)
        bases = resolve_bases(today, resolved_period, base, base_from, base_to)
    except ComparisonError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return resolved_period, bases


def validate_model(model: str) -> str:
    if model not in ATTRIBUTION_MODELS:
        raise HTTPException(status_code=422, detail=f"Неизвестная модель атрибуции: {model}.")
    return model


def period_dict(period: ResolvedPeriod) -> dict:
    return {
        "preset": period.preset,
        "start": period.start.isoformat(),
        "end": period.end.isoformat(),
        "label": period.label,
        "days": period.days,
        "is_last_completed_week": period.is_last_completed_week,
    }


def base_dict(base: ResolvedBase) -> dict:
    data = base.to_dict()
    data["start"] = base.start.isoformat()
    data["end"] = base.end.isoformat()
    return data


def model_label(model: str) -> str:
    return ATTRIBUTION_MODEL_LABELS.get(model, model)


def metric_meta(keys: list[str] | tuple[str, ...]) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for key in keys:
        m = METRICS[key]
        out[key] = {
            "key": m.key,
            "label": m.label,
            "unit": m.unit,
            "kind": m.kind,
            "precision": m.precision,
            "higher_is_better": m.higher_is_better,
        }
    return out
