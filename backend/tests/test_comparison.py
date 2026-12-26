"""Unit tests for the period comparison engine (T-011)."""

from __future__ import annotations

from datetime import date

import pytest

from app.rules import get_rules_config, with_threshold_override
from app.services.comparison import (
    ComparisonError,
    build_deltas,
    compute_delta,
    direction_to_severity,
    format_period_label,
    is_significant,
    monday_of,
    month_average_values,
    resolve_bases,
    resolve_period,
)
from app.services.metrics import add_raw, empty_totals


def test_monday_uses_last_completed_week():
    today = date(2026, 12, 28)  # Monday
    assert today.weekday() == 0
    period = resolve_period(today, "week")
    assert period.is_last_completed_week is True
    assert (period.start, period.end) == (date(2026, 12, 21), date(2026, 12, 27))
    assert period.days == 7
    bases = resolve_bases(today, period, "default")
    assert [b.key for b in bases] == ["previous_week", "previous_month_avg"]
    assert (bases[0].start, bases[0].end) == (date(2026, 12, 14), date(2026, 12, 20))
    assert (bases[1].start, bases[1].end) == (date(2026, 11, 1), date(2026, 11, 30))
    assert bases[1].days == 7
    assert "за ноябрь 2026" in bases[1].label
    assert "пересчёт на 7 дн." in bases[1].label


def test_midweek_comparable_days():
    today = date(2026, 12, 24)  # Thursday
    period = resolve_period(today, "week")
    assert period.is_last_completed_week is False
    assert (period.start, period.end) == (date(2026, 12, 21), date(2026, 12, 23))
    assert period.days == 3
    bases = resolve_bases(today, period, "default")
    prev_week, prev_month = bases
    assert (prev_week.start, prev_week.end) == (date(2026, 12, 14), date(2026, 12, 16))
    assert prev_week.kind == "range"
    assert prev_month.kind == "month_avg"
    assert (prev_month.start, prev_month.end) == (date(2026, 11, 1), date(2026, 11, 30))
    assert prev_month.days == 3


def test_sunday_period_within_same_week():
    today = date(2026, 12, 27)  # Sunday
    period = resolve_period(today, "week")
    assert (period.start, period.end) == (date(2026, 12, 21), date(2026, 12, 26))
    assert period.days == 6
    bases = resolve_bases(today, period, "default")
    assert (bases[0].start, bases[0].end) == (date(2026, 12, 14), date(2026, 12, 19))


def test_month_boundary_previous_month():
    today = date(2026, 1, 3)  # Saturday, week Mon 29 Dec 2025 .. Fri 2 Jan 2026
    period = resolve_period(today, "week")
    assert (period.start, period.end) == (date(2025, 12, 29), date(2026, 1, 2))
    assert period.days == 5
    bases = resolve_bases(today, period, "default")
    prev_month = bases[1]
    assert (prev_month.start, prev_month.end) == (date(2025, 12, 1), date(2025, 12, 31))
    assert prev_month.days == 5
    assert "за декабрь 2025" in prev_month.label
    assert (bases[0].start, bases[0].end) == (date(2025, 12, 22), date(2025, 12, 26))


def test_leap_year_february_average():
    today = date(2024, 3, 5)  # Tuesday, current period = Monday 4 March (1 day)
    period = resolve_period(today, "week")
    assert (period.start, period.end) == (date(2024, 3, 4), date(2024, 3, 4))
    bases = resolve_bases(today, period, "default")
    prev_month = bases[1]
    assert (prev_month.start, prev_month.end) == (date(2024, 2, 1), date(2024, 2, 29))
    # Summable: average daily × target days; February has 29 days in 2024.
    daily = {}
    for day in range(1, 30):
        totals = empty_totals()
        add_raw(totals, {"cost": 290.0, "clicks": 10.0, "impressions": 100.0, "goal_visits": 1.0, "visits": 10.0})
        daily[date(2024, 2, day)] = totals
    values = month_average_values(daily, prev_month.start, prev_month.end, 1, ["cost", "clicks", "ctr"])
    # cost sum = 29 * 290 = 8410; avg daily = 290; target 1 day → 290
    assert values["cost"] == pytest.approx(290.0)
    assert values["clicks"] == pytest.approx(10.0)
    assert values["ctr"] == pytest.approx(10.0)  # daily CTR 10/100 = 10%


def test_month_average_summable_and_relative_with_partial_month_data():
    daily = {}
    for day, cost, clicks in [(1, 100.0, 10.0), (2, 300.0, 30.0), (3, 200.0, 10.0)]:
        totals = empty_totals()
        add_raw(totals, {"cost": cost, "clicks": clicks, "impressions": 100.0})
        daily[date(2026, 11, day)] = totals
    # November has 30 calendar days; we have data only for 3 days.
    values = month_average_values(daily, date(2026, 11, 1), date(2026, 11, 30), 7, ["cost", "ctr"])
    # summable: (600 / 30) * 7 = 140
    assert values["cost"] == pytest.approx(140.0)
    # relative: mean of daily CTR (10%, 30%, 10%) = 16.666...%
    assert values["ctr"] == pytest.approx((10 + 30 + 10) / 3)


