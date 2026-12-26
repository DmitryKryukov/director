from __future__ import annotations

from datetime import date, timedelta

from fastapi import APIRouter, HTTPException, Query

from ..config import get_settings
from ..deps import CurrentUser, DbSession
from ..rules import get_rules_config
from ..services.analytics import daily_totals, get_account_or_none, get_accounts, load_mart_rows, scope_comparison
from ..services.comparison import is_significant
from ..services.metrics import CHART_METRICS, DASHBOARD_KPIS, METRICS, derive
from ..timeutil import now_msk
from .query_params import (
    base_dict,
    metric_meta,
    model_label,
    period_and_bases,
    period_dict,
    validate_model,
)

router = APIRouter(prefix="/api/dashboard", tags=["dashboard"])


@router.get("")
def dashboard(
    _: CurrentUser,
    db: DbSession,
    account_id: int | None = Query(default=None),
    period: str = Query(default="week"),
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
    base: str = Query(default="default"),
    base_from: date | None = Query(default=None),
    base_to: date | None = Query(default=None),
    model: str = Query(default="last"),
) -> dict:
    validate_model(model)
    account = get_account_or_none(db, account_id)
    if account is None:
        raise HTTPException(status_code=404, detail="Нет подключённых аккаунтов. Подключите аккаунт в настройках.")
    period_r, bases = period_and_bases(period, date_from, date_to, base, base_from, base_to)
    config = get_rules_config()
    kpi_keys = list(DASHBOARD_KPIS)
    all_keys = list(dict.fromkeys(kpi_keys + list(CHART_METRICS)))
    scope = scope_comparison(db, account.id, period_r, bases, model, all_keys)

    kpis = []
    for key in kpi_keys:
        metric = METRICS[key]
        current = scope["current"]["values"].get(key)
        base_items = []
        for item in scope["bases"]:
            delta = item["deltas"][key]
            base_items.append(
                {
                    "key": item["base"]["key"],
                    "label": item["base"]["label"],
                    "base_value": delta.get("base"),
                    "change_abs": delta.get("change_abs"),
                    "change_pct": delta.get("change_pct"),
                    "direction": delta.get("direction"),
                    "base_zero": delta.get("base_zero"),
                    "base_negative": delta.get("base_negative"),
                    "significant": is_significant(key, delta, item["values"], config),
                }
            )
        kpis.append(
            {
                "key": key,
                "label": metric.label,
                "unit": metric.unit,
                "precision": metric.precision,
                "higher_is_better": metric.higher_is_better,
                "description": metric.description,
                "current": current,
                "bases": base_items,
            }
        )

    # Chart series: current period daily vs first comparison base (aligned by day index).
    current_rows = load_mart_rows(db, account.id, period_r.start, period_r.end, model)
    current_daily = daily_totals(current_rows)
    base1 = bases[0]
    base1_rows = load_mart_rows(db, account.id, base1.start, base1.end, model)
    base1_daily = daily_totals(base1_rows)
    current_dates = [period_r.start + timedelta(days=i) for i in range(period_r.days)]
    base_dates = [base1.start + timedelta(days=i) for i in range(period_r.days)]
    charts = []
    for key in CHART_METRICS:
        metric = METRICS[key]

        def day_value(daily: dict, d: date, metric_key: str = key) -> float | None:
            totals = daily.get(d)
            if totals is None:
                return None
            return derive(totals).get(metric_key)

        charts.append(
            {
                "key": key,
                "label": metric.label,
                "unit": metric.unit,
                "precision": metric.precision,
                "series": [
                    {"date": d.isoformat(), "label": d.strftime("%d.%m"), "value": day_value(current_daily, d)}
                    for d in current_dates
                ],
                "base_key": base1.key,
                "base_label": base1.label,
                "base_series": [
                    {"date": d.isoformat(), "label": d.strftime("%d.%m"), "value": day_value(base1_daily, d)}
                    for d in base_dates
                ],
            }
        )

    settings = get_settings()
    accounts = get_accounts(db)
    return {
        "account": {"id": account.id, "name": account.name, "login": account.login},
        "accounts": [{"id": a.id, "name": a.name} for a in accounts],
        "period": period_dict(period_r),
        "bases": [base_dict(b) for b in bases],
        "model": model,
        "model_label": model_label(model),
        "kpis": kpis,
        "charts": charts,
        "metrics_meta": metric_meta(all_keys),
        "demo_mode": settings.demo_mode,
        "generated_at": now_msk().isoformat(),
    }
