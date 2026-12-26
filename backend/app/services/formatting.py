from __future__ import annotations

from .metrics import METRICS

NBSP = "\u00a0"


def format_number_ru(value: float | int | None, precision: int = 0) -> str:
    if value is None:
        return "—"
    number = float(value)
    formatted = f"{number:,.{precision}f}".replace(",", NBSP).replace(".", ",")
    return formatted


def format_metric_value(metric_key: str, value: float | None) -> str:
    if value is None:
        return "—"
    metric = METRICS.get(metric_key)
    if metric is None:
        return format_number_ru(value, 2)
    number = float(value)
    if metric.unit == "money":
        precision = 0 if abs(number) >= 100 else 2
        return f"{format_number_ru(number, precision)}{NBSP}₽"
    if metric.unit == "count":
        return format_number_ru(number, 0)
    if metric.unit == "percent":
        return f"{format_number_ru(number, metric.precision)}%"
    if metric.unit == "ratio":
        return format_number_ru(number, metric.precision)
    if metric.unit == "seconds":
        if number >= 60:
            minutes = int(number // 60)
            seconds = int(round(number - minutes * 60))
            if seconds == 60:
                minutes += 1
                seconds = 0
            return f"{minutes}{NBSP}мин {seconds}{NBSP}с"
        return f"{int(round(number))}{NBSP}с"
    return format_number_ru(number, metric.precision)


def format_pct_change(pct: float | None, signed: bool = True) -> str:
    if pct is None:
        return "—"
    rounded = round(float(pct), 1)
    if abs(rounded) >= 10:
        rounded = round(rounded)
    text = format_number_ru(abs(rounded), 0 if float(rounded).is_integer() else 1)
    if not signed:
        return f"{text}%"
    if rounded > 0:
        return f"+{text}%"
    if rounded < 0:
        return f"−{text}%"
    return "0%"
