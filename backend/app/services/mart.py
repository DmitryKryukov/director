"""Data mart builder (T-010): merges Direct + Metrica raw data into query marts.

Marts:
- mart_campaign_daily: merged campaign-level daily metrics per attribution model.
- mart_slice_daily: merged segment-level daily metrics per attribution model,
  used for slice reports (up to 3 slices at once).

Rebuilds are idempotent: rows for the affected date range are deleted and rebuilt
from raw tables. A full rebuild is used for initial/full history loads.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ..models import (
    ATTRIBUTION_MODELS,
    DIM_COLUMNS,
    AdAccount,
    Campaign,
    DirectGoalStat,
    DirectStatDaily,
    MartCampaignDaily,
    MartSliceDaily,
    MetricaGoalStat,
    MetricaStatDaily,
)
from .db_utils import bulk_insert

DimsKey = tuple[str, ...]


def _dims_of(row: Any) -> DimsKey:
    return tuple(getattr(row, d) or "" for d in DIM_COLUMNS)


def _empty_base() -> dict[str, float]:
    return {
        "impressions": 0.0,
        "clicks": 0.0,
        "cost": 0.0,
        "visits": 0.0,
        "visitors": 0.0,
        "pageviews": 0.0,
        "bounce_weighted": 0.0,
        "duration_weighted": 0.0,
        "weight": 0.0,
        "goal_visits": 0.0,
        "goal_visitors": 0.0,
        "revenue": 0.0,
        "direct_conversions": 0.0,
        "direct_revenue": 0.0,
    }


def _goal_map(rows: list[MetricaGoalStat]) -> dict[tuple, dict[str, float]]:
    """Aggregate Metrica goal rows preferring the '__all__' goal row per key."""
    all_rows: dict[tuple, dict[str, float]] = {}
    other_rows: dict[tuple, dict[str, float]] = {}
    for row in rows:
        key = (row.stat_date, row.campaign_ext, row.attribution_model)
        if row.goal_key == "__all__":
            bucket = all_rows.setdefault(key, {"goal_visits": 0.0, "goal_visitors": 0.0, "revenue": 0.0})
        else:
            bucket = other_rows.setdefault(key, {"goal_visits": 0.0, "goal_visitors": 0.0, "revenue": 0.0})
        bucket["goal_visits"] += float(row.goal_visits or 0.0)
        bucket["goal_visitors"] += float(row.goal_visitors or 0.0)
        bucket["revenue"] += float(row.revenue or 0.0)
    merged = dict(other_rows)
    merged.update(all_rows)
    return merged


def rebuild_marts(
    session: Session,
    account_id: int | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    full: bool = False,
) -> dict[str, int]:
    account_ids = (
        [account_id]
        if account_id is not None
        else list(session.scalars(select(AdAccount.id).order_by(AdAccount.id)))
    )
    stats = {"campaign_rows": 0, "slice_rows": 0}
    for acc_id in account_ids:
        partial = not full and date_from is not None and date_to is not None
        result = _rebuild_account(session, acc_id, date_from, date_to, partial)
        stats["campaign_rows"] += result["campaign_rows"]
        stats["slice_rows"] += result["slice_rows"]
    return stats


def _rebuild_account(
    session: Session,
    account_id: int,
    date_from: date | None,
    date_to: date | None,
    partial: bool,
) -> dict[str, int]:
    # --- clear affected mart rows -----------------------------------------
    for model_cls in (MartCampaignDaily, MartSliceDaily):
        stmt = delete(model_cls.__table__).where(model_cls.account_id == account_id)
        if partial:
            stmt = stmt.where(model_cls.stat_date >= date_from, model_cls.stat_date <= date_to)
        session.execute(stmt)

    def date_filter(col):
        conds = []
        if partial:
            conds.append(col >= date_from)
            conds.append(col <= date_to)
        return conds

    # --- load raw data -----------------------------------------------------
    direct_rows = list(
        session.scalars(
            select(DirectStatDaily).where(
                DirectStatDaily.account_id == account_id,
                DirectStatDaily.level == "campaign",
                *date_filter(DirectStatDaily.stat_date),
            )
        )
    )
    metrica_rows = list(
        session.scalars(
            select(MetricaStatDaily).where(
                MetricaStatDaily.account_id == account_id,
                *date_filter(MetricaStatDaily.stat_date),
            )
        )
    )
    metrica_goal_rows = list(
        session.scalars(
            select(MetricaGoalStat).where(
                MetricaGoalStat.account_id == account_id,
                *date_filter(MetricaGoalStat.stat_date),
            )
        )
    )
    direct_goal_rows = list(
        session.scalars(
            select(DirectGoalStat).where(
                DirectGoalStat.account_id == account_id,
                *date_filter(DirectGoalStat.stat_date),
            )
        )
    )
    campaign_names = {
        ext: name
        for ext, name in session.execute(
            select(Campaign.external_id, Campaign.name).where(Campaign.account_id == account_id)
        ).all()
    }

    # Direct campaign-level base grouped by (date, campaign)
    direct_camp: dict[tuple[date, str], dict[str, float]] = defaultdict(
        lambda: {"impressions": 0.0, "clicks": 0.0, "cost": 0.0}
    )
    # Direct segment-level base grouped by (date, campaign, dims)
    direct_seg: dict[tuple[date, str, DimsKey], dict[str, float]] = defaultdict(
        lambda: {"direct_impressions": 0.0, "direct_clicks": 0.0, "direct_cost": 0.0}
    )
    for row in direct_rows:
        camp = direct_camp[(row.stat_date, row.campaign_ext)]
        camp["impressions"] += row.impressions
        camp["clicks"] += row.clicks
        camp["cost"] += row.cost
        if row.campaign_name and row.campaign_ext not in campaign_names:
            campaign_names[row.campaign_ext] = row.campaign_name
        seg = direct_seg[(row.stat_date, row.campaign_ext, _dims_of(row))]
        seg["direct_impressions"] += row.impressions
        seg["direct_clicks"] += row.clicks
        seg["direct_cost"] += row.cost

    # Metrica base: campaign level and segment level
    metrica_camp: dict[tuple[date, str], dict[str, float]] = defaultdict(_empty_base_like)
    metrica_seg: dict[tuple[date, str, DimsKey], dict[str, float]] = defaultdict(_empty_base_like)
    for row in metrica_rows:
        if row.campaign_name and row.campaign_ext not in campaign_names:
            campaign_names[row.campaign_ext] = row.campaign_name
        visits = float(row.visits or 0.0)
        for bucket in (metrica_camp[(row.stat_date, row.campaign_ext)], metrica_seg[(row.stat_date, row.campaign_ext, _dims_of(row))]):
            bucket["visits"] += visits
            bucket["visitors"] += float(row.visitors or 0.0)
            bucket["pageviews"] += float(row.pageviews or 0.0)
            bucket["bounce_weighted"] += float(row.bounce_rate or 0.0) * visits
            bucket["duration_weighted"] += float(row.avg_visit_duration or 0.0) * visits
            bucket["weight"] += visits

    # Metrica goals: campaign level (dims = ()) and segment level
    metrica_goal_camp = _goal_map(metrica_goal_rows)
    metrica_goal_seg: dict[tuple, dict[str, float]] = {}
    all_seg: dict[tuple, dict[str, float]] = {}
    other_seg: dict[tuple, dict[str, float]] = {}
    for row in metrica_goal_rows:
        key = (row.stat_date, row.campaign_ext, row.attribution_model, _dims_of(row))
        target = all_seg if row.goal_key == "__all__" else other_seg
        bucket = target.setdefault(key, {"goal_visits": 0.0, "goal_visitors": 0.0, "revenue": 0.0})
        bucket["goal_visits"] += float(row.goal_visits or 0.0)
        bucket["goal_visitors"] += float(row.goal_visitors or 0.0)
        bucket["revenue"] += float(row.revenue or 0.0)
    merged_goal_seg = dict(other_seg)
    merged_goal_seg.update(all_seg)
    metrica_goal_seg = merged_goal_seg

    # Direct goals: grouped by (date, campaign, model, dims) — sum across goals
    direct_goal_seg: dict[tuple, dict[str, float]] = defaultdict(
        lambda: {"direct_conversions": 0.0, "direct_revenue": 0.0}
    )
    for row in direct_goal_rows:
        bucket = direct_goal_seg[(row.stat_date, row.campaign_ext, row.attribution_model, _dims_of(row))]
        bucket["direct_conversions"] += float(row.conversions or 0.0)
        bucket["direct_revenue"] += float(row.revenue or 0.0)

    # --- build mart_campaign_daily ----------------------------------------
    campaign_rows_out: list[dict[str, Any]] = []
    camp_keys = set(direct_camp.keys()) | set(metrica_camp.keys())
    for (stat_date, camp) in camp_keys:
        base = _empty_base()
        base.update(direct_camp.get((stat_date, camp), {}))
        mbase = metrica_camp.get((stat_date, camp))
        if mbase:
            for f in ("visits", "visitors", "pageviews"):
                base[f] += mbase[f]
            base["bounce_weighted"] += mbase["bounce_weighted"]
            base["duration_weighted"] += mbase["duration_weighted"]
            base["weight"] += mbase["weight"]
        for model in ATTRIBUTION_MODELS:
            g = metrica_goal_camp.get((stat_date, camp, model)) or {}
            weight = base["weight"]
            campaign_rows_out.append(
                {
                    "account_id": account_id,
                    "stat_date": stat_date,
                    "campaign_ext": camp,
                    "campaign_name": campaign_names.get(camp, camp),
                    "attribution_model": model,
                    "impressions": base["impressions"],
                    "clicks": base["clicks"],
                    "cost": base["cost"],
                    "visits": base["visits"],
                    "visitors": base["visitors"],
                    "pageviews": base["pageviews"],
                    "bounce_rate": (base["bounce_weighted"] / weight) if weight else 0.0,
                    "avg_visit_duration": (base["duration_weighted"] / weight) if weight else 0.0,
                    "goal_visits": g.get("goal_visits", 0.0),
                    "goal_visitors": g.get("goal_visitors", 0.0),
                    "revenue": g.get("revenue", 0.0),
                }
            )

    # --- build mart_slice_daily -------------------------------------------
    slice_rows_out: list[dict[str, Any]] = []
    base_keys = set(direct_seg.keys()) | set(metrica_seg.keys())
    for (stat_date, camp, dims) in base_keys:
        base = _empty_base()
        dseg = direct_seg.get((stat_date, camp, dims))
        if dseg:
            base["impressions"] = dseg["direct_impressions"]
            base["clicks"] = dseg["direct_clicks"]
            base["cost"] = dseg["direct_cost"]
        mseg = metrica_seg.get((stat_date, camp, dims))
        if mseg:
            for f in ("visits", "visitors", "pageviews"):
                base[f] += mseg[f]
            base["bounce_weighted"] += mseg["bounce_weighted"]
            base["duration_weighted"] += mseg["duration_weighted"]
            base["weight"] += mseg["weight"]
        for model in ATTRIBUTION_MODELS:
            mg = metrica_goal_seg.get((stat_date, camp, model, dims)) or {}
            dg = direct_goal_seg.get((stat_date, camp, model, dims)) or {}
            weight = base["weight"]
            row: dict[str, Any] = {
                "account_id": account_id,
                "stat_date": stat_date,
                "campaign_ext": camp,
                "attribution_model": model,
                "direct_impressions": base["impressions"],
                "direct_clicks": base["clicks"],
                "direct_cost": base["cost"],
                "visits": base["visits"],
                "visitors": base["visitors"],
                "pageviews": base["pageviews"],
                "bounce_rate": (base["bounce_weighted"] / weight) if weight else 0.0,
                "avg_visit_duration": (base["duration_weighted"] / weight) if weight else 0.0,
                "goal_visits": mg.get("goal_visits", 0.0),
                "goal_visitors": mg.get("goal_visitors", 0.0),
                "revenue": mg.get("revenue", 0.0),
                "direct_conversions": dg.get("direct_conversions", 0.0),
                "direct_revenue": dg.get("direct_revenue", 0.0),
            }
            for dim_col, value in zip(DIM_COLUMNS, dims, strict=False):
                row[dim_col] = value
            slice_rows_out.append(row)

    if campaign_rows_out:
        bulk_insert(session, MartCampaignDaily, campaign_rows_out)
    if slice_rows_out:
        bulk_insert(session, MartSliceDaily, slice_rows_out)
    return {"campaign_rows": len(campaign_rows_out), "slice_rows": len(slice_rows_out)}


def _empty_base_like() -> dict[str, float]:
    data = _empty_base()
    return {k: 0.0 for k in data}
