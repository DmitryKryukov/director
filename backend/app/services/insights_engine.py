"""Deterministic insights engine (T-017).

Rules and thresholds live in app/config/rules.json (override path via RULES_CONFIG_PATH).
No LLM is used: every insight is produced by a rule with explicit thresholds,
has supporting numbers, a Russian explanation and a short recommendation.

Insights are deduplicated by dedup_key and stored with history snapshots.
Re-running recomputation deactivates stale insights and does not create duplicates.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import AdAccount, Insight, InsightHistory, MartCampaignDaily
from ..rules import get_rules_config
from ..timeutil import naive_utcnow, today_msk
from .analytics import daily_totals, load_mart_rows, sum_daily
from .comparison import (
    ResolvedPeriod,
    build_deltas,
    format_period_label,
    resolve_bases,
    resolve_period,
    values_from_totals,
)
from .formatting import format_metric_value, format_pct_change
from .metrics import METRICS

SEVERITY_ORDER = {"critical": 0, "warning": 1, "positive": 2}

SUPPORTING_METRICS: dict[str, tuple[str, ...]] = {
    "cost": ("clicks", "impressions", "goal_visits"),
    "cpc": ("clicks", "cost", "impressions"),
    "clicks": ("impressions", "ctr", "cost"),
    "ctr": ("clicks", "impressions", "cost"),
    "impressions": ("clicks", "ctr", "cost"),
    "cpa": ("goal_visits", "goal_visitors", "cost", "revenue"),
    "cr": ("goal_visits", "visits", "cost"),
    "goal_visits": ("goal_visitors", "cr", "cpa", "cost"),
    "goal_visitors": ("goal_visits", "cr", "cpa", "cost"),
    "revenue": ("roas", "goal_order" if False else "goal_visits", "cost"),
    "roas": ("revenue", "cost", "goal_visits"),
    "visits": ("clicks", "bounce_rate", "cr"),
    "bounce_rate": ("visits", "depth", "avg_visit_duration"),
    "depth": ("visits", "pageviews", "avg_visit_duration"),
    "avg_visit_duration": ("visits", "depth", "bounce_rate"),
}


def _values(rows: list[MartCampaignDaily]) -> tuple[dict[str, float], dict[str, float | None]]:
    totals = sum_daily(daily_totals(rows))
    values = values_from_totals(totals, tuple(METRICS.keys()))
    return totals, values


def _template_context(
    entity: str,
    period_label: str,
    base_period_label: str,
    current_values: dict[str, float | None],
    base_values: dict[str, float | None],
    pct: float | None,
) -> dict[str, str]:
    ctx: dict[str, str] = {
        "entity": entity,
        "period": period_label,
        "base_period": base_period_label,
        "metric": "",
        "metric_label": "",
        "pct": (format_pct_change(abs(pct), signed=False).rstrip("%") if pct is not None else "—"),
    }
    for key in METRICS:
        ctx[key] = format_metric_value(key, current_values.get(key))
        ctx[f"{key}_base"] = format_metric_value(key, base_values.get(key))
    return ctx


def _confirmation_metrics(
    metric_key: str,
    current_values: dict[str, float | None],
    base_values: dict[str, float | None],
    deltas: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    keys = [metric_key]
    for extra in SUPPORTING_METRICS.get(metric_key, ("cost", "clicks", "goal_visits")):
        if extra not in keys and extra in METRICS:
            keys.append(extra)
    entries: list[dict[str, Any]] = []
    for key in keys:
        current = current_values.get(key)
        base = base_values.get(key)
        if current is None and base is None:
            continue
        metric = METRICS[key]
        entries.append(
            {
                "key": key,
                "label": metric.label,
                "value": current,
                "base_value": base,
                "change_abs": deltas.get(key, {}).get("change_abs"),
                "change_pct": deltas.get(key, {}).get("change_pct"),
                "unit": metric.unit,
                "formatted": format_metric_value(key, current),
                "formatted_base": format_metric_value(key, base),
                "formatted_change": format_pct_change(deltas.get(key, {}).get("change_pct")),
            }
        )
        if key == metric_key:
            continue
        if len(entries) >= 4:
            break
    return entries


def evaluate_rules_for_scope(
    *,
    config: dict[str, Any],
    current_values: dict[str, float | None],
    base_values: dict[str, float | None],
    deltas: dict[str, dict[str, Any]],
    entity_type: str,
    entity_ref: str,
    entity_name: str,
    period: ResolvedPeriod,
    base_key: str,
    base_start: date,
    base_end: date,
) -> list[dict[str, Any]]:
    """Pure rule evaluation for one scope (account or campaign)."""
    rules = config.get("insights", {}).get("rules", [])
    period_label = format_period_label(period.start, period.end)
    base_period_label = format_period_label(base_start, base_end)
    entity = f"Аккаунт «{entity_name}»" if entity_type == "account" else f"Кампания «{entity_name}»"
    outputs: list[dict[str, Any]] = []
    for rule in rules:
        if not rule.get("enabled", True):
            continue
        if entity_type not in rule.get("scope", ["account", "campaign"]):
            continue
        code = rule["code"]
        special = rule.get("special")
        matched = False
        metric_key = rule.get("metric", "")
        pct: float | None = None
        if special == "zero_conversions":
            cost = current_values.get("cost") or 0.0
            goal_visits = current_values.get("goal_visits") or 0.0
            clicks = current_values.get("clicks") or 0.0
            min_spend = float(rule.get("min_spend", 3000))
            if cost >= min_spend and goal_visits <= 0.0 and clicks > 0:
                matched = True
        else:
            delta = deltas.get(metric_key)
            if delta is None:
                continue
            pct = delta.get("change_pct")
            if pct is None:
                continue
            direction = rule.get("direction", "up")
            if direction == "up" and pct <= 0:
                continue
            if direction == "down" and pct >= 0:
                continue
            threshold = float(rule.get("threshold_pct", 20))
            if abs(pct) < threshold:
                continue
            min_base = rule.get("min_base", {})
            ok = True
            for volume_metric, minimum in min_base.items():
                bv = base_values.get(volume_metric)
                if bv is None or float(bv) < float(minimum):
                    ok = False
                    break
            matched = ok
        if not matched:
            continue
        ctx = _template_context(entity, period_label, base_period_label, current_values, base_values, pct)
        if metric_key in METRICS:
            ctx["metric"] = metric_key
            ctx["metric_label"] = METRICS[metric_key].label
        title = str(rule.get("title", code)).format(**ctx)
        explanation = str(rule.get("explanation", "")).format(**ctx)
        recommendation = str(rule.get("recommendation", "")).format(**ctx)
        metrics_payload = (
            _confirmation_metrics(metric_key, current_values, base_values, deltas)
            if metric_key in METRICS
            else [
                {
                    "key": k,
                    "label": METRICS[k].label,
                    "value": current_values.get(k),
                    "base_value": base_values.get(k),
                    "formatted": format_metric_value(k, current_values.get(k)),
                    "formatted_base": format_metric_value(k, base_values.get(k)),
                    "unit": METRICS[k].unit,
                }
                for k in ("cost", "clicks", "goal_visits", "visit")
                if k in METRICS
            ]
        )
        dedup_key = (
            f"{code}:{entity_type}:{entity_ref or 'account'}:{period.start.isoformat()}:"
            f"{period.end.isoformat()}:{base_key}"
        )
        outputs.append(
            {
                "rule_code": code,
                "severity": rule.get("severity", "warning"),
                "entity_type": entity_type,
                "entity_ref": entity_ref,
                "entity_name": entity_name,
                "period_start": period.start,
                "period_end": period.end,
                "base_key": base_key,
                "base_start": base_start,
                "base_end": base_end,
                "title": title,
                "explanation": explanation,
                "metrics": metrics_payload,
                "recommendation": recommendation,
                "dedup_key": dedup_key,
            }
        )
    return outputs


def compute_insights(
    session: Session,
    account_id: int,
    today: date | None = None,
    rules_config: dict[str, Any] | None = None,
    model: str = "last",
    period: ResolvedPeriod | None = None,
) -> list[dict[str, Any]]:
    """Compute insight payloads without persisting (pure evaluation over the mart)."""
    today = today or today_msk()
    config = rules_config or get_rules_config()
    period = period or resolve_period(today, "week")
    base_preset = config.get("insights", {}).get("period_base", "previous_week")
    base = resolve_bases(today, period, base_preset)[0]
    account = session.get(AdAccount, account_id)
    if account is None:
        return []

    current_rows = load_mart_rows(session, account_id, period.start, period.end, model)
    base_rows = load_mart_rows(session, account_id, base.start, base.end, model)

    def evaluate_scope(
        entity_type: str,
        entity_ref: str,
        entity_name: str,
        c_rows: list[MartCampaignDaily],
        b_rows: list[MartCampaignDaily],
    ) -> list[dict[str, Any]]:
        _, c_values = _values(c_rows)
        _, b_values = _values(b_rows)
        deltas = build_deltas(c_values, b_values, tuple(METRICS.keys()))
        return evaluate_rules_for_scope(
            config=config,
            current_values=c_values,
            base_values=b_values,
            deltas=deltas,
            entity_type=entity_type,
            entity_ref=entity_ref,
            entity_name=entity_name,
            period=period,
            base_key=base.key,
            base_start=base.start,
            base_end=base.end,
        )

    results = evaluate_scope("account", "", account.name, current_rows, base_rows)
    campaigns: list[str] = sorted({row.campaign_ext for row in current_rows} | {row.campaign_ext for row in base_rows})
    names = {row.campaign_ext: row.campaign_name for row in list(base_rows) + list(current_rows)}
    for camp in campaigns:
        c_rows = [r for r in current_rows if r.campaign_ext == camp]
        b_rows = [r for r in base_rows if r.campaign_ext == camp]
        results.extend(evaluate_scope("campaign", camp, names.get(camp, camp), c_rows, b_rows))
    return results


def run_insights(
    session: Session,
    account_id: int,
    today: date | None = None,
    rules_config: dict[str, Any] | None = None,
    model: str = "last",
    period: ResolvedPeriod | None = None,
) -> list[Insight]:
    """Compute and persist insights idempotently, keeping history snapshots."""
    payloads = compute_insights(session, account_id, today=today, rules_config=rules_config, model=model, period=period)
    now = naive_utcnow()
    existing = {
        item.dedup_key: item
        for item in session.scalars(select(Insight).where(Insight.account_id == account_id))
    }
    new_keys = {p["dedup_key"] for p in payloads}
    active_insights: list[Insight] = []
    for payload in payloads:
        snapshot = {
            **payload,
            "period_start": payload["period_start"].isoformat(),
            "period_end": payload["period_end"].isoformat(),
            "base_start": payload["base_start"].isoformat() if payload["base_start"] else None,
            "base_end": payload["base_end"].isoformat() if payload["base_end"] else None,
        }
        item = existing.get(payload["dedup_key"])
        if item is None:
            item = Insight(
                account_id=account_id,
                **payload,
                is_active=True,
                times_seen=1,
                first_detected_at=now,
                last_detected_at=now,
            )
            session.add(item)
            session.flush()
            session.add(InsightHistory(insight_id=item.id, dedup_key=item.dedup_key, payload=snapshot, generated_at=now))
        else:
            changed = (
                item.title != payload["title"]
                or item.explanation != payload["explanation"]
                or item.metrics != payload["metrics"]
                or item.severity != payload["severity"]
            )
            was_active = item.is_active
            for field_name, value in payload.items():
                setattr(item, field_name, value)
            item.is_active = True
            item.times_seen = (item.times_seen + 1) if was_active else (item.times_seen + 1)
            item.last_detected_at = now
            if changed or not was_active:
                session.add(InsightHistory(insight_id=item.id, dedup_key=item.dedup_key, payload=snapshot, generated_at=now))
        active_insights.append(item)

    for key, item in existing.items():
        if key not in new_keys and item.is_active:
            item.is_active = False
            item.updated_at = now

    session.flush()
    active_insights.sort(
        key=lambda i: (
            SEVERITY_ORDER.get(i.severity, 9),
            0 if i.entity_type == "account" else 1,
            i.entity_name,
            i.rule_code,
        )
    )
    return active_insights
