"""High-level queries over the marts used by dashboard, reports and API."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Ad, AdAccount, AdGroup, Campaign, DirectStatDaily, MartCampaignDaily, MetricaCounter
from .comparison import (
    ResolvedBase,
    ResolvedPeriod,
    build_deltas,
    month_average_values,
    values_from_totals,
)
from .metrics import add_raw, derive, empty_totals

RAW_FIELDS = (
    "impressions",
    "clicks",
    "cost",
    "visits",
    "visitors",
    "pageviews",
    "bounce_rate",
    "avg_visit_duration",
    "goal_visits",
    "goal_visitors",
    "revenue",
)


def row_to_raw(row: MartCampaignDaily) -> dict[str, float]:
    return {
        "impressions": row.impressions,
        "clicks": row.clicks,
        "cost": row.cost,
        "visits": row.visits,
        "visitors": row.visitors,
        "pageviews": row.pageviews,
        "bounce_rate": row.bounce_rate,
        "avg_visit_duration": row.avg_visit_duration,
        "goal_visits": row.goal_visits,
        "goal_visitors": row.goal_visitors,
        "revenue": row.revenue,
    }


def load_mart_rows(
    session: Session,
    account_id: int,
    start: date,
    end: date,
    model: str,
    campaign_ext: str | None = None,
) -> list[MartCampaignDaily]:
    stmt = select(MartCampaignDaily).where(
        MartCampaignDaily.account_id == account_id,
        MartCampaignDaily.stat_date >= start,
        MartCampaignDaily.stat_date <= end,
        MartCampaignDaily.attribution_model == model,
    )
    if campaign_ext:
        stmt = stmt.where(MartCampaignDaily.campaign_ext == campaign_ext)
    return list(session.scalars(stmt))


def daily_totals(rows: Iterable[MartCampaignDaily]) -> dict[date, dict[str, float]]:
    daily: dict[date, dict[str, float]] = {}
    for row in rows:
        totals = daily.get(row.stat_date)
        if totals is None:
            totals = empty_totals()
            daily[row.stat_date] = totals
        add_raw(totals, row_to_raw(row))
    return daily


def sum_daily(daily: dict[date, dict[str, float]]) -> dict[str, float]:
    totals = empty_totals()
    for day_totals in daily.values():
        for key in totals:
            totals[key] += float(day_totals.get(key) or 0.0)
    return totals


def compute_bases_from_daily(
    current_values: dict[str, float | None],
    base_daily_map: list[tuple[ResolvedBase, dict[date, dict[str, float]]]],
    keys: list[str] | tuple[str, ...],
) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for base, daily in base_daily_map:
        if base.kind == "month_avg":
            base_values = month_average_values(daily, base.start, base.end, base.days, keys)
        else:
            base_values = values_from_totals(sum_daily(daily), keys)
        results.append(
            {
                "base": base.to_dict(),
                "values": base_values,
                "deltas": build_deltas(current_values, base_values, keys),
            }
        )
    return results


def scope_comparison(
    session: Session,
    account_id: int,
    period: ResolvedPeriod,
    bases: list[ResolvedBase],
    model: str,
    keys: list[str] | tuple[str, ...],
    campaign_ext: str | None = None,
) -> dict[str, Any]:
    """Compute current values and base comparisons for one scope (account or campaign)."""
    current_rows = load_mart_rows(session, account_id, period.start, period.end, model, campaign_ext)
    current_daily = daily_totals(current_rows)
    current_totals = sum_daily(current_daily)
    current_values = values_from_totals(current_totals, keys)
    base_daily_map: list[tuple[ResolvedBase, dict[date, dict[str, float]]]] = []
    for base in bases:
        rows = load_mart_rows(session, account_id, base.start, base.end, model, campaign_ext)
        base_daily_map.append((base, daily_totals(rows)))
    base_results = compute_bases_from_daily(current_values, base_daily_map, keys)
    return {
        "current": {"totals": current_totals, "values": current_values},
        "bases": base_results,
    }


def build_scope_bundle(
    rows_current: list[MartCampaignDaily],
    rows_per_base: list[tuple[ResolvedBase, list[MartCampaignDaily]]],
    keys: list[str] | tuple[str, ...],
) -> dict[str, Any]:
    """Pure helper: build comparison for a set of rows already loaded from DB."""
    current_daily = daily_totals(rows_current)
    current_totals = sum_daily(current_daily)
    current_values = values_from_totals(current_totals, keys)
    base_daily_map = [(base, daily_totals(rows)) for base, rows in rows_per_base]
    base_results = compute_bases_from_daily(current_values, base_daily_map, keys)
    return {
        "current": {"totals": current_totals, "values": current_values},
        "bases": base_results,
    }


def compact_deltas(scope: dict[str, Any], keys: list[str] | tuple[str, ...]) -> dict[str, Any]:
    """Serialize scope comparison: values plus deltas per base."""
    bases = scope["bases"]
    out_bases = []
    for item in bases:
        out_bases.append(
            {
                "key": item["base"]["key"],
                "label": item["base"]["label"],
                "start": item["base"]["start"],
                "end": item["base"]["end"],
                "days": item["base"]["days"],
                "values": item["values"],
                "deltas": item["deltas"],
            }
        )
    return {"current": scope["current"]["values"], "bases": out_bases}


def get_accounts(session: Session) -> list[AdAccount]:
    return list(session.scalars(select(AdAccount).order_by(AdAccount.id)))


def get_account_or_none(session: Session, account_id: int | None) -> AdAccount | None:
    if account_id is None:
        return session.scalars(select(AdAccount).order_by(AdAccount.id)).first()
    return session.get(AdAccount, account_id)


def get_linked_counter(session: Session, account_id: int) -> MetricaCounter | None:
    return session.scalars(select(MetricaCounter).where(MetricaCounter.linked_ad_account_id == account_id)).first()


def get_campaign_names(session: Session, account_id: int) -> dict[str, str]:
    rows = session.execute(select(Campaign.external_id, Campaign.name).where(Campaign.account_id == account_id)).all()
    return {ext: name for ext, name in rows}


# ---------------------------------------------------------------------------
# Campaign detail (Direct-only breakdown to groups and ads)
# ---------------------------------------------------------------------------

DETAIL_METRIC_KEYS = ("impressions", "clicks", "ctr", "cpc", "cost")


def _detail_totals(
    session: Session, account_id: int, campaign_ext: str, start: date, end: date
) -> dict[tuple[str, str], dict[str, float]]:
    """Return {(level, item_ext): {impressions, clicks, cost}} for groups and ads."""
    stmt = select(DirectStatDaily).where(
        DirectStatDaily.account_id == account_id,
        DirectStatDaily.campaign_ext == campaign_ext,
        DirectStatDaily.stat_date >= start,
        DirectStatDaily.stat_date <= end,
        DirectStatDaily.level.in_(("group", "ad")),
    )
    result: dict[tuple[str, str], dict[str, float]] = {}
    for row in session.scalars(stmt):
        key = (row.level, row.group_ext if row.level == "group" else row.ad_ext)
        bucket = result.setdefault(key, {"impressions": 0.0, "clicks": 0.0, "cost": 0.0})
        bucket["impressions"] += row.impressions
        bucket["clicks"] += row.clicks
        bucket["cost"] += row.cost
    return result


def _detail_derived(raw: dict[str, float] | None) -> dict[str, float | None]:
    totals = empty_totals()
    if raw:
        add_raw(totals, raw)
    derived = derive(totals)
    return {key: derived.get(key) for key in DETAIL_METRIC_KEYS}


def campaign_detail(
    session: Session,
    account_id: int,
    campaign_ext: str,
    period: ResolvedPeriod,
    bases: list[ResolvedBase],
) -> dict[str, Any]:
    """Groups and ads with Direct metrics for a campaign (Metrica has no group/ad split)."""
    campaign = session.scalars(
        select(Campaign).where(Campaign.account_id == account_id, Campaign.external_id == campaign_ext)
    ).first()
    groups = list(
        session.scalars(
            select(AdGroup)
            .join(Campaign, AdGroup.campaign_id == Campaign.id)
            .where(Campaign.account_id == account_id, Campaign.external_id == campaign_ext)
            .order_by(AdGroup.id)
        )
    )
    ads_by_group: dict[int, list[Ad]] = {}
    for group in groups:
        ads_by_group[group.id] = list(session.scalars(select(Ad).where(Ad.group_id == group.id).order_by(Ad.id)))

    current = _detail_totals(session, account_id, campaign_ext, period.start, period.end)
    base_maps: list[tuple[ResolvedBase, dict[tuple[str, str], dict[str, float]]]] = []
    for base in bases:
        base_maps.append((base, _detail_totals(session, account_id, campaign_ext, base.start, base.end)))

    def item_payload(level: str, ext: str, name: str) -> dict[str, Any]:
        raw = current.get((level, ext))
        values = _detail_derived(raw)
        base_items = []
        for base, mapping in base_maps:
            base_values = _detail_derived(mapping.get((level, ext)))
            base_items.append(
                {
                    "key": base.key,
                    "label": base.label,
                    "values": base_values,
                    "deltas": build_deltas(values, base_values, DETAIL_METRIC_KEYS),
                }
            )
        return {
            "ext": ext,
            "name": name,
            "level": level,
            "values": values,
            "bases": base_items,
        }

    group_payloads = []
    for group in groups:
        gp = item_payload("group", group.external_id, group.name)
        gp["ads"] = [
            item_payload("ad", ad.external_id, ad.name) for ad in ads_by_group.get(group.id, [])
        ]
        group_payloads.append(gp)

    return {
        "campaign_ext": campaign_ext,
        "campaign_name": campaign.name if campaign else campaign_ext,
        "metrics": list(DETAIL_METRIC_KEYS),
        "groups": group_payloads,
        "note": "Детализация до групп и объявлений доступна по данным Директа: Метрика собирает статистику только по кампаниям (UTM).",
    }


def get_direct_detail_rows(
    session: Session, account_id: int, campaign_ext: str, start: date, end: date
) -> list[DirectStatDaily]:
    stmt = select(DirectStatDaily).where(
        DirectStatDaily.account_id == account_id,
        DirectStatDaily.campaign_ext == campaign_ext,
        DirectStatDaily.stat_date >= start,
        DirectStatDaily.stat_date <= end,
        DirectStatDaily.level.in_(("group", "ad")),
    )
    return list(session.scalars(stmt))
