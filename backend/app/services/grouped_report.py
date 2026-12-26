"""Configurable grouped report: multiple groupings and controllable nesting levels.

The report builder supports up to three hierarchy groupings from the Direct structure:

- ``campaign`` — Кампания (кампании Директа);
- ``group`` — Группа объявлений;
- ``ad`` — Объявление.

The order of ``groupings`` defines nesting: the first item is the top level, the last one is
the deepest level. For example ``["campaign", "group", "ad"]`` renders
Кампания → Группа объявлений → Объявление, while ``["group", "campaign"]`` renders groups with
campaigns nested inside.

Two data scopes are possible:

- **full** — only when the grouping is ``campaign`` alone: ``mart_campaign_daily`` provides
  Direct + Metrica metrics, behavior and conversions for the selected attribution model;
- **direct** — whenever ``group`` or ``ad`` participates (raw Direct statistics are stored only
  at campaign/group/ad levels without Metrica joins): Direct metrics only
  (``impressions``, ``clicks``, ``ctr``, ``cpc``, ``cost``), computed from base rows of
  ``direct_stats_daily`` (slice rows with non-empty dimensions are excluded to avoid double counting).

Each tree node aggregates its descendant rows for the current period and for every comparison
base (including ``previous_month_avg`` recalculation). Roots (top-level nodes) are sorted and
paginated; children of each root are sorted with the same key. Search filters source rows by the
labels/IDs of the selected groupings, so parent totals reflect only matching rows.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import (
    DIM_COLUMNS,
    Ad,
    AdGroup,
    Campaign,
    DirectStatDaily,
    MartCampaignDaily,
)
from .analytics import compute_bases_from_daily, load_mart_rows, row_to_raw, sum_daily
from .comparison import (
    ResolvedBase,
    ResolvedPeriod,
    values_from_totals,
)
from .metrics import METRICS, REPORT_METRICS, add_raw, empty_totals

GROUPINGS: dict[str, dict[str, str]] = {
    "campaign": {
        "key": "campaign",
        "label": "Кампания",
        "description": "Кампании Директа: Директ + Метрика, поведение и конверсии",
        "scope": "full",
    },
    "group": {
        "key": "group",
        "label": "Группа объявлений",
        "description": "Группы объявлений — только метрики Директа",
        "scope": "direct",
    },
    "ad": {
        "key": "ad",
        "label": "Объявление",
        "description": "Объявления — только метрики Директа",
        "scope": "direct",
    },
}

# Public alias used by /api/meta.
REPORT_GROUPINGS = GROUPINGS

MAX_GROUPINGS = 3
MAX_GROUPED_NODES = 3000
DIRECT_GROUPING_KEYS = frozenset({"group", "ad"})
DIRECT_METRIC_KEYS: tuple[str, ...] = ("impressions", "clicks", "ctr", "cpc", "cost")
SORT_LABEL_ALIASES = frozenset({"label", "name", "campaign_name"})


class GroupingError(ValueError):
    """Invalid groupings selection or too many rows for the tree."""


def parse_groupings(raw: str | list[str] | None) -> list[str]:
    """Parse and validate a comma-separated groupings list (or a list of keys)."""
    if raw is None:
        return ["campaign"]
    if isinstance(raw, str):
        items = [part.strip().lower() for part in raw.split(",") if part.strip()]
    else:
        items = [str(part).strip().lower() for part in raw if str(part).strip()]
    if not items:
        raise GroupingError("Выберите хотя бы одну группировку.")
    seen: list[str] = []
    for item in items:
        if item not in GROUPINGS:
            raise GroupingError(
                f"Неизвестная группировка: «{item}». Доступны: campaign (кампания), group (группа объявлений), ad (объявление)."
            )
        if item in seen:
            raise GroupingError(f"Группировка «{GROUPINGS[item]['label']}» указана дважды.")
        seen.append(item)
    if len(seen) > MAX_GROUPINGS:
        raise GroupingError(f"Можно выбрать не более {MAX_GROUPINGS} группировок одновременно.")
    return seen


def _metrics_meta(keys: list[str] | tuple[str, ...]) -> dict[str, dict[str, Any]]:
    meta: dict[str, dict[str, Any]] = {}
    for key in keys:
        metric = METRICS[key]
        meta[key] = {
            "key": key,
            "label": metric.label,
            "unit": metric.unit,
            "precision": metric.precision,
            "higher_is_better": metric.higher_is_better,
        }
    return meta


def _period_dict(period: ResolvedPeriod) -> dict[str, Any]:
    return {
        "start": period.start.isoformat(),
        "end": period.end.isoformat(),
        "label": period.label,
        "preset": period.preset,
        "days": period.days,
    }


def _bases_dict(bases: list[ResolvedBase]) -> list[dict[str, Any]]:
    return [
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
    ]


@dataclass
class _Names:
    campaigns: dict[str, str] = field(default_factory=dict)
    groups: dict[tuple[str, str], str] = field(default_factory=dict)
    ads: dict[tuple[str, str], str] = field(default_factory=dict)


def _load_names(session: Session, account_id: int) -> _Names:
    campaigns = {
        ext: name
        for ext, name in session.execute(
            select(Campaign.external_id, Campaign.name).where(Campaign.account_id == account_id)
        ).all()
    }
    groups = {
        (camp_ext, group_ext): group_name
        for camp_ext, group_ext, group_name in session.execute(
            select(Campaign.external_id, AdGroup.external_id, AdGroup.name)
            .join(Campaign, AdGroup.campaign_id == Campaign.id)
            .where(Campaign.account_id == account_id)
        ).all()
    }
    ads = {
        (group_ext, ad_ext): ad_name
        for group_ext, ad_ext, ad_name in session.execute(
            select(AdGroup.external_id, Ad.external_id, Ad.name)
            .join(Ad, Ad.group_id == AdGroup.id)
            .join(Campaign, AdGroup.campaign_id == Campaign.id)
            .where(Campaign.account_id == account_id)
        ).all()
    }
    return _Names(campaigns=campaigns, groups=groups, ads=ads)


def _clean_label(label: str | None, value: str) -> str:
    text = (label or "").strip()
    if text:
        return text
    return value or "Без названия"


def _row_parts(
    groupings: list[str], sv: dict[str, str]
) -> list[tuple[str, str, str]]:
    """Return [(grouping, value, label), ...] for one source row."""
    parts: list[tuple[str, str, str]] = []
    for grouping in groupings:
        if grouping == "campaign":
            parts.append(("campaign", sv["campaign_value"], sv["campaign_label"]))
        elif grouping == "group":
            parts.append(("group", sv["group_value"], sv["group_label"]))
        elif grouping == "ad":
            parts.append(("ad", sv["ad_value"], sv["ad_label"]))
    return parts


def _matches(parts: list[tuple[str, str, str]], needle: str) -> bool:
    if not needle:
        return True
    for _, value, label in parts:
        if needle in label.casefold() or needle in value.casefold():
            return True
    return False


@dataclass
class _Node:
    grouping: str
    value: str
    label: str
    path: tuple[tuple[str, str], ...]
    level: int
    children: dict[tuple[str, str], _Node] = field(default_factory=dict)
    current_daily: dict[date, dict[str, float]] = field(default_factory=dict)
    base_daily: list[dict[date, dict[str, float]]] = field(default_factory=list)


def _add_to_daily(daily: dict[date, dict[str, float]], stat_date: date, raw: dict[str, Any]) -> None:
    totals = daily.get(stat_date)
    if totals is None:
        totals = empty_totals()
        daily[stat_date] = totals
    add_raw(totals, raw)


def _direct_filtered_rows(
    session: Session, account_id: int, start: date, end: date, level: str
) -> list[DirectStatDaily]:
    stmt = select(DirectStatDaily).where(
        DirectStatDaily.account_id == account_id,
        DirectStatDaily.stat_date >= start,
        DirectStatDaily.stat_date <= end,
        DirectStatDaily.level == level,
    )
    # Base rows only: slice rows (non-empty dimensions) are stored separately and would double count.
    for column in DIM_COLUMNS:
        stmt = stmt.where(getattr(DirectStatDaily, column) == "")
    return list(session.scalars(stmt))


def build_grouped_report(
    session: Session,
    account_id: int,
    period: ResolvedPeriod,
    bases: list[ResolvedBase],
    model: str,
    groupings: list[str] | None = None,
    *,
    page: int = 1,
    page_size: int = 10,
    sort: str = "cost",
    order: str = "desc",
    search: str | None = None,
) -> dict[str, Any]:
    """Build a hierarchical report for the selected groupings and nesting order."""
    grouping_keys = parse_groupings(groupings if groupings is not None else ["campaign"])
    direct_scope = any(key in DIRECT_GROUPING_KEYS for key in grouping_keys)
    metric_keys = list(DIRECT_METRIC_KEYS if direct_scope else REPORT_METRICS)
    metrics_meta = _metrics_meta(metric_keys)
    needle = (search or "").strip().casefold()
    base_count = len(bases)

    names = _load_names(session, account_id)
    roots: dict[tuple[str, str], _Node] = {}
    node_count = 0

    def accumulate(parts: list[tuple[str, str, str]], raw: dict[str, Any], stat_date: date, base_index: int | None) -> None:
        nonlocal node_count
        container = roots
        for idx, (grouping, value, label) in enumerate(parts):
            node_key = (grouping, value)
            node = container.get(node_key)
            if node is None:
                node = _Node(
                    grouping=grouping,
                    value=value,
                    label=label,
                    path=tuple((p[0], p[1]) for p in parts[: idx + 1]),
                    level=idx + 1,
                    base_daily=[{} for _ in range(base_count)],
                )
                container[node_key] = node
                node_count += 1
                if node_count > MAX_GROUPED_NODES:
                    raise GroupingError(
                        f"Слишком много строк для выбранных группировок (более {MAX_GROUPED_NODES}). "
                        "Уточните поиск по кампании, группе или объявлению, чтобы сократить отчёт."
                    )
            container = node.children
            daily = node.current_daily if base_index is None else node.base_daily[base_index]
            _add_to_daily(daily, stat_date, raw)

    def process_mart_rows(rows: list[MartCampaignDaily], base_index: int | None) -> None:
        for row in rows:
            campaign_ext = row.campaign_ext or ""
            campaign_label = _clean_label(row.campaign_name or names.campaigns.get(campaign_ext), campaign_ext)
            sv = {
                "campaign_value": campaign_ext,
                "campaign_label": campaign_label,
                "group_value": "",
                "group_label": "",
                "ad_value": "",
                "ad_label": "",
            }
            parts = _row_parts(grouping_keys, sv)
            if not _matches(parts, needle):
                continue
            accumulate(parts, row_to_raw(row), row.stat_date, base_index)

    direct_level = "ad" if "ad" in grouping_keys else "group"

    def process_direct_rows(rows: list[DirectStatDaily], base_index: int | None) -> None:
        for row in rows:
            campaign_ext = row.campaign_ext or ""
            campaign_label = _clean_label(row.campaign_name or names.campaigns.get(campaign_ext), campaign_ext)
            group_ext = row.group_ext or ""
            group_label = _clean_label(
                row.group_name or names.groups.get((campaign_ext, group_ext)), group_ext
            )
            ad_ext = row.ad_ext or ""
            ad_label = _clean_label(row.ad_name or names.ads.get((group_ext, ad_ext)), ad_ext)
            sv = {
                "campaign_value": campaign_ext,
                "campaign_label": campaign_label,
                "group_value": group_ext,
                "group_label": group_label,
                "ad_value": ad_ext,
                "ad_label": ad_label,
            }
            parts = _row_parts(grouping_keys, sv)
            if not _matches(parts, needle):
                continue
            raw = {
                "impressions": float(row.impressions or 0.0),
                "clicks": float(row.clicks or 0.0),
                "cost": float(row.cost or 0.0),
            }
            accumulate(parts, raw, row.stat_date, base_index)

    if direct_scope:
        process_direct_rows(_direct_filtered_rows(session, account_id, period.start, period.end, direct_level), None)
        for idx, base in enumerate(bases):
            process_direct_rows(
                _direct_filtered_rows(session, account_id, base.start, base.end, direct_level), idx
            )
    else:
        process_mart_rows(load_mart_rows(session, account_id, period.start, period.end, model), None)
        for idx, base in enumerate(bases):
            process_mart_rows(load_mart_rows(session, account_id, base.start, base.end, model), idx)

    # Normalize sorting parameters.
    sort_key = str(sort or "cost")
    if sort_key in SORT_LABEL_ALIASES:
        sort_key = "label"
    elif sort_key not in metric_keys:
        sort_key = "cost"
    reverse = str(order or "desc").lower() != "asc"

    payloads: dict[tuple[tuple[str, str], ...], dict[str, Any]] = {}

    def compute_payload(node: _Node) -> None:
        current_totals = sum_daily(node.current_daily)
        current_values = values_from_totals(current_totals, metric_keys)
        base_daily_map = [(base, node.base_daily[idx]) for idx, base in enumerate(bases)]
        base_results = compute_bases_from_daily(current_values, base_daily_map, metric_keys)
        bases_payload: list[dict[str, Any]] = []
        for base, result in zip(bases, base_results, strict=False):
            bases_payload.append(
                {
                    "key": base.key,
                    "label": base.label,
                    "start": base.start.isoformat(),
                    "end": base.end.isoformat(),
                    "days": base.days,
                    "kind": base.kind,
                    "month_label": base.month_label,
                    "values": result["values"],
                    "deltas": result["deltas"],
                }
            )
        payloads[node.path] = {
            "key": "|".join(f"{g}={v}" for g, v in node.path),
            "grouping": node.grouping,
            "grouping_label": GROUPINGS[node.grouping]["label"],
            "value": node.value,
            "label": node.label,
            "level": node.level,
            "path": [value for _, value in node.path],
            "values": current_values,
            "bases": bases_payload,
            "children": [],
            "has_children": bool(node.children),
        }

    def walk(node: _Node) -> None:
        for child in node.children.values():
            walk(child)
        compute_payload(node)

    for root in roots.values():
        walk(root)

    def payload_sort_key(payload: dict[str, Any]) -> Any:
        if sort_key == "label":
            return (payload["label"] or "").casefold()
        value = payload["values"].get(sort_key)
        return float(value) if value is not None else float("-inf")

    def build_tree(node: _Node) -> dict[str, Any]:
        payload = payloads[node.path]
        ordered_children = sorted(
            node.children.values(), key=lambda child: payload_sort_key(payloads[child.path]), reverse=reverse
        )
        payload["children"] = [build_tree(child) for child in ordered_children]
        return payload

    ordered_roots = sorted(roots.values(), key=lambda node: payload_sort_key(payloads[node.path]), reverse=reverse)
    total = len(ordered_roots)
    if page_size <= 0:
        effective_page = 1
        effective_page_size = max(1, total)
        total_pages = 1
        selected_roots = ordered_roots
    else:
        total_pages = max(1, math.ceil(total / page_size)) if total else 1
        effective_page = max(1, min(page, total_pages))
        start_idx = (effective_page - 1) * page_size
        selected_roots = ordered_roots[start_idx : start_idx + page_size]
        effective_page_size = page_size

    rows_out = [build_tree(node) for node in selected_roots]

    groupings_meta = [dict(GROUPINGS[key]) for key in grouping_keys]
    note: str | None = None
    if direct_scope:
        direct_labels = " и ".join(f"«{GROUPINGS[key]['label']}»" for key in grouping_keys if key in DIRECT_GROUPING_KEYS)
        note = (
            f"В отчёт включены группировки {direct_labels} — они доступны только по данным Директа, "
            "поэтому показаны метрики Директа: показы, клики, CTR, CPC и расход. "
            "Визиты, поведение и конверсии Метрики доступны в отчёте с единственной группировкой «Кампания»."
        )

    return {
        "period": _period_dict(period),
        "bases": _bases_dict(bases),
        "model": model,
        "groupings": groupings_meta,
        "grouping_keys": grouping_keys,
        "metric_scope": "direct" if direct_scope else "full",
        "note": note,
        "metric_keys": metric_keys,
        "metrics_meta": metrics_meta,
        "rows": rows_out,
        "pagination": {
            "page": effective_page,
            "page_size": effective_page_size,
            "total": total,
            "total_pages": total_pages,
        },
        "sort": sort_key,
        "order": "desc" if reverse else "asc",
        "search": (search or "").strip(),
        "total_nodes": node_count,
    }
