"""Synchronization orchestration (T-008).

- Initial load: full 2-year history with progress.
- Scheduled daily run at 00:00 Europe/Moscow.
- Manual run: chosen period (default last 14 days), progress, single-run lock.
- Full reload of 2-year history: explicit separate job type.
- Retries with exponential backoff; status/progress/errors persisted in sync_runs.
- After loading: marts are rebuilt, associated conversions recomputed, insights
  and weekly summary regenerated, retention (2 years) applied.
"""

from __future__ import annotations

import time
from datetime import date, timedelta
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from ..config import get_settings
from ..models import (
    AdAccount,
    AssociatedConversionDaily,
    DirectGoalStat,
    DirectStatDaily,
    MartCampaignDaily,
    MartSliceDaily,
    MetricaCounter,
    MetricaGoalStat,
    MetricaStatDaily,
    SyncRun,
    VisitChain,
)
from ..timeutil import naive_utcnow, today_msk
from .mart import rebuild_marts

ACTIVE_STATUSES = ("queued", "running")
STAGE_WEIGHTS: list[tuple[str, str, int]] = [
    ("prepare", "Подготовка к синхронизации", 5),
    ("direct", "Загрузка структуры и статистики Директа", 35),
    ("metrica", "Загрузка статистики и целей Метрики", 60),
    ("marts", "Пересчёт витрин и производных метрик", 80),
    ("associated", "Пересчёт ассоциированных конверсий", 88),
    ("insights", "Генерация выводов и недельной динамики", 96),
    ("done", "Готово", 100),
]


class SyncConflictError(Exception):
    pass


class SyncValidationError(Exception):
    pass


def get_active_run(session: Session) -> SyncRun | None:
    return session.scalars(
        select(SyncRun).where(SyncRun.status.in_(ACTIVE_STATUSES)).order_by(SyncRun.id.desc())
    ).first()


def get_last_run(session: Session, status: str | None = None) -> SyncRun | None:
    stmt = select(SyncRun).order_by(SyncRun.id.desc())
    if status:
        stmt = stmt.where(SyncRun.status == status)
    return session.scalars(stmt).first()


def validate_manual_period(date_from: date, date_to: date, today: date) -> tuple[date, date]:
    if date_to < date_from:
        raise SyncValidationError("Дата окончания раньше даты начала.")
    if date_to > today - timedelta(days=1):
        raise SyncValidationError("Сегодняшний день ещё не завершён: выберите дату окончания не позже вчерашнего дня.")
    min_start = today - timedelta(days=730)
    if date_from < min_start:
        raise SyncValidationError(f"Доступны данные только за последние 2 года (с {min_start.strftime('%d.%m.%Y')}).")
    if (date_to - date_from).days + 1 > 730:
        raise SyncValidationError("Период синхронизации не может превышать 2 года (730 дней).")
    return date_from, date_to


def create_run(
    session: Session,
    *,
    job_type: str,
    period_start: date,
    period_end: date,
    account_id: int | None = None,
    created_by: int | None = None,
    details: dict[str, Any] | None = None,
) -> SyncRun:
    active = get_active_run(session)
    if active is not None:
        raise SyncConflictError("Синхронизация уже выполняется. Дождитесь её завершения — параллельный запуск запрещён.")
    run = SyncRun(
        account_id=account_id,
        job_type=job_type,
        status="queued",
        progress=0,
        stage="В очереди",
        period_start=period_start,
        period_end=period_end,
        lock_key="global",
        created_by=created_by,
        details=details or {"steps": []},
    )
    session.add(run)
    try:
        session.commit()
    except IntegrityError:
        session.rollback()
        raise SyncConflictError("Синхронизация уже выполняется. Дождитесь её завершения — параллельный запуск запрещён.") from None
    session.refresh(run)
    return run


