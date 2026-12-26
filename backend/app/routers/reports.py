from __future__ import annotations

from datetime import date

from fastapi import APIRouter, HTTPException, Query, Response
from sqlalchemy import select

from ..deps import CurrentUser, DbSession
from ..models import AdAccount, Campaign
from ..services.analytics import campaign_detail, get_account_or_none
from ..services.associated import associated_report
from ..services.exporters import associated_csv, campaign_report_csv, grouped_report_csv, slices_csv
from ..services.grouped_report import GroupingError, build_grouped_report, parse_groupings
from ..services.reports import build_campaign_report
from ..services.slices import SliceError, parse_slices, slice_report
from .query_params import (
    base_dict,
    model_label,
    period_and_bases,
    period_dict,
    validate_model,
)

router = APIRouter(prefix="/api/reports", tags=["reports"])


def _require_account(db: DbSession, account_id: int | None) -> AdAccount:
    account = get_account_or_none(db, account_id)
    if account is None:
        raise HTTPException(status_code=404, detail="Нет подключённых аккаунтов. Подключите аккаунт в настройках.")
    return account


# ---------------------------------------------------------------------------
# Campaign report
# ---------------------------------------------------------------------------


@router.get("/campaigns")
def campaigns_report(
    _: CurrentUser,
    db: DbSession,
    account_id: int | None = Query(default=None),
    period: str = Query(default="week"),
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
    base: str = Query(default="default"),
    base_from: date | None = Query(default=None),
    base_to: date | None = Query(default=None),
    model: str = Query(default="last"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=10, ge=1, le=100),
    sort: str = Query(default="cost"),
    order: str = Query(default="desc"),
    search: str | None = Query(default=None),
) -> dict:
    validate_model(model)
    account = _require_account(db, account_id)
    period_r, bases = period_and_bases(period, date_from, date_to, base, base_from, base_to)
    report = build_campaign_report(
        db, account.id, period_r, bases, model, page=page, page_size=page_size, sort=sort, order=order, search=search
    )
    report["account"] = {"id": account.id, "name": account.name}
    report["model_label"] = model_label(model)
    report["period"] = period_dict(period_r)
    report["bases"] = [base_dict(b) for b in bases]
    return report


@router.get("/campaigns/export.csv")
def campaigns_export(
    _: CurrentUser,
    db: DbSession,
    account_id: int | None = Query(default=None),
    period: str = Query(default="week"),
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
    base: str = Query(default="default"),
    base_from: date | None = Query(default=None),
    base_to: date | None = Query(default=None),
    model: str = Query(default="last"),
    sort: str = Query(default="cost"),
    order: str = Query(default="desc"),
    search: str | None = Query(default=None),
    detail: bool = Query(default=True),
) -> Response:
    validate_model(model)
    account = _require_account(db, account_id)
    period_r, bases = period_and_bases(period, date_from, date_to, base, base_from, base_to)
    report = build_campaign_report(
        db,
        account.id,
        period_r,
        bases,
        model,
        page=1,
        page_size=10000,
        sort=sort,
        order=order,
        search=search,
        include_detail=detail,
    )
    report["model_label"] = model_label(model)
    content = campaign_report_csv(report)
    filename = f"campaigns_{period_r.start.isoformat()}_{period_r.end.isoformat()}.csv"
    return Response(
        content=content,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/campaigns/{campaign_ext}/detail")
def campaign_detail_report(
    campaign_ext: str,
    _: CurrentUser,
    db: DbSession,
    account_id: int | None = Query(default=None),
    period: str = Query(default="week"),
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
    base: str = Query(default="default"),
    base_from: date | None = Query(default=None),
    base_to: date | None = Query(default=None),
    model: str = Query(default="last"),
) -> dict:
    validate_model(model)
    account = _require_account(db, account_id)
    period_r, bases = period_and_bases(period, date_from, date_to, base, base_from, base_to)
    campaign_exists = db.scalar(
        select(Campaign.id).where(Campaign.account_id == account.id, Campaign.external_id == campaign_ext)
    )
    if campaign_exists is None:
        raise HTTPException(status_code=404, detail="Кампания не найдена.")
    detail = campaign_detail(db, account.id, campaign_ext, period_r, bases)
    detail["period"] = period_dict(period_r)
    detail["bases"] = [base_dict(b) for b in bases]
    detail["model"] = model
    detail["metrics_meta"] = {
        key: {
            "key": key,
            "label": {
                "impressions": "Показы",
                "clicks": "Клики",
                "ctr": "CTR",
                "cpc": "CPC",
                "cost": "Расход",
            }[key],
            "unit": {"impressions": "count", "clicks": "count", "ctr": "percent", "cpc": "money", "cost": "money"}[key],
            "precision": {"impressions": 0, "clicks": 0, "ctr": 2, "cpc": 0, "cost": 0}[key],
        }
        for key in detail["metrics"]
    }
    return detail


# ---------------------------------------------------------------------------
# Grouped report (multiple groupings + nesting order)
# ---------------------------------------------------------------------------


@router.get("/grouped")
def grouped_report(
    _: CurrentUser,
    db: DbSession,
    account_id: int | None = Query(default=None),
    period: str = Query(default="week"),
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
    base: str = Query(default="default"),
    base_from: date | None = Query(default=None),
    base_to: date | None = Query(default=None),
    model: str = Query(default="last"),
    group_by: str = Query(
        default="campaign",
        description="Группировки через запятую в порядке вложенности: campaign, group, ad (до 3)",
    ),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=10, ge=1, le=100),
    sort: str = Query(default="cost"),
    order: str = Query(default="desc"),
    search: str | None = Query(default=None),
) -> dict:
    validate_model(model)
    account = _require_account(db, account_id)
    period_r, bases = period_and_bases(period, date_from, date_to, base, base_from, base_to)
    try:
        grouping_keys = parse_groupings(group_by)
        report = build_grouped_report(
            db,
            account.id,
            period_r,
            bases,
            model,
            grouping_keys,
            page=page,
            page_size=page_size,
            sort=sort,
            order=order,
            search=search,
        )
    except GroupingError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    report["account"] = {"id": account.id, "name": account.name}
    report["model_label"] = model_label(model)
    report["period"] = period_dict(period_r)
    report["bases"] = [base_dict(b) for b in bases]
    return report


