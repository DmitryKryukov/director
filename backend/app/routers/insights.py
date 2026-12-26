from __future__ import annotations

from datetime import date

from fastapi import APIRouter, HTTPException, Query
from sqlalchemy import select

from ..deps import AdminUser, CurrentUser, DbSession
from ..models import Insight
from ..services.analytics import get_account_or_none
from ..services.insights_engine import SEVERITY_ORDER
from ..timeutil import today_msk

router = APIRouter(prefix="/api/insights", tags=["insights"])


def serialize_insight(item: Insight) -> dict:
    return {
        "id": item.id,
        "account_id": item.account_id,
        "rule_code": item.rule_code,
        "severity": item.severity,
        "entity_type": item.entity_type,
        "entity_name": item.entity_name,
        "entity_ref": item.entity_ref,
        "period_start": item.period_start.isoformat(),
        "period_end": item.period_end.isoformat(),
        "base_key": item.base_key,
        "base_start": item.base_start.isoformat() if item.base_start else None,
        "base_end": item.base_end.isoformat() if item.base_end else None,
        "title": item.title,
        "explanation": item.explanation,
        "metrics": item.metrics or [],
        "recommendation": item.recommendation,
        "times_seen": item.times_seen,
        "first_detected_at": item.first_detected_at.isoformat() if item.first_detected_at else None,
        "last_detected_at": item.last_detected_at.isoformat() if item.last_detected_at else None,
        "is_active": item.is_active,
    }


def query_insights(
    db: DbSession,
    *,
    account_id: int | None = None,
    severity: str | None = None,
    entity_type: str | None = None,
    campaign_ext: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    sort: str = "severity",
) -> dict:
    account = get_account_or_none(db, account_id)
    if account is None:
        raise HTTPException(status_code=404, detail="Нет подключённых аккаунтов.")
    stmt = select(Insight).where(Insight.account_id == account.id, Insight.is_active.is_(True))
    if severity:
        severities = [s.strip() for s in severity.split(",") if s.strip()]
        if any(s not in SEVERITY_ORDER for s in severities):
            raise HTTPException(status_code=422, detail="Неизвестный уровень важности.")
        stmt = stmt.where(Insight.severity.in_(severities))
    if entity_type:
        if entity_type not in ("account", "campaign"):
            raise HTTPException(status_code=422, detail="Сущность должна быть «account» или «campaign».")
        stmt = stmt.where(Insight.entity_type == entity_type)
    if campaign_ext:
        stmt = stmt.where(Insight.entity_type == "campaign", Insight.entity_ref == campaign_ext)
    if date_from:
        stmt = stmt.where(Insight.period_end >= date_from)
    if date_to:
        stmt = stmt.where(Insight.period_start <= date_to)
    items = list(db.scalars(stmt))
    if sort == "fresh":
        items.sort(key=lambda i: (i.last_detected_at or i.created_at, -SEVERITY_ORDER.get(i.severity, 9)), reverse=True)
    else:
        items.sort(
            key=lambda i: (
                SEVERITY_ORDER.get(i.severity, 9),
                0 if i.entity_type == "account" else 1,
                -(i.last_detected_at.timestamp() if i.last_detected_at else 0),
            )
        )
    counts = {"critical": 0, "warning": 0, "positive": 0}
    for item in items:
        counts[item.severity] = counts.get(item.severity, 0) + 1
    counts["total"] = len(items)
    return {
        "account": {"id": account.id, "name": account.name},
        "items": [serialize_insight(i) for i in items],
        "counts": counts,
        "period": {"start": None, "end": None},
    }


@router.get("")
def list_insights(
    _: CurrentUser,
    db: DbSession,
    account_id: int | None = Query(default=None),
    severity: str | None = Query(default=None),
    entity_type: str | None = Query(default=None),
    campaign_ext: str | None = Query(default=None),
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
    sort: str = Query(default="severity"),
) -> dict:
    return query_insights(
        db,
        account_id=account_id,
        severity=severity,
        entity_type=entity_type,
        campaign_ext=campaign_ext,
        date_from=date_from,
        date_to=date_to,
        sort=sort,
    )


@router.post("/recompute")
def recompute_insights(admin: AdminUser, db: DbSession, account_id: int | None = Query(default=None)) -> dict:
    from ..services.insights_engine import run_insights

    account = get_account_or_none(db, account_id)
    if account is None:
        raise HTTPException(status_code=404, detail="Нет подключённых аккаунтов.")
    items = run_insights(db, account.id, today=today_msk())
    db.commit()
    return {"ok": True, "count": len(items), "message": "Выводы пересчитаны."}