def _update_run(session: Session, run: SyncRun, progress: int, stage: str, **extra: Any) -> None:
    run.progress = progress
    run.stage = stage
    for key, value in extra.items():
        setattr(run, key, value)
    session.commit()


def _steps_payload(active_key: str | None = None, failed_key: str | None = None) -> list[dict[str, Any]]:
    steps = []
    for key, label, progress in STAGE_WEIGHTS:
        status = "pending"
        if failed_key == key:
            status = "failed"
        elif active_key == key:
            status = "running"
        steps.append({"key": key, "label": label, "progress": progress, "status": status})
    return steps


def apply_retention(session: Session, today: date | None = None) -> dict[str, int]:
    """Remove data older than 2 years (retention policy)."""
    settings = get_settings()
    today = today or today_msk()
    cutoff = today - timedelta(days=int(settings.retention_days))
    removed: dict[str, int] = {}
    targets = [
        ("direct_stats_daily", DirectStatDaily),
        ("direct_goal_stats", DirectGoalStat),
        ("metrica_stats_daily", MetricaStatDaily),
        ("metrica_goal_stats", MetricaGoalStat),
        ("mart_campaign_daily", MartCampaignDaily),
        ("mart_slice_daily", MartSliceDaily),
        ("associated_conversions_daily", AssociatedConversionDaily),
    ]
    for name, model_cls in targets:
        result = session.execute(delete(model_cls.__table__).where(model_cls.stat_date < cutoff))
        removed[name] = int(result.rowcount or 0)
    result = session.execute(delete(VisitChain.__table__).where(VisitChain.visit_time < cutoff))
    removed["visit_chains"] = int(result.rowcount or 0)
    return removed


def _demo_sync(session: Session, run: SyncRun, accounts: list[AdAccount], today: date) -> None:
    from ..demo_data import (
        DEMO_ACCOUNT_EXTERNAL,
        ensure_demo_structure,
        generate_demo_raw,
        generate_demo_visit_chains,
    )
    from .associated import compute_associated_conversions
    from .insights_engine import run_insights
    from .weekly import generate_weekly_summary

    settings = get_settings()
    delay = float(settings.sync_demo_delay)
    period_start = run.period_start or (today - timedelta(days=730))
    period_end = run.period_end or (today - timedelta(days=1))

    def pause() -> None:
        if delay > 0:
            time.sleep(delay)

    _update_run(session, run, 5, "Подготовка к синхронизации", details={"steps": _steps_payload("prepare")})
    pause()

    demo_accounts = [a for a in accounts if a.external_id == DEMO_ACCOUNT_EXTERNAL]
    raw_stats: dict[str, int] = {}
    for account in demo_accounts:
        counter = session.scalars(
            select(MetricaCounter).where(MetricaCounter.linked_ad_account_id == account.id)
        ).first()
        if counter is None:
            continue
        ensure_demo_structure(session, account, counter)
        if run.job_type == "full_reload":
            for model_cls in (MartCampaignDaily, MartSliceDaily, AssociatedConversionDaily):
                session.execute(delete(model_cls.__table__).where(model_cls.account_id == account.id))
            session.commit()
        _update_run(session, run, 20, "Загрузка структуры и статистики Директа", details={"steps": _steps_payload("direct")})
        direct_only_start = period_start
        direct_only_end = period_end
        direct_rows = generate_demo_raw(session, account, counter, direct_only_start, direct_only_end, today)
        session.commit()
        raw_stats = {k: raw_stats.get(k, 0) + v for k, v in direct_rows.items()}
        pause()
        _update_run(session, run, 60, "Загрузка статистики и целей Метрики", details={"steps": _steps_payload("metrica")})
        pause()
        _update_run(session, run, 80, "Пересчёт витрин и производных метрик", details={"steps": _steps_payload("marts")})
        full = run.job_type in ("initial", "full_reload")
        rebuild_marts(session, account_id=account.id, date_from=period_start, date_to=period_end, full=full)
        session.commit()
        pause()
        _update_run(
            session, run, 88, "Пересчёт ассоциированных конверсий", details={"steps": _steps_payload("associated")}
        )
        chain_end = period_end
        chain_start = max(period_start, today - timedelta(days=89))
        if chain_end >= chain_start:
            generate_demo_visit_chains(session, counter, chain_start, chain_end, today)
            session.commit()
            compute_associated_conversions(session, account.id, chain_start, chain_end)
            session.commit()
        pause()
        _update_run(session, run, 96, "Генерация выводов и недельной динамики", details={"steps": _steps_payload("insights")})
        run_insights(session, account.id, today=today)
        generate_weekly_summary(session, account.id, today=today)
        account.last_synced_at = naive_utcnow()
        counter.last_synced_at = naive_utcnow()
        session.commit()
        pause()

    apply_retention(session, today)
    session.commit()
    if not demo_accounts:
        # Nothing to do for non-demo accounts in demo mode.
        _update_run(session, run, 80, "Пересчёт витрин и производных метрик")
        pause()
        run_insights(session, accounts[0].id, today=today) if accounts else None
        generate_weekly_summary(session, accounts[0].id, today=today) if accounts else None
    _update_run(
        session,
        run,
        100,
        "Готово",
        details={"steps": _steps_payload("done"), "rows": raw_stats},
    )


