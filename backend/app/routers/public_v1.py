"""Public read-only REST API v1 (T-021).

- Base path: /v1
- Auth: Authorization: Bearer <API token> (issued by admin in settings)
- Only aggregated reports, insights and weekly summary; raw data is never exposed.
- Unified error format: {"error": {"code": "...", "message": "...", "details": ...}}
- Rate limit: API_RATE_LIMIT_PER_MINUTE requests per minute per token.
"""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import get_db
from ..models import ATTRIBUTION_MODEL_LABELS, ATTRIBUTION_MODELS, ApiToken
from ..security import hash_api_token
from ..services.analytics import campaign_detail, get_account_or_none
from ..services.associated import associated_report
from ..services.comparison import ComparisonError
from ..services.grouped_report import GroupingError, build_grouped_report, parse_groupings
from ..services.metrics import CHART_METRICS, DASHBOARD_KPIS, METRICS, REPORT_METRICS
from ..services.ratelimit import limiter
from ..services.reports import build_campaign_report
from ..services.slices import SLICE_GROUPS, SliceError, parse_slices, slice_report
from ..services.weekly import get_or_generate_weekly_summary, weekly_summary_to_dict
from ..timeutil import naive_utcnow, today_msk
from .insights import query_insights
from .query_params import base_dict, metric_meta, model_label, period_and_bases, period_dict, validate_model

bearer_scheme = HTTPBearer(auto_error=False)

router = APIRouter(prefix="/v1", tags=["public-api-v1"])


def api_error(status_code: int, code: str, message: str, details=None, headers: dict | None = None) -> None:
    raise HTTPException(
        status_code=status_code,
        detail={"error": {"code": code, "message": message, "details": details}},
        headers=headers,
    )


