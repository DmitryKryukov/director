"""Associated conversions (T-016).

Definition: a conversion is associated with a Direct campaign when the visitor's
chain contains an earlier visit from that campaign, but the conversion visit's
last source is a different source (search, social, direct, etc.).

Method (documented in docs/adr/0001-visit-chains.md and docs/metrics.md):
- Versions of each visit are collapsed (max version, net sign > 0).
- The Direct campaign credited is the last Direct visit before the conversion visit.
- Target visitors are counted as unique visitors per day within a
  (campaign, last_source, goal) bucket (daily aggregate limitation).
- Share of all conversions = associated / (direct last-click conversions + associated) * 100,
  where direct last-click conversions come from the campaign mart for the selected model.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from datetime import date, datetime, time
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ..models import (
    AssociatedConversionDaily,
    Campaign,
    MartCampaignDaily,
    MetricaCounter,
    VisitChain,
)
from .comparison import ResolvedPeriod
from .db_utils import bulk_insert


def collapse_versions(rows: Iterable[Any]) -> list[Any]:
    """Collapse visit versions: keep the latest version and net-positive sign."""
    latest: dict[str, Any] = {}
    sign_sum: dict[str, int] = defaultdict(int)
    for row in rows:
        visit_id = row["visit_id"] if isinstance(row, dict) else row.visit_id
        version = int(row["version"] if isinstance(row, dict) else row.version)
        sign = int(row["sign"] if isinstance(row, dict) else row.sign)
        current = latest.get(visit_id)
        current_version = int(current["version"] if isinstance(current, dict) else current.version) if current else -1
        if version > current_version:
            latest[visit_id] = row
            sign_sum[visit_id] = sign
        elif version == current_version:
            sign_sum[visit_id] += sign
    result = []
    for visit_id, row in latest.items():
        if sign_sum[visit_id] <= 0:
            continue
        result.append(row)
    return result


def _field(row: Any, name: str, default: Any = None) -> Any:
    if isinstance(row, dict):
        return row.get(name, default)
    return getattr(row, name, default)


def compute_associated_conversions(
    session: Session,
    account_id: int,
    start: date,
    end: date,
) -> dict[str, int]:
    """Recompute associated conversion daily aggregates for the date range."""
    counter = session.scalars(select(MetricaCounter).where(MetricaCounter.linked_ad_account_id == account_id)).first()
    session.execute(
        delete(AssociatedConversionDaily.__table__).where(
            AssociatedConversionDaily.account_id == account_id,
            AssociatedConversionDaily.stat_date >= start,
            AssociatedConversionDaily.stat_date <= end,
        )
    )
    if counter is None:
        return {"rows": 0, "associated_conversions": 0}

    end_dt = datetime.combine(end, time.max)
    rows = list(
        session.scalars(
            select(VisitChain)
            .where(VisitChain.counter_id == counter.id, VisitChain.visit_time <= end_dt)
            .order_by(VisitChain.visitor_id, VisitChain.visit_time, VisitChain.version)
        )
    )
    effective = collapse_versions(rows)
    by_visitor: dict[str, list[Any]] = defaultdict(list)
    for visit in effective:
        by_visitor[str(_field(visit, "visitor_id"))].append(visit)
    for visits in by_visitor.values():
        visits.sort(key=lambda v: _field(v, "visit_time"))

    campaign_names = {
        ext: name
        for ext, name in session.execute(
            select(Campaign.external_id, Campaign.name).where(Campaign.account_id == account_id)
        ).all()
    }

    conversions: dict[tuple, float] = defaultdict(float)
    visitors: dict[tuple, set[str]] = defaultdict(set)
    for visitor_id, visits in by_visitor.items():
        last_direct: Any | None = None
        for visit in visits:
            visit_time = _field(visit, "visit_time")
            goals = _field(visit, "goals") or []
            is_direct = bool(_field(visit, "is_direct_visit", False))
            campaign_ext = str(_field(visit, "campaign_ext", "") or "")
            if goals and not is_direct and last_direct is not None:
                visit_date = visit_time.date() if isinstance(visit_time, datetime) else visit_time
                if start <= visit_date <= end:
                    direct_campaign = str(_field(last_direct, "campaign_ext", "") or "")
                    last_source = str(_field(visit, "source_name", "") or "Другое")
                    if direct_campaign:
                        for goal in goals:
                            key = (visit_date, direct_campaign, last_source, str(goal))
                            conversions[key] += 1.0
                            visitors[key].add(visitor_id)
            if is_direct and campaign_ext:
                last_direct = visit

    out_rows: list[dict[str, Any]] = []
    for key, value in conversions.items():
        visit_date, campaign_ext, last_source, goal_key = key
        out_rows.append(
            {
                "account_id": account_id,
                "stat_date": visit_date,
                "campaign_ext": campaign_ext,
                "campaign_name": campaign_names.get(campaign_ext, campaign_ext),
                "last_source": last_source,
                "goal_key": goal_key,
                "associated_conversions": value,
                "associated_visitors": float(len(visitors[key])),
            }
        )
    if out_rows:
        bulk_insert(session, AssociatedConversionDaily, out_rows)
    return {"rows": len(out_rows), "associated_conversions": int(sum(conversions.values()))}


def associated_report(
    session: Session,
    account_id: int,
    period: ResolvedPeriod,
    model: str = "last",
) -> dict[str, Any]:
    """Aggregated associated conversions report by Direct campaign."""
    campaign_names = {
        ext: name
        for ext, name in session.execute(
            select(Campaign.external_id, Campaign.name).where(Campaign.account_id == account_id)
        ).all()
    }
    assoc_rows = list(
        session.scalars(
            select(AssociatedConversionDaily).where(
                AssociatedConversionDaily.account_id == account_id,
                AssociatedConversionDaily.stat_date >= period.start,
                AssociatedConversionDaily.stat_date <= period.end,
            )
        )
    )
    direct_rows = session.execute(
        select(
            MartCampaignDaily.campaign_ext,
            MartCampaignDaily.campaign_name,
            MartCampaignDaily.goal_visits,
        ).where(
            MartCampaignDaily.account_id == account_id,
            MartCampaignDaily.stat_date >= period.start,
            MartCampaignDaily.stat_date <= period.end,
            MartCampaignDaily.attribution_model == model,
        )
    ).all()
    direct_by_campaign: dict[str, float] = defaultdict(float)
    for camp, name, goal_visits in direct_rows:
        direct_by_campaign[camp] += float(goal_visits or 0.0)
        if camp not in campaign_names and name:
            campaign_names[camp] = name

    by_campaign: dict[str, dict[str, Any]] = {}
    for camp in set(campaign_names) | set(direct_by_campaign) | {row.campaign_ext for row in assoc_rows}:
        by_campaign[camp] = {
            "campaign_ext": camp,
            "campaign_name": campaign_names.get(camp, camp),
            "associated_conversions": 0.0,
            "associated_visitors": 0.0,
            "direct_conversions": direct_by_campaign.get(camp, 0.0),
            "sources": defaultdict(float),
            "goals": defaultdict(float),
        }
    for row in assoc_rows:
        entry = by_campaign.setdefault(
            row.campaign_ext,
            {
                "campaign_ext": row.campaign_ext,
                "campaign_name": campaign_names.get(row.campaign_ext, row.campaign_name or row.campaign_ext),
                "associated_conversions": 0.0,
                "associated_visitors": 0.0,
                "direct_conversions": 0.0,
                "sources": defaultdict(float),
                "goals": defaultdict(float),
            },
        )
        entry["associated_conversions"] += float(row.associated_conversions or 0.0)
        entry["associated_visitors"] += float(row.associated_visitors or 0.0)
        entry["sources"][row.last_source or "Другое"] += float(row.associated_conversions or 0.0)
        entry["goals"][row.goal_key] += float(row.associated_conversions or 0.0)

    rows: list[dict[str, Any]] = []
    total_assoc = 0.0
    total_visitors = 0.0
    total_direct = 0.0
    for entry in by_campaign.values():
        assoc = float(entry["associated_conversions"])
        direct = float(entry["direct_conversions"])
        total_all = assoc + direct
        share = (assoc / total_all * 100.0) if total_all > 0 else 0.0
        sources = [
            {"source": source, "conversions": round(value, 2)}
            for source, value in sorted(entry["sources"].items(), key=lambda kv: (-kv[1], kv[0]))
        ]
        rows.append(
            {
                "campaign_ext": entry["campaign_ext"],
                "campaign_name": entry["campaign_name"],
                "associated_conversions": round(assoc, 2),
                "associated_visitors": round(float(entry["associated_visitors"]), 2),
                "direct_conversions": round(direct, 2),
                "total_conversions": round(total_all, 2),
                "share_pct": round(share, 2),
                "sources": sources,
                "primary_source": sources[0]["source"] if sources else "",
                "goals": {k: round(v, 2) for k, v in entry["goals"].items()},
            }
        )
        total_assoc += assoc
        total_visitors += float(entry["associated_visitors"])
        total_direct += direct
    rows.sort(key=lambda r: (-r["associated_conversions"], r["campaign_name"]))
    total_all = total_assoc + total_direct
    return {
        "period": {"start": period.start.isoformat(), "end": period.end.isoformat(), "label": period.label},
        "model": model,
        "rows": rows,
        "totals": {
            "associated_conversions": round(total_assoc, 2),
            "associated_visitors": round(total_visitors, 2),
            "direct_conversions": round(total_direct, 2),
            "share_pct": round((total_assoc / total_all * 100.0) if total_all > 0 else 0.0, 2),
        },
        "methodology": (
            "Учитываются конверсии, в цепочке визитов которых был визит из кампании Директа, "
            "но по последнему источнику конверсия приписана другому источнику. "
            "Кампании Директа отнесён последний директовский визит перед конверсией."
        ),
    }
