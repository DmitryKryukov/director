"""Weekly text summary «Динамика за неделю» (T-019).

Rules (context/insights.md):
- Calendar week Monday–Sunday; today is never included.
- Current week: Mon..yesterday compared to comparable days of the previous week
  and to the average of the previous calendar month recalculated for the same
  number of days (summable: avg daily × days, relative: mean daily value).
- Monday: last completed week (Mon–Sun) to the previous week and previous month.
- Significance threshold: configurable per metric (default ±20%) plus minimum
  base volume. Significant if exceeded on at least one of the two bases.
- Deterministic Russian templates, no LLM. Snapshot-tested.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import (
    ATTRIBUTION_MODEL_LABELS,
    AdAccount,
    Campaign,
    MartCampaignDaily,
    WeeklySummary,
)
from ..rules import get_rules_config
from ..timeutil import naive_utcnow, today_msk
from .analytics import compute_bases_from_daily, daily_totals, load_mart_rows, sum_daily
from .comparison import (
    ResolvedBase,
    ResolvedPeriod,
    format_period_label,
    is_significant,
    resolve_bases,
    resolve_period,
    values_from_totals,
)
from .formatting import format_metric_value, format_pct_change
from .metrics import METRICS, WEEKLY_METRICS

SECURITY_SENSITIVE_DOWN = {"visits", "goal_visits", "goal_visitors", "cpa", "roas", "revenue", "clicks"}
GROUP_TITLES = (
    ("Расход и трафик", ("cost", "impressions", "clicks", "ctr", "cpc")),
    ("Поведение на сайте", ("visits", "bounce_rate", "depth", "avg_visit_duration")),
    ("Конверсии и окупаемость", ("goal_visitors", "goal_visits", "cr", "cpa", "revenue", "roas")),
)


def _short_base_label(base: ResolvedBase) -> str:
    if base.key == "previous_week":
        return "к прошлой неделе"
    if base.key == "previous_month_avg":
        month = base.month_label.lower() if base.month_label else "предыдущему месяцу"
        return f"к среднему за {month}"
    if base.key == "previous_equal":
        return "к предыдущему равному периоду"
    return f"к базе «{base.label}»"


def _severity_for(metric_key: str, direction: str) -> str:
    metric = METRICS[metric_key]
    if metric.higher_is_better is None:
        return "warning"
    is_up = direction == "up"
    good = (metric.higher_is_better and is_up) or ((not metric.higher_is_better) and not is_up)
    if good:
        return "positive"
    return "critical" if metric_key in SECURITY_SENSITIVE_DOWN else "warning"


def _seg(text: str, emphasis: str | None = None) -> dict[str, Any]:
    return {"text": text, "emphasis": emphasis}


def _normalize_segments(segments: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for seg in segments:
        if not seg["text"]:
            continue
        if out and out[-1]["emphasis"] == seg["emphasis"]:
            out[-1] = {"text": out[-1]["text"] + seg["text"], "emphasis": seg["emphasis"]}
        else:
            out.append(seg)
    return out


def _change_phrase(base: ResolvedBase, delta: dict[str, Any], base_value: float | None, metric_key: str) -> str:
    pct = delta.get("change_pct")
    if pct is not None:
        return f"{format_pct_change(pct)} {_short_base_label(base)} (база {format_metric_value(metric_key, base_value)})"
    if delta.get("base_zero"):
        return f"база нулевая, изменение {format_metric_value(metric_key, delta.get('change_abs'))}"
    if delta.get("base_negative"):
        return f"отрицательная база, изменение {format_metric_value(metric_key, delta.get('change_abs'))}"
    return f"нет данных для сравнения ({_short_base_label(base)})"


def _build_scope(
    *,
    scope_label: str,
    current_rows: list[MartCampaignDaily],
    base_rows: list[tuple[ResolvedBase, list[MartCampaignDaily]]],
    keys: tuple[str, ...],
    config: dict[str, Any],
) -> dict[str, Any]:
    current_daily = daily_totals(current_rows)
    current_totals = sum_daily(current_daily)
    current_values = values_from_totals(current_totals, keys)
    base_daily_map = [(base, daily_totals(rows)) for base, rows in base_rows]
    base_results = compute_bases_from_daily(current_values, base_daily_map, keys)
    base_values = {item["base"]["key"]: item["values"] for item in base_results}

    significant_by_base: dict[tuple[str, str], bool] = {}
    significant_metrics: list[str] = []
    for key in keys:
        any_sig = False
        for item in base_results:
            base_key = item["base"]["key"]
            sig = is_significant(key, item["deltas"][key], item["values"], config)
            significant_by_base[(key, base_key)] = sig
            any_sig = any_sig or sig
        if any_sig:
            significant_metrics.append(key)
    return {
        "scope_label": scope_label,
        "current_values": current_values,
        "base_results": base_results,
        "base_values": base_values,
        "significant_by_base": significant_by_base,
        "significant_metrics": significant_metrics,
    }


def _metric_sentence(
    metric_key: str,
    scope: dict[str, Any],
    bases: list[ResolvedBase],
) -> list[dict[str, Any]]:
    current_value = scope["current_values"].get(metric_key)
    segs: list[dict[str, Any]] = [
        _seg(f"{METRICS[metric_key].label} — "),
        _seg(format_metric_value(metric_key, current_value), "strong"),
    ]
    parts: list[dict[str, Any]] = []
    for item in scope["base_results"]:
        base = next(b for b in bases if b.key == item["base"]["key"])
        delta = item["deltas"][metric_key]
        sig = scope["significant_by_base"].get((metric_key, base.key), False)
        emphasis = None
        if sig and delta.get("direction") not in ("flat", "none"):
            emphasis = _severity_for(metric_key, delta["direction"])
        phrase = _change_phrase(base, delta, delta.get("base"), metric_key)
        parts.append(_seg(phrase, emphasis))
    for idx, part in enumerate(parts):
        segs.append(_seg("; " if idx == 0 else ", "))
        segs.append(part)
    segs.append(_seg("."))
    return segs


def compute_weekly_summary(
    session: Session,
    account_id: int,
    today: date | None = None,
    model: str = "last",
    rules_config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    today = today or today_msk()
    config = rules_config or get_rules_config()
    account = session.get(AdAccount, account_id)
    if account is None:
        raise ValueError("Аккаунт не найден")
    period = resolve_period(today, "week")
    bases = resolve_bases(today, period, "default")
    base1, base2 = bases[0], bases[1]

    current_rows = load_mart_rows(session, account_id, period.start, period.end, model)
    b1_rows = load_mart_rows(session, account_id, base1.start, base1.end, model)
    b2_rows = load_mart_rows(session, account_id, base2.start, base2.end, model)

    keys = WEEKLY_METRICS
    account_scope = _build_scope(
        scope_label="account",
        current_rows=current_rows,
        base_rows=[(base1, b1_rows), (base2, b2_rows)],
        keys=keys,
        config=config,
    )

    campaigns_names = {
        ext: name
        for ext, name in session.execute(
            select(Campaign.external_id, Campaign.name).where(Campaign.account_id == account_id)
        ).all()
    }
    for rows in (current_rows, b1_rows, b2_rows):
        for row in rows:
            if row.campaign_ext and row.campaign_name and row.campaign_ext not in campaigns_names:
                campaigns_names[row.campaign_ext] = row.campaign_name
    campaign_exts = sorted(
        {r.campaign_ext for r in current_rows} | {r.campaign_ext for r in b1_rows} | {r.campaign_ext for r in b2_rows}
    )
    campaign_payloads: list[dict[str, Any]] = []
    for camp in campaign_exts:
        scope = _build_scope(
            scope_label=f"campaign:{camp}",
            current_rows=[r for r in current_rows if r.campaign_ext == camp],
            base_rows=[
                (base1, [r for r in b1_rows if r.campaign_ext == camp]),
                (base2, [r for r in b2_rows if r.campaign_ext == camp]),
            ],
            keys=keys,
            config=config,
        )
        campaign_payloads.append(
            {
                "campaign_ext": camp,
                "campaign_name": campaigns_names.get(camp, camp),
                "scope": scope,
            }
        )

    # --- deviations & attention -------------------------------------------------
    deviations: list[dict[str, Any]] = []
    attention: list[dict[str, Any]] = []

    def collect_deviations(scope: dict[str, Any], scope_type: str, camp_ext: str, camp_name: str) -> None:
        for metric_key in scope["significant_metrics"]:
            metric = METRICS[metric_key]
            primary_base_key = None
            for item in scope["base_results"]:
                base = next(b for b in bases if b.key == item["base"]["key"])
                if not scope["significant_by_base"].get((metric_key, base.key)):
                    continue
                delta = item["deltas"][metric_key]
                if delta.get("direction") in ("flat", "none"):
                    continue
                if primary_base_key is None:
                    primary_base_key = base.key
                severity = _severity_for(metric_key, delta["direction"])
                deviations.append(
                    {
                        "scope": scope_type,
                        "campaign_ext": camp_ext,
                        "campaign_name": camp_name,
                        "metric": metric_key,
                        "label": metric.label,
                        "base_key": base.key,
                        "base_label": base.label,
                        "base_value": delta.get("base"),
                        "current_value": delta.get("current"),
                        "change_abs": delta.get("change_abs"),
                        "change_pct": delta.get("change_pct"),
                        "direction": delta["direction"],
                        "severity": severity,
                        "unit": metric.unit,
                    }
                )
            if primary_base_key is not None:
                item = next(i for i in scope["base_results"] if i["base"]["key"] == primary_base_key)
                delta = item["deltas"][metric_key]
                severity = _severity_for(metric_key, delta["direction"])
                base = next(b for b in bases if b.key == primary_base_key)
                entity = "Аккаунт" if scope_type == "account" else f"Кампания «{camp_name}»"
                attention.append(
                    {
                        "id": f"{scope_type}:{camp_ext or 'account'}:{metric_key}",
                        "scope": scope_type,
                        "campaign_ext": camp_ext,
                        "campaign_name": camp_name,
                        "metric": metric_key,
                        "label": metric.label,
                        "severity": severity,
                        "direction": delta["direction"],
                        "base_key": primary_base_key,
                        "base_label": base.label,
                        "change_pct": delta.get("change_pct"),
                        "current_value": delta.get("current"),
                        "base_value": delta.get("base"),
                        "value_text": format_metric_value(metric_key, delta.get("current")),
                        "base_text": format_metric_value(metric_key, delta.get("base")),
                        "summary": (
                            f"{metric.label}: {format_metric_value(metric_key, delta.get('current'))} "
                            f"({format_pct_change(delta.get('change_pct'))} {_short_base_label(base)}, "
                            f"было {format_metric_value(metric_key, delta.get('base'))})"
                        ),
                        "entity": entity,
                    }
                )

    collect_deviations(account_scope, "account", "", account.name)
    for item in campaign_payloads:
        collect_deviations(item["scope"], "campaign", item["campaign_ext"], item["campaign_name"])
    sev_order = {"critical": 0, "warning": 1, "positive": 2}
    attention.sort(
        key=lambda a: (
            sev_order.get(a["severity"], 9),
            0 if a["scope"] == "account" else 1,
            -abs(float(a.get("change_pct") or 0.0)),
            a["label"],
        )
    )
    attention_total = len(attention)
    max_attention = 10
    attention = attention[:max_attention]

    # --- paragraphs --------------------------------------------------------------
    paragraphs: list[dict[str, Any]] = []

    intro_text = f"Период: {format_period_label(period.start, period.end)} (сегодняшний день не учитывается)."
    if period.is_last_completed_week:
        intro_text += " Сегодня понедельник, поэтому анализируется последняя завершённая неделя."
    from .comparison import MONTHS_NOM

    intro_text += (
        f" Сравнение: предыдущая неделя ({format_period_label(base1.start, base1.end)}) "
        f"и среднее за {MONTHS_NOM[base2.start.month - 1].lower()} {base2.start.year} в пересчёте на {base2.days} дн."
    )
    paragraphs.append({"kind": "intro", "segments": _normalize_segments([_seg(intro_text)])})

    for group_title, group_keys in GROUP_TITLES:
        group_segs: list[dict[str, Any]] = [_seg(f"{group_title}. ", "strong")]
        any_metric = False
        for metric_key in group_keys:
            current_value = account_scope["current_values"].get(metric_key)
            has_base = any(
                item["values"].get(metric_key) is not None for item in account_scope["base_results"]
            )
            if current_value is None and not has_base:
                continue
            if not any_metric:
                any_metric = True
            else:
                group_segs.append(_seg(" "))
            group_segs.extend(_metric_sentence(metric_key, account_scope, bases))
        if any_metric:
            paragraphs.append({"kind": "overview", "segments": _normalize_segments(group_segs)})

    campaigns_with_deviation: list[dict[str, Any]] = []
    for item in campaign_payloads:
        scope = item["scope"]
        significant_keys = [
            key for key in scope["significant_metrics"] if any(
                scope["significant_by_base"].get((key, base.key)) for base in bases
            )
        ]
        if not significant_keys:
            continue
        segments: list[dict[str, Any]] = [_seg("Кампания «", None), _seg(item["campaign_name"], "strong"), _seg("». ")]
        for idx, metric_key in enumerate(significant_keys):
            if idx > 0:
                segments.append(_seg(" "))
            current_value = scope["current_values"].get(metric_key)
            segments.append(_seg(f"{METRICS[metric_key].label}: "))
            segments.append(_seg(format_metric_value(metric_key, current_value), "strong"))
            segments.append(_seg(" — "))
            for b_idx, item_base in enumerate(scope["base_results"]):
                base = next(b for b in bases if b.key == item_base["base"]["key"])
                delta = item_base["deltas"][metric_key]
                sig = scope["significant_by_base"].get((metric_key, base.key), False)
                emphasis = _severity_for(metric_key, delta["direction"]) if (sig and delta.get("direction") not in ("flat", "none")) else None
                if b_idx > 0:
                    segments.append(_seg(", "))
                segments.append(_seg(_change_phrase(base, delta, delta.get("base"), metric_key), emphasis))
            segments.append(_seg("."))
        paragraphs.append(
            {
                "kind": "campaign",
                "campaign_ext": item["campaign_ext"],
                "campaign_name": item["campaign_name"],
                "segments": _normalize_segments(segments),
            }
        )
        campaigns_with_deviation.append(
            {
                "campaign_ext": item["campaign_ext"],
                "campaign_name": item["campaign_name"],
                "significant_metrics": significant_keys,
            }
        )
    if not campaigns_with_deviation:
        paragraphs.append(
            {
                "kind": "campaign",
                "segments": _normalize_segments([_seg("По кампаниям значимых отклонений не выявлено.")]),
            }
        )

    all_paragraphs = [
        {"segments": p["segments"]}
        for p in paragraphs
    ]

    # Plain text representation (attention block first).
    text_lines: list[str] = []
    if attention:
        text_lines.append("Требует внимания:")
        for att in attention:
            text_lines.append(f"— {att['entity']}: {att['summary']}")
        text_lines.append("")
    for p in all_paragraphs:
        text_lines.append("".join(seg["text"] for seg in p["segments"]))
    text = "\n".join(text_lines).strip()

    meta = {
        "period": {
            "start": period.start.isoformat(),
            "end": period.end.isoformat(),
            "label": period.label,
            "preset": "week",
            "is_last_completed_week": period.is_last_completed_week,
            "days": period.days,
        },
        "bases": [
            {
                "key": b.key,
                "label": b.label,
                "short_label": _short_base_label(b),
                "kind": b.kind,
                "start": b.start.isoformat(),
                "end": b.end.isoformat(),
                "days": b.days,
                "month_label": b.month_label,
            }
            for b in bases
        ],
        "model": model,
        "model_label": ATTRIBUTION_MODEL_LABELS.get(model, model),
        "attention_total": attention_total,
        "attention_limit": max_attention,
    }

    return {
        "meta": meta,
        "attention": attention,
        "paragraphs": all_paragraphs,
        "campaigns": campaigns_with_deviation,
        "deviations": deviations,
        "text": text,
    }


def summary_key_for(account_id: int, model: str, period: ResolvedPeriod) -> str:
    return f"{account_id}:{model}:{period.start.isoformat()}:{period.end.isoformat()}"


def generate_weekly_summary(
    session: Session,
    account_id: int,
    today: date | None = None,
    model: str = "last",
    rules_config: dict[str, Any] | None = None,
) -> WeeklySummary:
    today = today or today_msk()
    payload = compute_weekly_summary(session, account_id, today=today, model=model, rules_config=rules_config)
    period_meta = payload["meta"]["period"]
    base1 = payload["meta"]["bases"][0]
    base2 = payload["meta"]["bases"][1]
    key = f"{account_id}:{model}:{period_meta['start']}:{period_meta['end']}"
    now = naive_utcnow()

    others = session.scalars(
        select(WeeklySummary).where(WeeklySummary.account_id == account_id, WeeklySummary.attribution_model == model)
    ).all()
    for other in others:
        if other.summary_key != key and other.is_current:
            other.is_current = False

    item = session.scalars(select(WeeklySummary).where(WeeklySummary.summary_key == key)).first()
    if item is None:
        item = WeeklySummary(summary_key=key, account_id=account_id, attribution_model=model)
        session.add(item)
    item.week_start = date.fromisoformat(period_meta["start"])
    item.week_end = date.fromisoformat(period_meta["end"])
    item.base1_start = date.fromisoformat(base1["start"])
    item.base1_end = date.fromisoformat(base1["end"])
    item.base2_month = base2["start"][:7]
    item.base2_days = int(base2["days"])
    item.meta = payload["meta"]
    item.attention = payload["attention"]
    item.paragraphs = payload["paragraphs"]
    item.campaigns = payload["campaigns"]
    item.deviations = payload["deviations"]
    item.text = payload["text"]
    item.generated_at = now
    item.is_current = True
    session.flush()
    return item


def weekly_summary_to_dict(item: WeeklySummary) -> dict[str, Any]:
    return {
        "id": item.id,
        "account_id": item.account_id,
        "model": item.attribution_model,
        "period": {
            "start": item.week_start.isoformat(),
            "end": item.week_end.isoformat(),
            "label": item.meta.get("period", {}).get("label", ""),
            "is_last_completed_week": item.meta.get("period", {}).get("is_last_completed_week", False),
            "days": item.meta.get("period", {}).get("days"),
        },
        "bases": item.meta.get("bases", []),
        "attention": item.attention,
        "paragraphs": item.paragraphs,
        "campaigns": item.campaigns,
        "deviations": item.deviations,
        "text": item.text,
        "generated_at": item.generated_at.isoformat() if item.generated_at else None,
    }


def get_or_generate_weekly_summary(
    session: Session,
    account_id: int,
    today: date | None = None,
    model: str = "last",
) -> WeeklySummary:
    today = today or today_msk()
    period = resolve_period(today, "week")
    key = summary_key_for(account_id, model, period)
    item = session.scalars(select(WeeklySummary).where(WeeklySummary.summary_key == key)).first()
    if item is not None:
        return item
    item = generate_weekly_summary(session, account_id, today=today, model=model)
    session.commit()
    return item