def test_custom_period_and_bases_validation():
    today = date(2026, 12, 26)
    period = resolve_period(today, "custom", date(2026, 12, 1), date(2026, 12, 14))
    assert period.days == 14
    bases = resolve_bases(today, period, "default")
    assert [b.key for b in bases] == ["previous_equal"]
    assert (bases[0].start, bases[0].end) == (date(2026, 11, 17), date(2026, 11, 30))

    custom_base = resolve_bases(
        today, period, "custom", date(2026, 10, 1), date(2026, 10, 14)
    )[0]
    assert custom_base.key == "custom" and custom_base.days == 14

    with pytest.raises(ComparisonError):
        resolve_period(today, "custom", date(2026, 12, 1), date(2026, 12, 26))  # includes today
    with pytest.raises(ComparisonError):
        resolve_period(today, "custom", date(2026, 12, 14), date(2026, 12, 1))  # reversed
    with pytest.raises(ComparisonError):
        resolve_period(today, "custom", date(2024, 1, 1), date(2026, 12, 1))  # > 2 years
    with pytest.raises(ComparisonError):
        resolve_period(today, "custom", date(2024, 12, 25), date(2024, 12, 31))  # older than 2 years
    with pytest.raises(ComparisonError):
        resolve_bases(today, period, "custom", date(2026, 12, 1), date(2026, 12, 26))  # base includes today
    with pytest.raises(ComparisonError):
        resolve_period(today, "custom")


def test_two_year_boundary_is_allowed():
    today = date(2026, 12, 26)
    earliest = date(2024, 12, 26)
    period = resolve_period(today, "custom", earliest, today.replace(day=25))
    assert period.days == 730
    with pytest.raises(ComparisonError):
        resolve_period(today, "custom", date(2024, 12, 25), today.replace(day=25))


def test_compute_delta_zero_and_negative_base():
    zero = compute_delta(10.0, 0.0)
    assert zero["change_abs"] == 10.0
    assert zero["change_pct"] is None
    assert zero["base_zero"] is True
    assert zero["direction"] == "up"

    negative = compute_delta(-5.0, -10.0)
    assert negative["change_abs"] == 5.0
    assert negative["change_pct"] is None
    assert negative["base_negative"] is True
    assert negative["direction"] == "up"

    normal = compute_delta(120.0, 100.0)
    assert normal["change_pct"] == pytest.approx(20.0)
    assert normal["direction"] == "up"

    flat = compute_delta(100.0, 100.0)
    assert flat["change_pct"] == 0.0 and flat["direction"] == "flat"

    none = compute_delta(None, 100.0)
    assert none["direction"] == "none" and none["change_pct"] is None


def test_build_deltas_and_significance_config():
    current = {"cost": 130.0, "clicks": 90.0, "cpa": 150.0, "ctr": 4.0, "visits": 80.0, "goal_visits": 12.0}
    base = {"cost": 100.0, "clicks": 100.0, "cpa": 100.0, "ctr": 5.0, "visits": 100.0, "goal_visits": 50.0}
    keys = list(current.keys())
    deltas = build_deltas(current, base, keys)
    config = get_rules_config()
    assert is_significant("cpa", deltas["cpa"], base, config) is True  # +50% ≥ 20%
    assert is_significant("ctr", deltas["ctr"], base, config) is True  # -20% ≥ 15%
    assert is_significant("visits", deltas["visits"], base, config) is True  # -20% ≥ 20%

    # Changing threshold in config changes the result without code changes.
    strict = with_threshold_override(config, "cpa", threshold_pct=60)
    assert is_significant("cpa", deltas["cpa"], base, strict) is False

    # Minimum base volume is respected: clicks base 50 < 100 → not significant.
    low_base = dict(base, clicks=50.0)
    assert is_significant("ctr", deltas["ctr"], low_base, config) is False

    # Negative and zero bases are never significant by percent.
    zero_delta = compute_delta(10.0, 0.0)
    assert is_significant("cpa", zero_delta, base, config) is False


def test_direction_to_severity():
    up = compute_delta(120.0, 100.0)
    down = compute_delta(80.0, 100.0)
    assert direction_to_severity("visits", up) == "positive"
    assert direction_to_severity("visits", down) == "negative"
    assert direction_to_severity("cpa", up) == "negative"
    assert direction_to_severity("cpa", down) == "positive"
    assert direction_to_severity("cost", up) == "neutral"


def test_weekday_helpers():
    assert monday_of(date(2026, 12, 26)) == date(2026, 12, 21)
    assert monday_of(date(2026, 12, 21)) == date(2026, 12, 21)
    assert format_period_label(date(2026, 12, 21), date(2026, 12, 25)) == "21–25 декабря 2026"
    assert format_period_label(date(2026, 12, 31), date(2027, 1, 2)) == "31 декабря 2026 — 2 января 2027"