def get_api_token(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: Session = Depends(get_db),
) -> ApiToken:
    if credentials is None or not credentials.credentials:
        api_error(
            401,
            "unauthorized",
            "Передайте API-токен в заголовке Authorization: Bearer <token>.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    token_hash = hash_api_token(credentials.credentials)
    token = db.scalars(select(ApiToken).where(ApiToken.token_hash == token_hash)).first()
    if token is None:
        api_error(401, "unauthorized", "Неверный API-токен.", headers={"WWW-Authenticate": "Bearer"})
    if not token.is_active:
        api_error(401, "token_revoked", "API-токен отозван. Создайте новый токен в настройках.")
    settings = get_settings()
    allowed, remaining, retry_after = limiter.check(f"token:{token.id}", int(settings.api_rate_limit_per_minute))
    request.state.rate_limit = {
        "limit": int(settings.api_rate_limit_per_minute),
        "remaining": remaining,
        "retry_after": retry_after,
    }
    if not allowed:
        api_error(
            429,
            "rate_limited",
            "Превышен лимит запросов. Повторите запрос позже.",
            details={"limit_per_minute": int(settings.api_rate_limit_per_minute), "retry_after_seconds": round(retry_after, 1)},
            headers={"Retry-After": str(max(1, int(retry_after + 0.999)))},
        )
    token.last_used_at = naive_utcnow()
    token.request_count = int(token.request_count or 0) + 1
    db.commit()
    request.state.api_token_id = token.id
    request.state.api_token_name = token.name
    return token


def _account_or_error(db: Session, account_id: int | None):
    account = get_account_or_none(db, account_id)
    if account is None:
        api_error(404, "account_not_found", "Аккаунт не найден или ещё не подключён.")
    return account


def _safe_period_and_bases(*args, **kwargs):
    try:
        return period_and_bases(*args, **kwargs)
    except HTTPException as exc:
        api_error(422, "validation_error", str(exc.detail))
    except ComparisonError as exc:  # pragma: no cover - defensive
        api_error(422, "validation_error", str(exc))


@router.get("/accounts", summary="Подключённые аккаунты")
def v1_accounts(_: ApiToken = Depends(get_api_token), db: Session = Depends(get_db)) -> dict:
    from .meta import accounts_simple

    return {"data": accounts_simple(db)}  # type: ignore[arg-type]


@router.get("/reports/campaigns", summary="Отчёт по кампаниям с динамикой")
def v1_campaigns(
    _: ApiToken = Depends(get_api_token),
    db: Session = Depends(get_db),
    account_id: int | None = Query(default=None, description="ID аккаунта; по умолчанию первый подключённый"),
    period: str = Query(default="week", description="week | last_week | custom"),
    date_from: date | None = Query(default=None, description="Начало произвольного периода (YYYY-MM-DD)"),
    date_to: date | None = Query(default=None, description="Конец произвольного периода (YYYY-MM-DD), не позже вчера"),
    base: str = Query(
        default="default",
        description="default | previous_equal | previous_week | previous_month_avg | custom",
    ),
    base_from: date | None = Query(default=None),
    base_to: date | None = Query(default=None),
    model: str = Query(default="last", description="last | cross_device_last_significant | cross_device_first | automatic"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=100),
    sort: str = Query(default="cost"),
    order: str = Query(default="desc"),
    search: str | None = Query(default=None),
) -> dict:
    try:
        validate_model(model)
    except HTTPException as exc:
        api_error(422, "validation_error", str(exc.detail))
    account = _account_or_error(db, account_id)
    period_r, bases = _safe_period_and_bases(period, date_from, date_to, base, base_from, base_to)
    report = build_campaign_report(
        db, account.id, period_r, bases, model, page=page, page_size=page_size, sort=sort, order=order, search=search
    )
    return {
        "data": report["rows"],
        "pagination": report["pagination"],
        "meta": {
            "account": {"id": account.id, "name": account.name},
            "period": period_dict(period_r),
            "bases": [base_dict(b) for b in bases],
            "model": model,
            "model_label": model_label(model),
            "metric_keys": report["metric_keys"],
            "metrics": report["metrics_meta"],
            "sort": report["sort"],
            "order": report["order"],
            "search": report["search"],
        },
    }


@router.get("/reports/campaigns/{campaign_ext}/items", summary="Детализация кампании до групп и объявлений")
def v1_campaign_items(
    campaign_ext: str,
    _: ApiToken = Depends(get_api_token),
    db: Session = Depends(get_db),
    account_id: int | None = Query(default=None),
    period: str = Query(default="week"),
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
    base: str = Query(default="default"),
    base_from: date | None = Query(default=None),
    base_to: date | None = Query(default=None),
    model: str = Query(default="last"),
) -> dict:
    try:
        validate_model(model)
    except HTTPException as exc:
        api_error(422, "validation_error", str(exc.detail))
    account = _account_or_error(db, account_id)
    period_r, bases = _safe_period_and_bases(period, date_from, date_to, base, base_from, base_to)
    detail = campaign_detail(db, account.id, campaign_ext, period_r, bases)
    return {
        "data": detail,
        "meta": {
            "account": {"id": account.id, "name": account.name},
            "period": period_dict(period_r),
            "bases": [base_dict(b) for b in bases],
            "note": "Детализация до групп и объявлений содержит метрики Директа: Метрика собирает статистику только по кампаниям.",
        },
    }


@router.get("/reports/grouped", summary="Отчёт с настраиваемыми группировками и вложенностью")
def v1_grouped(
    _: ApiToken = Depends(get_api_token),
    db: Session = Depends(get_db),
    account_id: int | None = Query(default=None, description="ID аккаунта; по умолчанию первый подключённый"),
    period: str = Query(default="week", description="week | last_week | custom"),
    date_from: date | None = Query(default=None, description="Начало произвольного периода (YYYY-MM-DD)"),
    date_to: date | None = Query(default=None, description="Конец произвольного периода (YYYY-MM-DD), не позже вчера"),
    base: str = Query(
        default="default",
        description="default | previous_equal | previous_week | previous_month_avg | custom",
    ),
    base_from: date | None = Query(default=None),
    base_to: date | None = Query(default=None),
    model: str = Query(default="last", description="last | cross_device_last_significant | cross_device_first | automatic"),
    group_by: str = Query(
        default="campaign",
        description="Группировки через запятую в порядке вложенности: campaign, group, ad (до 3)",
    ),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=100),
    sort: str = Query(default="cost", description="Ключ метрики или label (сортировка по названию)"),
    order: str = Query(default="desc", description="desc | asc"),
    search: str | None = Query(default=None, description="Поиск по названию или ID на выбранных уровнях"),
) -> dict:
    try:
        validate_model(model)
    except HTTPException as exc:
        api_error(422, "validation_error", str(exc.detail))
    account = _account_or_error(db, account_id)
    period_r, bases = _safe_period_and_bases(period, date_from, date_to, base, base_from, base_to)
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
        api_error(422, "validation_error", str(exc))
    return {
        "data": report["rows"],
        "pagination": report["pagination"],
        "meta": {
            "account": {"id": account.id, "name": account.name},
            "period": period_dict(period_r),
            "bases": [base_dict(b) for b in bases],
            "model": model,
            "model_label": model_label(model),
            "groupings": report["groupings"],
            "grouping_keys": report["grouping_keys"],
            "metric_scope": report["metric_scope"],
            "note": report["note"],
            "metric_keys": report["metric_keys"],
            "metrics": report["metrics_meta"],
            "sort": report["sort"],
            "order": report["order"],
            "search": report["search"],
            "total_nodes": report["total_nodes"],
        },
    }