@router.get("/grouped/export.csv")
def grouped_export(
    _: CurrentUser,
    db: DbSession,
    account_id: int | None = Query(default=None),
    period: str = Query(default="week"),
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
    base: str = Query(default="default"),
    base_from: date | None = Query(default=None),
    base_to: date | None = Query(default=None),
    model: str = Query(default="last"),
    group_by: str = Query(default="campaign"),
    sort: str = Query(default="cost"),
    order: str = Query(default="desc"),
    search: str | None = Query(default=None),
) -> Response:
    validate_model(model)
    account = _require_account(db, account_id)
    period_r, bases = period_and_bases(period, date_from, date_to, base, base_from, base_to)
    try:
        grouping_keys = parse_groupings(group_by)
        report = build_grouped_report(
            db,
            account.id,
            period_r,
            bases,
            model,
            grouping_keys,
            page=1,
            page_size=0,
            sort=sort,
            order=order,
            search=search,
        )
    except GroupingError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    report["model_label"] = model_label(model)
    content = grouped_report_csv(report)
    filename = (
        f"grouped_{'_'.join(grouping_keys)}_{period_r.start.isoformat()}_{period_r.end.isoformat()}.csv"
    )
    return Response(
        content=content,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


# ---------------------------------------------------------------------------
# Slice report
# ---------------------------------------------------------------------------


@router.get("/slices")
def slices_report(
    _: CurrentUser,
    db: DbSession,
    account_id: int | None = Query(default=None),
    period: str = Query(default="week"),
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
    base: str = Query(default="default"),
    base_from: date | None = Query(default=None),
    base_to: date | None = Query(default=None),
    model: str = Query(default="last"),
    slices: str = Query(default="social"),
    campaign_ext: str | None = Query(default=None),
) -> dict:
    validate_model(model)
    account = _require_account(db, account_id)
    period_r, bases = period_and_bases(period, date_from, date_to, base, base_from, base_to)
    try:
        slice_list = parse_slices(slices)
    except SliceError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    report = slice_report(db, account.id, period_r, bases, model, slice_list, campaign_ext=campaign_ext)
    report["account"] = {"id": account.id, "name": account.name}
    report["model_label"] = model_label(model)
    return report


@router.get("/slices/export.csv")
def slices_export(
    _: CurrentUser,
    db: DbSession,
    account_id: int | None = Query(default=None),
    period: str = Query(default="week"),
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
    base: str = Query(default="default"),
    base_from: date | None = Query(default=None),
    base_to: date | None = Query(default=None),
    model: str = Query(default="last"),
    slices: str = Query(default="social"),
    campaign_ext: str | None = Query(default=None),
) -> Response:
    validate_model(model)
    account = _require_account(db, account_id)
    period_r, bases = period_and_bases(period, date_from, date_to, base, base_from, base_to)
    try:
        slice_list = parse_slices(slices)
    except SliceError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    report = slice_report(db, account.id, period_r, bases, model, slice_list, campaign_ext=campaign_ext)
    content = slices_csv(report)
    filename = f"slices_{'_'.join(slice_list)}_{period_r.start.isoformat()}_{period_r.end.isoformat()}.csv"
    return Response(
        content=content,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


# ---------------------------------------------------------------------------
# Associated conversions report
# ---------------------------------------------------------------------------


@router.get("/associated")
def associated_report_endpoint(
    _: CurrentUser,
    db: DbSession,
    account_id: int | None = Query(default=None),
    period: str = Query(default="week"),
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
    model: str = Query(default="last"),
) -> dict:
    validate_model(model)
    account = _require_account(db, account_id)
    period_r, _ = period_and_bases(period, date_from, date_to, "default")
    report = associated_report(db, account.id, period_r, model=model)
    report["account"] = {"id": account.id, "name": account.name}
    report["model_label"] = model_label(model)
    return report


@router.get("/associated/export.csv")
def associated_export(
    _: CurrentUser,
    db: DbSession,
    account_id: int | None = Query(default=None),
    period: str = Query(default="week"),
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
    model: str = Query(default="last"),
) -> Response:
    validate_model(model)
    account = _require_account(db, account_id)
    period_r, _ = period_and_bases(period, date_from, date_to, "default")
    report = associated_report(db, account.id, period_r, model=model)
    content = associated_csv(report)
    filename = f"associated_{period_r.start.isoformat()}_{period_r.end.isoformat()}.csv"
    return Response(
        content=content,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