def _chunk_ranges(start: date, end: date, chunk_days: int = 31) -> list[tuple[date, date]]:
    """Split a date range into chunks to bound memory usage on 2-year history."""
    chunks: list[tuple[date, date]] = []
    cursor = start
    while cursor <= end:
        chunk_end = min(end, cursor + timedelta(days=chunk_days - 1))
        chunks.append((cursor, chunk_end))
        cursor = chunk_end + timedelta(days=1)
    return chunks


def _real_sync(session: Session, run: SyncRun, accounts: list[AdAccount], today: date) -> None:
    """Real Yandex API synchronization path (requires configured OAuth app).

    Order matters: Direct conversion reports pick up Metrica goals from the local dictionary, so
    goals are refreshed before loading Direct statistics. The period is loaded in 31-day chunks to
    keep memory bounded for the initial/full 2-year history; marts are rebuilt once afterwards.
    Visit chains are re-read for the last 14 days on routine runs (retroactive visit updates) and
    for the whole period on initial/full reloads.
    """
    from .associated import compute_associated_conversions
    from .direct_connector import DirectConnector
    from .insights_engine import run_insights
    from .metrica_connector import MetricaConnector
    from .visit_chains import MetricaLogsClient
    from .weekly import generate_weekly_summary

    period_start = run.period_start or (today - timedelta(days=14))
    period_end = run.period_end or (today - timedelta(days=1))
    chunks = _chunk_ranges(period_start, period_end)
    full = run.job_type in ("initial", "full_reload")
    _update_run(session, run, 5, "Подготовка к синхронизации", details={"steps": _steps_payload("prepare")})
    direct_connector = DirectConnector()
    metrica_connector = MetricaConnector()
    logs_client = MetricaLogsClient()

    for account in accounts:
        counters = list(
            session.scalars(select(MetricaCounter).where(MetricaCounter.linked_ad_account_id == account.id))
        )
        _update_run(
            session,
            run,
            10,
            "Загрузка структуры Директа и целей Метрики",
            details={"steps": _steps_payload("direct")},
        )
        direct_connector.sync_structure(session, account)
        for counter in counters:
            metrica_connector.sync_goals(session, counter, account_id=account.id)
        session.commit()

        for chunk_index, (chunk_start, chunk_end) in enumerate(chunks, start=1):
            stage = (
                f"Загрузка статистики Директа и Метрики: {chunk_start.strftime('%d.%m.%Y')} — "
                f"{chunk_end.strftime('%d.%m.%Y')} ({chunk_index} из {len(chunks)})"
            )
            progress = 20 + int(38 * (chunk_index - 1) / max(1, len(chunks)))
            active_step = "direct" if chunk_index == 1 else "metrica"
            _update_run(session, run, progress, stage, details={"steps": _steps_payload(active_step)})
            direct_connector.sync_period(session, account, chunk_start, chunk_end)
            for counter in counters:
                # Goals are already refreshed above; avoid extra API calls for every chunk.
                metrica_connector.sync_counter(
                    session, counter, account, chunk_start, chunk_end, sync_goals=False
                )
            session.commit()

        _update_run(
            session, run, 60, "Загрузка статистики и целей Метрики", details={"steps": _steps_payload("metrica")}
        )
        _update_run(
            session, run, 80, "Пересчёт витрин и производных метрик", details={"steps": _steps_payload("marts")}
        )
        rebuild_marts(session, account_id=account.id, date_from=period_start, date_to=period_end, full=full)
        session.commit()

        _update_run(
            session, run, 88, "Пересчёт ассоциированных конверсий", details={"steps": _steps_payload("associated")}
        )
        logs_start = period_start if full else max(period_start, today - timedelta(days=14))
        if logs_start <= period_end:
            for counter in counters:
                logs_client.load_period(session, counter, logs_start, period_end)
                session.commit()
            compute_associated_conversions(session, account.id, logs_start, period_end)
            session.commit()

        _update_run(
            session,
            run,
            96,
            "Генерация выводов и недельной динамики",
            details={"steps": _steps_payload("insights")},
        )
        run_insights(session, account.id, today=today)
        generate_weekly_summary(session, account.id, today=today)
        account.last_synced_at = naive_utcnow()
        for counter in counters:
            counter.last_synced_at = naive_utcnow()
        session.commit()

    apply_retention(session, today)
    session.commit()
    _update_run(session, run, 100, "Готово", details={"steps": _steps_payload("done")})