@router.get("/reports/slices", summary="Отчёт по срезам")
def v1_slices(
    _: ApiToken = Depends(get_api_token),
    db: Session = Depends(get_db),
    account_id: int | None = Query(default=None),
    period: str = Query(default="week"),
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
    base: str = Query(default="default"),
    base_from: date | None = Query(default=None),
    base_to: date | None = Query(default=None),
    model: str = Query(default="last"),
    slices: str = Query(default="social", description="До 3 срезов через запятую: social, device, income, geo"),
    campaign_ext: str | None = Query(default=None),
) -> dict:
    try:
        validate_model(model)
    except HTTPException as exc:
        api_error(422, "validation_error", str(exc.detail))
    account = _account_or_error(db, account_id)
    period_r, bases = _safe_period_and_bases(period, date_from, date_to, base, base_from, base_to)
    try:
        slice_list = parse_slices(slices)
    except SliceError as exc:
        api_error(422, "validation_error", str(exc))
    report = slice_report(db, account.id, period_r, bases, model, slice_list, campaign_ext=campaign_ext)
    return {
        "data": report["rows"],
        "meta": {
            "account": {"id": account.id, "name": account.name},
            "period": report["period"],
            "bases": report["bases"],
            "slices": report["slices"],
            "dimensions": report["dimensions"],
            "model": model,
            "model_label": model_label(model),
            "metric_scope": report["metric_scope"],
            "metric_keys": report["metric_keys"],
            "metrics": report["metrics_meta"],
            "note": report.get("note"),
            "warnings": report.get("warnings", []),
            "slice_groups": report.get("slice_groups", []),
            "truncated": report.get("truncated", False),
        },
    }


@router.get("/reports/associated", summary="Ассоциированные конверсии")
def v1_associated(
    _: ApiToken = Depends(get_api_token),
    db: Session = Depends(get_db),
    account_id: int | None = Query(default=None),
    period: str = Query(default="week"),
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
    model: str = Query(default="last"),
) -> dict:
    try:
        validate_model(model)
    except HTTPException as exc:
        api_error(422, "validation_error", str(exc.detail))
    account = _account_or_error(db, account_id)
    period_r, _ = _safe_period_and_bases(period, date_from, date_to, "default")
    report = associated_report(db, account.id, period_r, model=model)
    return {
        "data": report["rows"],
        "totals": report["totals"],
        "meta": {
            "account": {"id": account.id, "name": account.name},
            "period": report["period"],
            "model": model,
            "model_label": model_label(model),
            "methodology": report["methodology"],
        },
    }


@router.get("/insights", summary="Выводы-инсайты")
def v1_insights(
    _: ApiToken = Depends(get_api_token),
    db: Session = Depends(get_db),
    account_id: int | None = Query(default=None),
    severity: str | None = Query(default=None, description="critical, warning, positive (через запятую)"),
    entity_type: str | None = Query(default=None, description="account | campaign"),
    campaign_ext: str | None = Query(default=None),
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
    sort: str = Query(default="severity"),
) -> dict:
    data = query_insights(
        db,
        account_id=account_id,
        severity=severity,
        entity_type=entity_type,
        campaign_ext=campaign_ext,
        date_from=date_from,
        date_to=date_to,
        sort=sort,
    )
    return {
        "data": data["items"],
        "meta": {"account": data["account"], "counts": data["counts"], "sort": sort},
    }


@router.get("/weekly-summary", summary="Недельный вывод «Динамика за неделю»")
def v1_weekly_summary(
    _: ApiToken = Depends(get_api_token),
    db: Session = Depends(get_db),
    account_id: int | None = Query(default=None),
    model: str = Query(default="last"),
) -> dict:
    try:
        validate_model(model)
    except HTTPException as exc:
        api_error(422, "validation_error", str(exc.detail))
    account = _account_or_error(db, account_id)
    item = get_or_generate_weekly_summary(db, account.id, today=today_msk(), model=model)
    data = weekly_summary_to_dict(item)
    return {
        "data": data,
        "meta": {
            "account": {"id": account.id, "name": account.name},
            "model": model,
            "model_label": model_label(model),
        },
    }


@router.get("/meta/metrics", summary="Справочник метрик")
def v1_metrics(_: ApiToken = Depends(get_api_token)) -> dict:
    data = []
    for key in METRICS:
        item = metric_meta([key])[key]
        item["description"] = METRICS[key].description
        data.append(item)
    return {
        "data": data,
        "meta": {
            "dashboard_kpis": list(DASHBOARD_KPIS),
            "report_metrics": list(REPORT_METRICS),
            "chart_metrics": list(CHART_METRICS),
        },
    }


@router.get("/meta/attribution-models", summary="Модели атрибуции")
def v1_models(_: ApiToken = Depends(get_api_token)) -> dict:
    return {
        "data": [{"key": m, "label": ATTRIBUTION_MODEL_LABELS[m], "default": m == "last"} for m in ATTRIBUTION_MODELS]
    }


@router.get("/meta/slices", summary="Справочник срезов")
def v1_slice_groups(_: ApiToken = Depends(get_api_token)) -> dict:
    return {"data": [{"key": k, **v} for k, v in SLICE_GROUPS.items()]}
