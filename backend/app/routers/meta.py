from __future__ import annotations

from datetime import timedelta

from fastapi import APIRouter, Query
from sqlalchemy import select

from ..config import get_settings
from ..deps import CurrentUser, DbSession
from ..models import ATTRIBUTION_MODEL_LABELS, ATTRIBUTION_MODELS, AdAccount, Campaign
from ..services.comparison import BASE_PRESET_LABELS, MAX_PERIOD_DAYS
from ..services.grouped_report import MAX_GROUPINGS, REPORT_GROUPINGS
from ..services.metrics import CHART_METRICS, DASHBOARD_KPIS, METRICS, REPORT_METRICS, WEEKLY_METRICS
from ..services.slices import SLICE_GROUPS
from ..timeutil import today_msk

router = APIRouter(prefix="/api/meta", tags=["meta"])


def accounts_simple(db: DbSession) -> list[dict]:
    accounts = list(db.scalars(select(AdAccount).order_by(AdAccount.id)))
    return [
        {
            "id": a.id,
            "name": a.name,
            "login": a.login,
            "external_id": a.external_id,
            "status": a.status,
            "last_synced_at": a.last_synced_at.isoformat() if a.last_synced_at else None,
        }
        for a in accounts
    ]


@router.get("")
def get_meta(_: CurrentUser, db: DbSession) -> dict:
    settings = get_settings()
    today = today_msk()
    yesterday = today - timedelta(days=1)
    return {
        "accounts": accounts_simple(db),
        "attribution_models": [{"key": m, "label": ATTRIBUTION_MODEL_LABELS[m]} for m in ATTRIBUTION_MODELS],
        "slice_groups": [{"key": k, **v} for k, v in SLICE_GROUPS.items()],
        "report_groupings": [{"key": k, **v} for k, v in REPORT_GROUPINGS.items()],
        "max_groupings": MAX_GROUPINGS,
        "metrics": {
            key: {
                "key": m.key,
                "label": m.label,
                "unit": m.unit,
                "kind": m.kind,
                "precision": m.precision,
                "higher_is_better": m.higher_is_better,
                "description": m.description,
            }
            for key, m in METRICS.items()
        },
        "dashboard_kpis": list(DASHBOARD_KPIS),
        "report_metrics": list(REPORT_METRICS),
        "weekly_metrics": list(WEEKLY_METRICS),
        "chart_metrics": list(CHART_METRICS),
        "base_presets": [{"key": k, "label": v} for k, v in BASE_PRESET_LABELS.items()],
        "limits": {"max_period_days": MAX_PERIOD_DAYS},
        "today": today.isoformat(),
        "yesterday": yesterday.isoformat(),
        "min_date": (today - timedelta(days=MAX_PERIOD_DAYS)).isoformat(),
        "max_date": yesterday.isoformat(),
        "demo_mode": settings.demo_mode,
        "oauth_configured": bool(settings.yandex_client_id and settings.yandex_client_secret),
    }


@router.get("/campaigns")
def get_campaigns(_: CurrentUser, db: DbSession, account_id: int | None = Query(default=None)) -> dict:
    stmt = select(Campaign).order_by(Campaign.name)
    if account_id is not None:
        stmt = stmt.where(Campaign.account_id == account_id)
    campaigns = list(db.scalars(stmt))
    return {
        "campaigns": [
            {
                "external_id": c.external_id,
                "name": c.name,
                "account_id": c.account_id,
                "type": c.campaign_type,
                "state": c.state,
            }
            for c in campaigns
        ]
    }
