"""Daily scheduler: runs synchronization at 00:00 Europe/Moscow (T-008)."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta

from ..config import get_settings
from ..db import get_session_factory
from ..timeutil import msk_tz, now_msk, today_msk
from .sync_service import SyncConflictError, create_run, get_active_run, run_sync

logger = logging.getLogger("director.scheduler")


def next_daily_run(now: datetime, hour: int | None = None, minute: int | None = None) -> datetime:
    """Return the next scheduled datetime (00:00 MSK by default) strictly after now."""
    settings = get_settings()
    hour = settings.scheduler_hour_msk if hour is None else hour
    minute = settings.scheduler_minute_msk if minute is None else minute
    tz = msk_tz()
    local = now.astimezone(tz) if now.tzinfo else now.replace(tzinfo=tz)
    candidate = local.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if candidate <= local:
        candidate = candidate + timedelta(days=1)
    return candidate


def is_due(
    now: datetime,
    last_triggered: datetime | None,
    hour: int | None = None,
    minute: int | None = None,
    window_minutes: int = 10,
) -> bool:
    """Whether the daily run should be triggered at `now` (used for tests with fake time).

    Before the first trigger of the process (``last_triggered is None``) the run fires
    only near the scheduled moment (within ``window_minutes``) — starting the server
    in the middle of the day does not trigger an immediate sync. After a trigger,
    a missed midnight (e.g. the process was asleep) is caught up once on the next poll.
    """
    settings = get_settings()
    hour = settings.scheduler_hour_msk if hour is None else hour
    minute = settings.scheduler_minute_msk if minute is None else minute
    tz = msk_tz()
    local = now.astimezone(tz) if now.tzinfo else now.replace(tzinfo=tz)
    scheduled = local.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if last_triggered is None:
        return scheduled <= local < scheduled + timedelta(minutes=window_minutes)
    last_local = last_triggered.astimezone(tz) if last_triggered.tzinfo else last_triggered.replace(tzinfo=tz)
    if last_local.date() >= local.date():
        return False
    return local >= scheduled


def trigger_daily_sync(created_by: int | None = None):
    """Create and execute a daily sync run covering the last 14 days. Returns run id or None."""
    session = get_session_factory()()
    try:
        if get_active_run(session) is not None:
            logger.info("Daily sync skipped: another sync is running")
            return None
        today = today_msk()
        end = today - timedelta(days=1)
        start = today - timedelta(days=int(get_settings().sync_default_days))
        run = create_run(
            session,
            job_type="daily",
            period_start=start,
            period_end=end,
            created_by=created_by,
            details={"steps": [], "source": "scheduler"},
        )
        run_id = run.id
    except SyncConflictError:
        return None
    finally:
        session.close()
    run_sync(get_session_factory(), run_id)
    return run_id


class DailyScheduler:
    def __init__(self) -> None:
        self._task: asyncio.Task | None = None
        self._stop = asyncio.Event()
        self.last_triggered: datetime | None = None

    def start(self) -> None:
        if self._task is None:
            self._stop = asyncio.Event()
            self._task = asyncio.create_task(self._loop(), name="director-daily-scheduler")

    async def stop(self) -> None:
        self._stop.set()
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
            self._task = None

    async def _loop(self) -> None:
        settings = get_settings()
        poll = max(1.0, float(settings.scheduler_poll_seconds))
        while not self._stop.is_set():
            try:
                now = now_msk()
                if is_due(now, self.last_triggered):
                    self.last_triggered = now
                    logger.info("Triggering daily sync at %s", now.isoformat())
                    await asyncio.to_thread(trigger_daily_sync)
                next_run = next_daily_run(now)
                wait = max(0.5, min(poll, (next_run - now).total_seconds()))
                try:
                    await asyncio.wait_for(self._stop.wait(), timeout=wait)
                except TimeoutError:
                    pass
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001
                logger.exception("Scheduler loop error")
                await asyncio.sleep(min(poll, 30.0))


scheduler = DailyScheduler()
