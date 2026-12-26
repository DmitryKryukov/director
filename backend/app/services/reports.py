"""Shared report builders for UI and public API."""

from __future__ import annotations

import math
from typing import Any

from sqlalchemy.orm import Session

from ..models import MartCampaignDaily
from .analytics import (
    build_scope_bundle,
    campaign_detail,
    compact_deltas,
    load_mart_rows,
)
from .comparison import ResolvedBase, ResolvedPeriod
from .metrics import METRICS, REPORT_METRICS


def _campaign_groups(rows: list[MartCampaignDaily]) -> dict[str, list[MartCampaignDaily]]:
    grouped: dict[str, list[MartCampaignDaily]] = {}
    for row in rows:
        grouped.setdefault(row.campaign_ext, []).append(row)
    return grouped


def build_campaign_report(
    session: Session,
    account_id: int,
    period: ResolvedPeriod,
    bases: list[ResolvedBase],
    model: str,
    *,
    page: int = 1,
    page_size: int = 10,
    sort: str = "cost",
    order: str = "desc",
    search: str | None = None,
    include_detail: bool = False,
) -> dict[str, Any]:
    keys = list(REPORT_METRICS)
    current_rows = load_mart_rows(session, account_id, period.start, period.end, model)
    base_rows = [
        (base, load_mart_rows(session, account_id, base.start, base.end, model)) for base in bases
    ]
    current_by_campaign = _campaign_groups(current_rows)
    bases_by_campaign = [(base, _campaign_groups(rows)) for base, rows in base_rows]

    names: dict[str, str] = {}
    for row in current_rows:
        names.setdefault(row.campaign_ext, row.campaign_name or row.campaign_ext)
    for _, grouped in bases_by_campaign:
        for rows in grouped.values():
            for row in rows:
                names.setdefault(row.campaign_ext, row.campaign_name or row.campaign_ext)

    all_campaigns = set(names.keys())
    rows_out: list[dict[str, Any]] = []
    for camp in all_campaigns:
        scope = build_scope_bundle(
            current_by_campaign.get(camp, []),
            [(base, grouped.get(camp, [])) for base, grouped in bases_by_campaign],
            keys,
        )
        compact = compact_deltas(scope, keys)
        rows_out.append(
            {
                "campaign_ext": camp,
                "campaign_name": names.get(camp, camp),
                "values": compact["current"],
                "bases": compact["bases"],
            }
        )

    if search:
        needle = search.strip().lower()
        rows_out = [
            r for r in rows_out if needle in r["campaign_name"].lower() or needle in r["campaign_ext"].lower()
        ]

    if sort not in keys and sort not in ("campaign_name", "campaign_ext"):
        sort = "cost"
    reverse = order.lower() != "asc"

    def sort_key(row: dict[str, Any]):
        if sort in ("campaign_name", "campaign_ext"):
            return (row[sort] or "").lower()
        value = row["values"].get(sort)
        return float(value) if value is not None else float("-inf")

    rows_out.sort(key=sort_key, reverse=reverse)
    total = len(rows_out)
    total_pages = max(1, math.ceil(total / page_size)) if page_size > 0 else 1
    page = max(1, min(page, total_pages))
    start_idx = (page - 1) * page_size
    page_rows = rows_out[start_idx : start_idx + page_size] if page_size > 0 else rows_out

    if include_detail:
        for row in page_rows:
            detail = campaign_detail(session, account_id, row["campaign_ext"], period, bases)
            row["groups"] = detail["groups"]
            row["detail_note"] = detail["note"]

    metrics_meta = {}
    for key in keys:
        metric = METRICS[key]
        metrics_meta[key] = {
            "key": key,
            "label": metric.label,
            "unit": metric.unit,
            "precision": metric.precision,
            "higher_is_better": metric.higher_is_better,
        }
    return {
        "period": {
            "start": period.start.isoformat(),
            "end": period.end.isoformat(),
            "label": period.label,
            "preset": period.preset,
            "days": period.days,
        },
        "bases": [
            {
                "key": base.key,
                "label": base.label,
                "start": base.start.isoformat(),
                "end": base.end.isoformat(),
                "days": base.days,
                "kind": base.kind,
                "month_label": base.month_label,
            }
            for base in bases
        ],
        "model": model,
        "metric_keys": keys,
        "metrics_meta": metrics_meta,
        "rows": page_rows,
        "pagination": {"page": page, "page_size": page_size, "total": total, "total_pages": total_pages},
        "sort": sort,
        "order": "desc" if reverse else "asc",
        "search": search or "",
    }
