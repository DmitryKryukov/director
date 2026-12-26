"""Period and comparison-base resolution plus delta calculation (T-011).

Contract (see docs/metrics.md and docs/api.md):
- All dates are calendar dates in Europe/Moscow. Today's data is never used.
- Default preset "week":
    * Tuesday–Sunday: current period = Monday..yesterday;
      base 1 = previous week, same weekdays (Mon..same weekday);
      base 2 = previous calendar month (before the period start month),
      recalculated for the same number of days (summable: avg daily × days,
      relative: mean of daily values).
    * Monday: current period = last completed week (Mon..Sun) vs the week before
      and vs the previous calendar month for 7 days.
- Arbitrary period: previous equal period by default; any base can be chosen.
- A base value of 0 or a negative base yields pct_change = None (abs change is kept).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import date, timedelta
from typing import Any

from ..rules import metric_significance_settings
from .metrics import METRICS, add_raw, derive, empty_totals

MAX_PERIOD_DAYS = 730

MONTHS_GEN = (
    "января",
    "февраля",
    "марта",
    "апреля",
    "мая",
    "июня",
    "июля",
    "августа",
    "сентября",
    "октября",
    "ноября",
    "декабря",
)

MONTHS_NOM = (
    "Январь",
    "Февраль",
    "Март",
    "Апрель",
    "Май",
    "Июнь",
    "Июль",
    "Август",
    "Сентябрь",
    "Октябрь",
    "Ноябрь",
    "Декабрь",
)

BASE_PRESET_LABELS = {
    "previous_equal": "Предыдущий равный период",
    "previous_week": "Предыдущая неделя (сопоставимые дни)",
    "previous_month_avg": "Среднее за предыдущий месяц",
    "custom": "Произвольный период",
}


class ComparisonError(ValueError):
    """Raised when period or base parameters are invalid."""


@dataclass(frozen=True)
class ResolvedPeriod:
    preset: str
    start: date
    end: date
    label: str
    is_last_completed_week: bool = False

    @property
    def days(self) -> int:
        return (self.end - self.start).days + 1


@dataclass(frozen=True)
class ResolvedBase:
    key: str
    label: str
    kind: str  # range | month_avg
    start: date
    end: date
    days: int
    month_label: str = ""

    @property
    def calendar_days(self) -> int:
        return (self.end - self.start).days + 1

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["kind"] = self.kind
        return data


def monday_of(d: date) -> date:
    return d - timedelta(days=d.weekday())


def prev_month_bounds(d: date) -> tuple[date, date]:
    first = d.replace(day=1)
    last = first - timedelta(days=1)
    return last.replace(day=1), last


def month_name_gen(d: date) -> str:
    return f"{MONTHS_GEN[d.month - 1]} {d.year}"


def month_key(d: date) -> str:
    return f"{d.year:04d}-{d.month:02d}"


def format_day_month(d: date) -> str:
    return f"{d.day} {MONTHS_GEN[d.month - 1]}"


def format_date_ru(d: date) -> str:
    return d.strftime("%d.%m.%Y")


def format_period_label(start: date, end: date) -> str:
    if start == end:
        return format_day_month(start) + f" {start.year}"
    if start.year == end.year:
        if start.month == end.month:
            return f"{start.day}–{end.day} {MONTHS_GEN[start.month - 1]} {start.year}"
        return f"{start.day} {MONTHS_GEN[start.month - 1]} — {end.day} {MONTHS_GEN[end.month - 1]} {start.year}"
    return f"{format_day_month(start)} {start.year} — {format_day_month(end)} {end.year}"


def _validate_custom(start: date, end: date, today: date, what: str) -> None:
    if end < start:
        raise ComparisonError(f"{what}: дата окончания раньше даты начала.")
    if end > today - timedelta(days=1):
        raise ComparisonError(f"{what}: сегодняшний день не учитывается, выберите дату окончания не позже вчерашнего дня.")
    min_start = today - timedelta(days=MAX_PERIOD_DAYS)
    if start < min_start:
        raise ComparisonError(f"{what}: доступны данные только за последние 2 года (с {format_date_ru(min_start)}).")
    if (end - start).days + 1 > MAX_PERIOD_DAYS:
        raise ComparisonError(f"{what}: длина периода не может превышать 2 года (730 дней).")


def resolve_period(
    today: date,
    preset: str = "week",
    date_from: date | None = None,
    date_to: date | None = None,
) -> ResolvedPeriod:
    """Resolve the analyzed period relative to today (MSK date)."""
    preset = preset or "week"
    if preset == "week":
        monday = monday_of(today)
        yesterday = today - timedelta(days=1)
        if yesterday < monday:
            # Today is Monday: the current week is empty, use last completed week.
            start = monday - timedelta(days=7)
            end = monday - timedelta(days=1)
            return ResolvedPeriod(
                preset="week",
                start=start,
                end=end,
                label=format_period_label(start, end),
                is_last_completed_week=True,
            )
        return ResolvedPeriod(
            preset="week",
            start=monday,
            end=yesterday,
            label=format_period_label(monday, yesterday),
        )
    if preset == "last_week":
        monday = monday_of(today)
        start = monday - timedelta(days=7)
        end = monday - timedelta(days=1)
        return ResolvedPeriod(
            preset="last_week",
            start=start,
            end=end,
            label=format_period_label(start, end),
        )
    if preset == "today_minus_14":
        end = today - timedelta(days=1)
        start = today - timedelta(days=14)
        return ResolvedPeriod(
            preset="today_minus_14",
            start=start,
            end=end,
            label=format_period_label(start, end),
        )
    if preset == "custom":
        if not date_from or not date_to:
            raise ComparisonError("Укажите обе даты периода.")
        _validate_custom(date_from, date_to, today, "Период")
        return ResolvedPeriod(
            preset="custom",
            start=date_from,
            end=date_to,
            label=format_period_label(date_from, date_to),
        )
    raise ComparisonError(f"Неизвестный пресет периода: {preset}")


def resolve_bases(
    today: date,
    period: ResolvedPeriod,
    base_preset: str | None = None,
    base_from: date | None = None,
    base_to: date | None = None,
) -> list[ResolvedBase]:
    """Resolve one or two comparison bases for the period."""
    preset = base_preset or "default"

    def previous_equal() -> ResolvedBase:
        length = period.days
        b_end = period.start - timedelta(days=1)
        b_start = period.start - timedelta(days=length)
        return ResolvedBase(
            key="previous_equal",
            label=f"Предыдущий равный период ({format_period_label(b_start, b_end)})",
            kind="range",
            start=b_start,
            end=b_end,
            days=length,
        )

    def previous_week() -> ResolvedBase:
        b_start = period.start - timedelta(days=7)
        b_end = period.end - timedelta(days=7)
        return ResolvedBase(
            key="previous_week",
            label=f"Предыдущая неделя ({format_period_label(b_start, b_end)})",
            kind="range",
            start=b_start,
            end=b_end,
            days=period.days,
        )

    def previous_month_avg() -> ResolvedBase:
        # For the default weekly preset the previous calendar month is taken
        # relative to today (e.g. the week spanning Dec 29 – Jan 2 on Jan 3
        # compares against December). For arbitrary periods — relative to the
        # period start month.
        ref_date = today if period.preset == "week" else period.start
        m_start, m_end = prev_month_bounds(ref_date)
        m_label = f"{MONTHS_NOM[m_start.month - 1]} {m_start.year}"
        return ResolvedBase(
            key="previous_month_avg",
            label=f"Среднее за {MONTHS_NOM[m_start.month - 1].lower()} {m_start.year} (пересчёт на {period.days} дн.)",
            kind="month_avg",
            start=m_start,
            end=m_end,
            days=period.days,
            month_label=m_label,
        )

    if preset == "default":
        if period.preset == "week":
            return [previous_week(), previous_month_avg()]
        return [previous_equal()]
    if preset == "previous_equal":
        return [previous_equal()]
    if preset == "previous_week":
        return [previous_week()]
    if preset == "previous_month_avg":
        return [previous_month_avg()]
    if preset == "custom":
        if not base_from or not base_to:
            raise ComparisonError("Укажите обе даты базы сравнения.")
        _validate_custom(base_from, base_to, today, "База сравнения")
        return [
            ResolvedBase(
                key="custom",
                label=f"Произвольный период ({format_period_label(base_from, base_to)})",
                kind="range",
                start=base_from,
                end=base_to,
                days=(base_to - base_from).days + 1,
            )
        ]
    raise ComparisonError(f"Неизвестный пресет базы сравнения: {preset}")


def daily_metric_values(daily_totals: dict[date, dict[str, float]], metric: str) -> list[float]:
    values: list[float] = []
    for totals in daily_totals.values():
        v = derive(totals).get(metric)
        if v is not None:
            values.append(float(v))
    return values


def month_average_values(
    month_daily: dict[date, dict[str, float]],
    month_start: date,
    month_end: date,
    target_days: int,
    keys: list[str] | tuple[str, ...],
) -> dict[str, float | None]:
    """Recalculate previous calendar month for the same number of days.

    Summable metrics: average daily value × target_days.
    Relative metrics: arithmetic mean of daily values (days with a defined value).
    """
    calendar_days = (month_end - month_start).days + 1
    totals = empty_totals()
    for d in sorted(month_daily):
        if month_start <= d <= month_end:
            add_raw(totals, month_daily[d])
    result: dict[str, float | None] = {}
    daily_cache: dict[str, list[float]] = {}
    derived_month = derive(totals)
    for key in keys:
        metric = METRICS.get(key)
        if metric is None:
            result[key] = derived_month.get(key)
            continue
        if metric.kind == "summable":
            month_sum = float(totals.get(key) or 0.0)
            result[key] = (month_sum / calendar_days) * target_days if calendar_days else None
        else:
            if key not in daily_cache:
                daily_cache[key] = daily_metric_values(month_daily, key)
            vals = daily_cache[key]
            result[key] = sum(vals) / len(vals) if vals else None
    return result


def values_from_totals(totals: dict[str, float], keys: list[str] | tuple[str, ...]) -> dict[str, float | None]:
    derived = derive(totals)
    return {key: derived.get(key) for key in keys}


def compute_delta(current: float | None, base: float | None) -> dict[str, Any]:
    """Absolute and relative change with zero/negative base handling."""
    if current is None or base is None:
        return {
            "current": current,
            "base": base,
            "change_abs": None,
            "change_pct": None,
            "direction": "none",
            "base_zero": False,
            "base_negative": False,
        }
    change_abs = float(current) - float(base)
    eps = 1e-9
    if change_abs > eps:
        direction = "up"
    elif change_abs < -eps:
        direction = "down"
    else:
        direction = "flat"
        change_abs = 0.0
    if base > eps:
        change_pct: float | None = (change_abs / base) * 100.0
        base_zero = False
        base_negative = False
    elif abs(base) <= eps:
        change_pct = None
        base_zero = True
        base_negative = False
    else:
        change_pct = None
        base_zero = False
        base_negative = True
    return {
        "current": float(current),
        "base": float(base),
        "change_abs": change_abs,
        "change_pct": change_pct,
        "direction": direction,
        "base_zero": base_zero,
        "base_negative": base_negative,
    }


def build_deltas(
    current_values: dict[str, float | None],
    base_values: dict[str, float | None],
    keys: list[str] | tuple[str, ...],
) -> dict[str, dict[str, Any]]:
    return {key: compute_delta(current_values.get(key), base_values.get(key)) for key in keys}


def is_significant(
    metric_key: str,
    delta: dict[str, Any],
    base_values: dict[str, float | None],
    config: dict[str, Any],
) -> bool:
    """Significance check by configurable threshold and minimum base volume."""
    pct = delta.get("change_pct")
    if pct is None:
        return False
    threshold, min_base = metric_significance_settings(config, metric_key)
    if abs(pct) < threshold:
        return False
    for volume_metric, minimum in min_base.items():
        base_value = base_values.get(volume_metric)
        if base_value is None or float(base_value) < float(minimum):
            return False
    return True


def direction_to_severity(metric_key: str, delta: dict[str, Any], positive_is_bad: bool = True) -> str:
    """Map metric movement to a severity-ish label.

    For metrics where growth is good (clicks/visits/CTR), up → positive, down → negative.
    For cost metrics (cost, cpc, cpa), up → negative, down → positive.
    Unknown metrics default to neutral.
    """
    metric = METRICS.get(metric_key)
    direction = delta.get("direction")
    if metric is None or metric.higher_is_better is None or direction in ("flat", "none"):
        return "neutral"
    is_up = direction == "up"
    good = (metric.higher_is_better and is_up) or ((not metric.higher_is_better) and not is_up)
    return "positive" if good else "negative"