def run_sync(session_factory: sessionmaker, run_id: int) -> None:
    """Execute a sync run (synchronous; call from a background thread/task)."""
    settings = get_settings()
    session = session_factory()
    try:
        run = session.get(SyncRun, run_id)
        if run is None or run.status not in ACTIVE_STATUSES:
            return
        run.status = "running"
        run.started_at = naive_utcnow()
        run.error_message = None
        session.commit()
        today = today_msk()
        accounts = (
            [session.get(AdAccount, run.account_id)] if run.account_id else list(session.scalars(select(AdAccount)))
        )
        accounts = [a for a in accounts if a is not None]
        max_attempts = max(1, int(settings.sync_max_retries))
        for attempt in range(1, max_attempts + 1):
            run.attempts = attempt
            session.commit()
            try:
                if settings.demo_mode:
                    _demo_sync(session, run, accounts, today)
                else:
                    _real_sync(session, run, accounts, today)
                run = session.get(SyncRun, run_id)
                run.status = "success"
                run.progress = 100
                run.stage = "Готово"
                run.lock_key = None
                run.finished_at = naive_utcnow()
                run.error_message = None
                session.commit()
                return
            except Exception as exc:  # noqa: BLE001 - we persist any sync error for the UI
                session.rollback()
                run = session.get(SyncRun, run_id)
                if run is None:
                    return
                run.error_message = f"{type(exc).__name__}: {exc}"
                session.commit()
                if attempt < max_attempts:
                    backoff = float(settings.sync_retry_backoff_seconds) * (2 ** (attempt - 1))
                    if backoff > 0:
                        time.sleep(backoff)
                    run = session.get(SyncRun, run_id)
                    run.stage = f"Повторная попытка {attempt + 1} из {max_attempts}"
                    session.commit()
                    continue
                run.status = "failed"
                run.lock_key = None
                run.finished_at = naive_utcnow()
                run.stage = "Ошибка синхронизации"
                session.commit()
                return
    finally:
        session.close()
