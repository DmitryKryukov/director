from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from .config import get_settings

UTC = UTC


def msk_tz() -> ZoneInfo:
    return ZoneInfo(get_settings().timezone)


def now_msk() -> datetime:
    return datetime.now(msk_tz())


def now_utc() -> datetime:
    return datetime.now(UTC)


def today_msk() -> date:
    return now_msk().date()


def to_msk(value: datetime) -> datetime:
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(msk_tz())


def to_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        value = value.replace(tzinfo=msk_tz())
    return value.astimezone(UTC)


def naive_utcnow() -> datetime:
    """UTC now as a naive datetime (portable with SQLite and PostgreSQL TIMESTAMP)."""
    return datetime.now(UTC).replace(tzinfo=None)


def day_start_msk(d: date) -> datetime:
    return datetime.combine(d, time.min, tzinfo=msk_tz())


def day_end_msk(d: date) -> datetime:
    return datetime.combine(d, time.max, tzinfo=msk_tz())


def days_range(start: date, end: date) -> list[date]:
    if end < start:
        return []
    return [start + timedelta(days=i) for i in range((end - start).days + 1)]


def month_bounds(year: int, month: int) -> tuple[date, date]:
    first = date(year, month, 1)
    if month == 12:
        nxt = date(year + 1, 1, 1)
    else:
        nxt = date(year, month + 1, 1)
    return first, nxt - timedelta(days=1)


def prev_month_of(d: date) -> tuple[date, date]:
    first = d.replace(day=1)
    prev_last = first - timedelta(days=1)
    return prev_last.replace(day=1), prev_last


def add_months(year: int, month: int, delta: int) -> tuple[int, int]:
    total = year * 12 + (month - 1) + delta
    return total // 12, total % 12 + 1
