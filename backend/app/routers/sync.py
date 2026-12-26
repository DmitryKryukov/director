from __future__ import annotations

from datetime import date, timedelta

from fastapi import APIRouter, BackgroundTasks, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import select

from ..config import get_settings
from ..db import get_session_factory
from ..deps import AdminUser, CurrentUser, DbSession
from ..models import AdAccount, MetricaCounter, SyncRun
from ..services.sync_service import (
    SyncConflictError,
    SyncValidationError,
    create_run,
    get_active_run,
    get_last_run,
    run_sync,
    validate_manual_period,
)
from ..timeutil import now_msk, today_msk

router = APIRouter(prefix="/api/sync", tags=["sync"])


def serialize_run(run: SyncRun | None) -> dict | None:
    if run is None:
        return None
    return {
        "id": run.id,
        "account_id": run.account_id,
        "job_type": run.job_type,
        "status": run.status,
        "progress": run.progress,
        "stage": run.stage,
        "period_start": run.period_start.isoformat() if run.period_start else None,
        "period_end": run.period_end.isoformat() if run.period_end else None,
        "error_message": run.error_message,
        "attempts": run.attempts,
        "created_by": run.created_by,
        "created_at": run.created_at.isoformat() if run.created_at else None,
        "started_at": run.started_at.isoformat() if run.started_at else None,
        "finished_at": run.finished_at.isoformat() if run.finished_at else None,
        "details": run.details or {},
    }


@router.get("/status")
def sync_status(_: CurrentUser, db: DbSession) -> dict:
    active = get_active_run(db)
    last_success = get_last_run(db, "success")
    last_failed = get_last_run(db, "failed")
    last_run = get_last_run(db)
    accounts = list(db.scalars(select(AdAccount).order_by(AdAccount.id)))
    counters = list(db.scalars(select(MetricaCounter).order_by(MetricaCounter.id)))
    return {
        "running": serialize_run(active),
        "active": active is not None,
        "last_run": serialize_run(last_run),
        "last_success": serialize_run(last_success),
        "last_failed": serialize_run(last_failed),
        "accounts": [
            {
                "id": a.id,
                "name": a.name,
                "last_synced_at": a.last_synced_at.isoformat() if a.last_synced_at else None,
            }
            for a in accounts
        ],
        "counters": [
            {
                "id": c.id,
                "name": c.name,
                "last_synced_at": c.last_synced_at.isoformat() if c.last_synced_at else None,
            }
            for c in counters
        ],
        "server_time": now_msk().isoformat(),
    }


@router.get("/runs")
def list_runs(_: CurrentUser, db: DbSession, limit: int = Query(default=20, ge=1, le=100)) -> dict:
    runs = list(db.scalars(select(SyncRun).order_by(SyncRun.id.desc()).limit(limit)))
    return {"runs": [serialize_run(r) for r in runs]}


@router.get("/runs/{run_id}")
def get_run(run_id: int, _: CurrentUser, db: DbSession) -> dict:
    run = db.get(SyncRun, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Запуск синхронизации не найден.")
    return {"run": serialize_run(run)}


class ManualSyncRequest(BaseModel):
    date_from: date | None = None
    date_to: date | None = None


@router.post("/manual", status_code=202)
def start_manual_sync(
    payload: ManualSyncRequest,
    background_tasks: BackgroundTasks,
    admin: AdminUser,
    db: DbSession,
) -> dict:
    settings = get_settings()
    today = today_msk()
    end = payload.date_to or (today - timedelta(days=1))
    start = payload.date_from or (today - timedelta(days=int(settings.sync_default_days)))
    try:
        validate_manual_period(start, end, today)
    except SyncValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    try:
        run = create_run(
            db,
            job_type="manual",
            period_start=start,
            period_end=end,
            created_by=admin.id,
            details={"steps": [], "source": "manual"},
        )
    except SyncConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    background_tasks.add_task(run_sync, get_session_factory(), run.id)
    return {"run": serialize_run(run), "message": "Синхронизация запущена."}


class FullReloadRequest(BaseModel):
    confirm: bool = False


@router.post("/full", status_code=202)
def start_full_reload(
    payload: FullReloadRequest,
    background_tasks: BackgroundTasks,
    admin: AdminUser,
    db: DbSession,
) -> dict:
    if not payload.confirm:
        raise HTTPException(
            status_code=400,
            detail="Полная перезагрузка истории требует явного подтверждения.",
        )
    settings = get_settings()
    today = today_msk()
    start = today - timedelta(days=int(settings.demo_history_days))
    end = today - timedelta(days=1)
    try:
        run = create_run(
            db,
            job_type="full_reload",
            period_start=start,
            period_end=end,
            created_by=admin.id,
            details={"steps": [], "source": "full_reload"},
        )
    except SyncConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    background_tasks.add_task(run_sync, get_session_factory(), run.id)
    return {"run": serialize_run(run), "message": "Полная перезагрузка истории за 2 года запущена."}
