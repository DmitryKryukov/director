"""Коннектор Яндекс Директа: структура аккаунта и статистика в сырые таблицы.

Загружает:
- структуру: кампании → группы объявлений → объявления (``Campaign``,
  ``AdGroup``, ``Ad``);
- статистику по дням (``DirectStatDaily``) на уровнях campaign / group / ad;
- конверсии по целям и моделям атрибуции (``DirectGoalStat``) на уровне
  кампаний — с поддержкой срезов;
- срезы: пол/возраст, платёжеспособность (``IncomeGrade``), устройства
  (``Device``, ``MobilePlatform``), гео (``LocationOfPresenceName`` →
  ``geo_region``).

Все данные пишутся идемпотентным ``bulk_upsert``. При синхронизации периода
(``replace=True``) строки за этот период по затронутой области удаляются перед
вставкой — так учитываются ретроспективные изменения и удалённые в API строки.
Границы периода — календарные дни в Europe/Moscow (API Директа отдаёт ``Date``
в часовом поясе аккаунта, для РФ это МСК).

Коннектор не знает о сети: он принимает ``client`` с методами
``DirectApiClient`` (``get_campaigns``, ``get_ad_groups``, ``get_ads``,
``get_report``), поэтому легко тестируется на фикстурах ответов API.
"""

from __future__ import annotations

import hashlib
import logging
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

import httpx
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ..config import Settings
from ..models import (
    ATTRIBUTION_MODELS,
    DIM_COLUMNS,
    Ad,
    AdAccount,
    AdGroup,
    Campaign,
    Connection,
    DirectGoalStat,
    DirectStatDaily,
    MetricaCounter,
    MetricaGoal,
)
from ..timeutil import naive_utcnow
from .connector_common import (
    bulk_upsert,
    normalize_age,
    normalize_device_type,
    normalize_gender,
    normalize_geo_region,
    normalize_income_grade,
    normalize_mobile_platform,
    parse_date_value,
    parse_int,
    parse_number,
    resolve_period,
)

logger = logging.getLogger(__name__)

LEVEL_CAMPAIGN = "campaign"
LEVEL_GROUP = "group"
LEVEL_AD = "ad"
DIRECT_LEVELS: tuple[str, ...] = (LEVEL_CAMPAIGN, LEVEL_GROUP, LEVEL_AD)

DIRECT_STAT_CONFLICT_COLS: tuple[str, ...] = (
    "account_id",
    "level",
    "campaign_ext",
    "group_ext",
    "ad_ext",
    "stat_date",
    *DIM_COLUMNS,
)
DIRECT_STAT_UPDATE_COLS: tuple[str, ...] = (
    "campaign_name",
    "group_name",
    "ad_name",
    "impressions",
    "clicks",
    "cost",
)
DIRECT_GOAL_CONFLICT_COLS: tuple[str, ...] = (
    "account_id",
    "campaign_ext",
    "stat_date",
    "goal_key",
    "attribution_model",
    *DIM_COLUMNS,
)
DIRECT_GOAL_UPDATE_COLS: tuple[str, ...] = (
    "campaign_name",
    "goal_name",
    "conversions",
    "conversion_rate",
    "cost_per_conversion",
    "revenue",
    "roi",
)

GOAL_METRIC_PREFIXES: tuple[str, ...] = (
    "Conversions",
    "ConversionRate",
    "CostPerConversion",
    "Revenue",
    "GoalsRoi",
)
GOAL_METRIC_PREFIXES_NO_REVENUE: tuple[str, ...] = (
    "Conversions",
    "ConversionRate",
    "CostPerConversion",
)

# Варианты моделей атрибуции в полях отчётов Директа (старые и новые) →
# канонические модели продукта. Старые модели с 25.06.2026 возвращаются
# API как ближайшие аналоги (см. context/data.md).
_MODEL_SUFFIX_ALIASES: dict[str, str] = {
    "cross_device_last_significant": "cross_device_last_significant",
    "crossdevicelastsignificant": "cross_device_last_significant",
    "last_significant": "cross_device_last_significant",
    "lastsign": "cross_device_last_significant",
    "cross_device_first": "cross_device_first",
    "crossdevicefirst": "cross_device_first",
    "first": "cross_device_first",
    "firstclick": "cross_device_first",
    "first_click": "cross_device_first",
    "automatic": "automatic",
    "auto": "automatic",
    "last": "last",
    "lastclick": "last",
    "last_click": "last",
}
_SORTED_MODEL_SUFFIXES = sorted(_MODEL_SUFFIX_ALIASES.keys(), key=len, reverse=True)


def normalize_attribution_model(value: Any) -> str | None:
    """Приводит название модели атрибуции Директа к канонической модели продукта."""
    if value is None:
        return None
    key = str(value).strip().lower()
    if not key:
        return None
    if key in ATTRIBUTION_MODELS:
        return key
    return _MODEL_SUFFIX_ALIASES.get(key)


def parse_goal_metric_field(field_name: str) -> tuple[str, str, str] | None:
    """Разбирает поле вида ``Conversions_<goal>_<model>``.

    Возвращает ``(metric_prefix, goal_key, canonical_model)`` или ``None``.
    """
    for prefix in GOAL_METRIC_PREFIXES:
        marker = prefix + "_"
        if not field_name.startswith(marker):
            continue
        rest = field_name[len(marker):]
        lowered = rest.lower()
        for suffix in _SORTED_MODEL_SUFFIXES:
            tail = "_" + suffix
            if lowered.endswith(tail) and len(rest) > len(tail):
                goal_key = rest[: -len(tail)]
                model = _MODEL_SUFFIX_ALIASES[suffix]
                if goal_key and model:
                    return prefix, goal_key, model
    return None


@dataclass(frozen=True)
class SliceSpec:
    """Набор полей-срезов, запрашиваемых одним отчётом."""

    key: str
    fields: tuple[str, ...]


SLICE_SPECS: tuple[SliceSpec, ...] = (
    SliceSpec("demographics", ("Gender", "Age")),
    SliceSpec("income", ("IncomeGrade",)),
    SliceSpec("device", ("Device", "MobilePlatform")),
    SliceSpec("geo", ("LocationOfPresenceName",)),
)

_EMPTY_DIMS: dict[str, str] = {col: "" for col in DIM_COLUMNS}

_LEVEL_ID_FIELDS: dict[str, tuple[str, ...]] = {
    LEVEL_CAMPAIGN: ("CampaignId", "CampaignName"),
    LEVEL_GROUP: ("CampaignId", "CampaignName", "AdGroupId", "AdGroupName"),
    LEVEL_AD: ("CampaignId", "CampaignName", "AdGroupId", "AdGroupName", "AdId"),
}

_BASE_METRIC_FIELDS: tuple[str, ...] = ("Impressions", "Clicks", "Cost")


@dataclass
class DirectStructureResult:
    campaigns: int = 0
    groups: int = 0
    ads: int = 0


@dataclass
class DirectSyncSummary:
    period_start: date | None = None
    period_end: date | None = None
    campaigns: int = 0
    groups: int = 0
    ads: int = 0
    daily_rows: int = 0
    goal_rows: int = 0
    reports_requested: int = 0
    goals: int = 0

    def as_dict(self) -> dict[str, Any]:
        return {
            "period_start": self.period_start.isoformat() if self.period_start else None,
            "period_end": self.period_end.isoformat() if self.period_end else None,
            "campaigns": self.campaigns,
            "groups": self.groups,
            "ads": self.ads,
            "daily_rows": self.daily_rows,
            "goal_rows": self.goal_rows,
            "reports_requested": self.reports_requested,
            "goals": self.goals,
        }


def build_report_definition(
    *,
    report_name: str,
    start: date,
    end: date,
    field_names: Sequence[str],
    report_type: str = "CUSTOM_REPORT",
) -> dict[str, Any]:
    """Формирует параметры запроса отчёта Reports API Директа."""
    return {
        "SelectionCriteria": {"DateFrom": start.isoformat(), "DateTo": end.isoformat()},
        "FieldNames": list(field_names),
        "ReportName": report_name[:255],
        "ReportType": report_type,
        "DateRangeType": "CUSTOM_DATE",
        "Format": "TSV",
        "IncludeVAT": "YES",
        "IncludeDiscount": "NO",
    }


def _report_name(kind: str, level: str, start: date, end: date, fields: Sequence[str]) -> str:
    digest = hashlib.md5(",".join(fields).encode("utf-8")).hexdigest()[:8]
    return f"direct_{kind}_{level}_{start:%Y%m%d}_{end:%Y%m%d}_{digest}"


def _normalize_goals(goals: Any) -> list[tuple[str, str]]:
    """Приводит цели к списку ``(goal_key, goal_name)`` без дублей."""
    result: list[tuple[str, str]] = []
    seen: set[str] = set()

    def add(key: Any, name: Any) -> None:
        key_str = str(key).strip() if key is not None else ""
        if not key_str or key_str in seen:
            return
        seen.add(key_str)
        result.append((key_str, str(name).strip() if name else key_str))

    if not goals:
        return result
    if isinstance(goals, Mapping):
        for key, name in goals.items():
            add(key, name)
        return result
    for item in goals:
        if isinstance(item, Mapping):
            add(item.get("key") or item.get("id") or item.get("goal_key"),
                item.get("name") or item.get("goal_name"))
        elif isinstance(item, (tuple, list)) and len(item) >= 2:
            add(item[0], item[1])
        elif isinstance(item, (tuple, list)) and len(item) == 1:
            add(item[0], item[0])
        else:
            add(item, item)
    return result


def _normalize_models(models: Sequence[str] | None) -> list[str]:
    if not models:
        return list(ATTRIBUTION_MODELS)
    result: list[str] = []
    for model in models:
        canonical = normalize_attribution_model(model)
        if canonical is None:
            raise ValueError(f"Неизвестная модель атрибуции: {model}.")
        if canonical not in result:
            result.append(canonical)
    return result


def _dims_for_slice(slice_key: str, row: Mapping[str, Any], dims: dict[str, str]) -> None:
    if slice_key == "demographics":
        dims["gender"] = normalize_gender(row.get("Gender"))
        dims["age"] = normalize_age(row.get("Age"))
    elif slice_key == "income":
        dims["income_grade"] = normalize_income_grade(row.get("IncomeGrade"))
    elif slice_key == "device":
        dims["device_type"] = normalize_device_type(row.get("Device"))
        dims["mobile_platform"] = normalize_mobile_platform(row.get("MobilePlatform"))
    elif slice_key == "geo":
        dims["geo_region"] = normalize_geo_region(row.get("LocationOfPresenceName"))


@dataclass
class _StructureMaps:
    campaign_names: dict[str, str]
    group_names: dict[tuple[str, str], str]
    ad_names: dict[tuple[str, str, str], str]


class DirectConnector:
    """Загрузка структуры и статистики Директа в БД.

    ``client`` можно передать явно (например, :class:`DirectApiClient` с
    ``MockTransport`` или фейк для тестов). Если ``client`` не передан,
    коннектор лениво создаёт :class:`DirectApiClient` из OAuth-подключения
    аккаунта (``account.connection``), автоматически обновляя токен при
    необходимости.
    """

    def __init__(
        self,
        client: Any | None = None,
        *,
        goal_names: Mapping[str, str] | None = None,
        goals_per_report: int = 5,
        transport: httpx.BaseTransport | None = None,
        settings: Settings | None = None,
        sleep: Callable[[float], None] = time.sleep,
        logger_: logging.Logger | None = None,
    ) -> None:
        self.client = client
        self.goal_names: dict[str, str] = dict(goal_names or {})
        self.goals_per_report = max(1, int(goals_per_report))
        self._transport = transport
        self._settings = settings
        self._sleep = sleep
        self._auto_client: Any | None = None
        self._auto_client_connection_id: int | None = None
        self.log = logger_ or logger

    def _resolve_client(self, session: Session, account: AdAccount) -> Any:
        """Возвращает API-клиент: переданный явно или созданный по токену подключения."""
        if self.client is not None:
            return self.client
        connection = session.get(Connection, account.connection_id)
        if connection is None:
            raise ValueError("Не найдено OAuth-подключение Директа для аккаунта. Переподключите аккаунт.")
        if self._auto_client is not None and self._auto_client_connection_id == connection.id:
            return self._auto_client
        from .direct_client import DirectApiClient
        from .yandex_oauth import YandexOAuthService

        oauth = YandexOAuthService(settings=self._settings, transport=self._transport, sleep=self._sleep)
        try:
            access_token = oauth.get_access_token(session, connection)
        finally:
            oauth.close()
        self._auto_client = DirectApiClient(
            access_token,
            transport=self._transport,
            settings=self._settings,
            sleep=self._sleep,
        )
        self._auto_client_connection_id = connection.id
        return self._auto_client

    # ------------------------------------------------------------ structure

    def sync_structure(self, session: Session, account: AdAccount) -> DirectStructureResult:
        """Загружает кампании, группы и объявления аккаунта (идемпотентно)."""
        result = DirectStructureResult()
        client = self._resolve_client(session, account)

        campaigns_raw = client.get_campaigns() or []
        campaign_rows: list[dict[str, Any]] = []
        for item in campaigns_raw:
            ext_id = str(item.get("Id") or "").strip()
            if not ext_id:
                continue
            campaign_rows.append(
                {
                    "account_id": account.id,
                    "external_id": ext_id,
                    "name": str(item.get("Name") or f"Кампания {ext_id}")[:500],
                    "campaign_type": str(item.get("Type") or "TEXT")[:32],
                    "state": str(item.get("State") or "ON")[:32],
                    "status": str(item.get("Status") or "ACCEPTED")[:32],
                    "start_date": parse_date_value(item.get("StartDate")),
                }
            )
        if campaign_rows:
            bulk_upsert(
                session,
                Campaign,
                campaign_rows,
                conflict_cols=["account_id", "external_id"],
                update_cols=["name", "campaign_type", "state", "status", "start_date"],
            )
        result.campaigns = len(campaign_rows)
        session.flush()

        campaign_ids = dict(
            session.execute(
                select(Campaign.external_id, Campaign.id).where(Campaign.account_id == account.id)
            ).all()
        )

        groups_raw = client.get_ad_groups() or []
        group_rows: list[dict[str, Any]] = []
        for item in groups_raw:
            ext_id = str(item.get("Id") or "").strip()
            campaign_ext = str(item.get("CampaignId") or "").strip()
            if not ext_id or campaign_ext not in campaign_ids:
                if ext_id:
                    self.log.warning("Группа %s пропущена: кампания %s не найдена", ext_id, campaign_ext)
                continue
            group_rows.append(
                {
                    "campaign_id": campaign_ids[campaign_ext],
                    "external_id": ext_id,
                    "name": str(item.get("Name") or f"Группа {ext_id}")[:500],
                    "state": str(item.get("State") or "ON")[:32],
                    "status": str(item.get("Status") or "ACCEPTED")[:32],
                }
            )
        if group_rows:
            bulk_upsert(
                session,
                AdGroup,
                group_rows,
                conflict_cols=["campaign_id", "external_id"],
                update_cols=["name", "state", "status"],
            )
        result.groups = len(group_rows)
        session.flush()

        group_pairs = session.execute(
            select(Campaign.external_id, AdGroup.external_id, AdGroup.id)
            .join(Campaign, AdGroup.campaign_id == Campaign.id)
            .where(Campaign.account_id == account.id)
        ).all()
        group_ids: dict[tuple[str, str], int] = {(str(c_ext), str(g_ext)): gid for c_ext, g_ext, gid in group_pairs}
        group_ids_by_ext: dict[str, int] = {str(g_ext): gid for _, g_ext, gid in group_pairs}

        ads_raw = client.get_ads() or []
        ad_rows: list[dict[str, Any]] = []
        for item in ads_raw:
            ext_id = str(item.get("Id") or "").strip()
            group_ext = str(item.get("AdGroupId") or "").strip()
            campaign_ext = str(item.get("CampaignId") or "").strip()
            if not ext_id:
                continue
            group_id = group_ids.get((campaign_ext, group_ext)) if campaign_ext else None
            if group_id is None:
                group_id = group_ids_by_ext.get(group_ext)
            if group_id is None:
                self.log.warning("Объявление %s пропущено: группа %s не найдена", ext_id, group_ext)
                continue
            ad_rows.append(
                {
                    "group_id": group_id,
                    "external_id": ext_id,
                    "name": _extract_ad_name(item, ext_id)[:500],
                    "state": str(item.get("State") or "ON")[:32],
                    "status": str(item.get("Status") or "ACCEPTED")[:32],
                }
            )
        if ad_rows:
            bulk_upsert(
                session,
                Ad,
                ad_rows,
                conflict_cols=["group_id", "external_id"],
                update_cols=["name", "state", "status"],
            )
        result.ads = len(ad_rows)
        session.commit()
        return result

    def _load_structure_maps(self, session: Session, account_id: int) -> _StructureMaps:
        campaign_names: dict[str, str] = {}
        for c_ext, name in session.execute(
            select(Campaign.external_id, Campaign.name).where(Campaign.account_id == account_id)
        ).all():
            campaign_names[str(c_ext)] = name or ""
        group_names: dict[tuple[str, str], str] = {}
        ad_names: dict[tuple[str, str, str], str] = {}
        rows = session.execute(
            select(Campaign.external_id, AdGroup.external_id, AdGroup.name, Ad.id, Ad.external_id, Ad.name)
            .join(AdGroup, AdGroup.campaign_id == Campaign.id)
            .outerjoin(Ad, Ad.group_id == AdGroup.id)
            .where(Campaign.account_id == account_id)
        ).all()
        for c_ext, g_ext, g_name, ad_pk, a_ext, a_name in rows:
            group_names[(str(c_ext), str(g_ext))] = g_name or ""
            if ad_pk is not None and a_ext is not None:
                ad_names[(str(c_ext), str(g_ext), str(a_ext))] = a_name or ""
        return _StructureMaps(campaign_names=campaign_names, group_names=group_names, ad_names=ad_names)

    # ---------------------------------------------------------- daily stats

    @staticmethod
    def _fetch_report(client: Any, definition: Mapping[str, Any]) -> Any:
        report = client.get_report(definition)
        if report is None:
            return []
        return list(getattr(report, "rows", report) or [])

    def sync_daily_stats(
        self,
        session: Session,
        account: AdAccount,
        start: date | datetime | str,
        end: date | datetime | str,
        *,
        levels: Sequence[str] = DIRECT_LEVELS,
        include_slices: bool = True,
        replace: bool = True,
    ) -> int:
        """Загружает статистику по дням (показы, клики, расход) по уровням и срезам."""
        period = resolve_period(start, end)
        active_levels = [lvl for lvl in levels if lvl in DIRECT_LEVELS]
        if not active_levels:
            raise ValueError("Не указаны допустимые уровни статистики: campaign, group, ad.")
        maps = self._load_structure_maps(session, account.id)
        client = self._resolve_client(session, account)

        specs: list[SliceSpec | None] = [None]
        if include_slices:
            specs.extend(SLICE_SPECS)

        collected: dict[tuple[Any, ...], dict[str, Any]] = {}
        reports_requested = 0

        for level in active_levels:
            level_fields = list(_LEVEL_ID_FIELDS[level])
            for spec in specs:
                slice_fields = list(spec.fields) if spec else []
                fields = ["Date", *level_fields, *slice_fields, *_BASE_METRIC_FIELDS]
                kind = "base" if spec is None else spec.key
                definition = build_report_definition(
                    report_name=_report_name(kind, level, period.start, period.end, fields),
                    start=period.start,
                    end=period.end,
                    field_names=fields,
                )
                rows = self._fetch_report(client, definition)
                reports_requested += 1
                for raw_row in rows:
                    transformed = _transform_daily_row(raw_row, account.id, level, spec, maps)
                    if transformed is None:
                        continue
                    key = tuple(transformed[col] for col in DIRECT_STAT_CONFLICT_COLS)
                    existing = collected.get(key)
                    if existing is None:
                        collected[key] = transformed
                    else:
                        existing["impressions"] += transformed["impressions"]
                        existing["clicks"] += transformed["clicks"]
                        existing["cost"] += transformed["cost"]

        stat_rows = list(collected.values())
        if replace:
            self._delete_daily_scope(session, account.id, period.start, period.end, active_levels, include_slices)
        written = 0
        if stat_rows:
            written = bulk_upsert(
                session,
                DirectStatDaily,
                stat_rows,
                conflict_cols=DIRECT_STAT_CONFLICT_COLS,
                update_cols=DIRECT_STAT_UPDATE_COLS,
            )
        session.commit()
        self.log.info(
            "Директ: статистика по дням за %s–%s — строк %s (отчётов %s)",
            period.start, period.end, written, reports_requested,
        )
        return written

    @staticmethod
    def _delete_daily_scope(
        session: Session,
        account_id: int,
        start: date,
        end: date,
        levels: Sequence[str],
        include_slices: bool,
    ) -> None:
        stmt = delete(DirectStatDaily).where(
            DirectStatDaily.account_id == account_id,
            DirectStatDaily.stat_date >= start,
            DirectStatDaily.stat_date <= end,
            DirectStatDaily.level.in_(list(levels)),
        )
        if not include_slices:
            for col in DIM_COLUMNS:
                stmt = stmt.where(getattr(DirectStatDaily, col) == "")
        session.execute(stmt)

    # ----------------------------------------------------------- goal stats

    def sync_goal_stats(
        self,
        session: Session,
        account: AdAccount,
        start: date | datetime | str,
        end: date | datetime | str,
        goals: Any,
        *,
        models: Sequence[str] | None = None,
        include_slices: bool = True,
        include_revenue: bool = True,
        replace: bool = True,
    ) -> int:
        """Загружает конверсии по целям и моделям атрибуции на уровне кампаний."""
        period = resolve_period(start, end)
        goal_list = _normalize_goals(goals)
        model_list = _normalize_models(models)
        if not goal_list:
            self.log.info("Директ: цели для конверсионной статистики не заданы — пропускаем.")
            return 0
        client = self._resolve_client(session, account)
        maps = self._load_structure_maps(session, account.id)
        goal_name_map = {key: name for key, name in goal_list}
        for key, name in self.goal_names.items():
            goal_name_map.setdefault(str(key), name)

        specs: list[SliceSpec | None] = [None]
        if include_slices:
            specs.extend(SLICE_SPECS)

        collected: dict[tuple[Any, ...], dict[str, Any]] = {}
        reports_requested = 0
        chunk_size = self.goals_per_report

        for chunk_start in range(0, len(goal_list), chunk_size):
            goal_chunk = goal_list[chunk_start:chunk_start + chunk_size]
            goal_keys = [key for key, _ in goal_chunk]
            for spec in specs:
                slice_fields = list(spec.fields) if spec else []
                base_fields = ["Date", "CampaignId", "CampaignName", *slice_fields]
                metric_fields = _build_goal_metric_fields(goal_keys, model_list, include_revenue)
                fields = [*base_fields, *metric_fields]
                kind = "goals" if spec is None else f"goals_{spec.key}"
                definition = build_report_definition(
                    report_name=_report_name(kind, LEVEL_CAMPAIGN, period.start, period.end, fields),
                    start=period.start,
                    end=period.end,
                    field_names=fields,
                )
                try:
                    rows = self._fetch_report(client, definition)
                except Exception as exc:  # noqa: BLE001 - проверяем возможность fallback
                    if include_revenue and _is_field_related_error(exc):
                        self.log.warning(
                            "Директ отклонил поля Revenue/GoalsRoi (%s) — повторяем отчёт без выручки и ROI",
                            exc,
                        )
                        reduced_fields = [
                            *base_fields,
                            *_build_goal_metric_fields(goal_keys, model_list, False),
                        ]
                        definition = build_report_definition(
                            report_name=_report_name(
                                kind + "_nr", LEVEL_CAMPAIGN, period.start, period.end, reduced_fields
                            ),
                            start=period.start,
                            end=period.end,
                            field_names=reduced_fields,
                        )
                        rows = self._fetch_report(client, definition)
                    else:
                        raise
                reports_requested += 1
                _collect_goal_rows(
                    rows=rows,
                    collected=collected,
                    account_id=account.id,
                    goal_keys=goal_keys,
                    goal_name_map=goal_name_map,
                    models=model_list,
                    slice_spec=spec,
                    maps=maps,
                )

        goal_rows = list(collected.values())
        if replace:
            self._delete_goal_scope(session, account.id, period.start, period.end, model_list, include_slices)
        written = 0
        if goal_rows:
            written = bulk_upsert(
                session,
                DirectGoalStat,
                goal_rows,
                conflict_cols=DIRECT_GOAL_CONFLICT_COLS,
                update_cols=DIRECT_GOAL_UPDATE_COLS,
            )
        session.commit()
        self.log.info(
            "Директ: конверсии по %s целям × %s моделям за %s–%s — строк %s (отчётов %s)",
            len(goal_list), len(model_list), period.start, period.end, written, reports_requested,
        )
        return written

    @staticmethod
    def _delete_goal_scope(
        session: Session,
        account_id: int,
        start: date,
        end: date,
        models: Sequence[str],
        include_slices: bool,
    ) -> None:
        stmt = delete(DirectGoalStat).where(
            DirectGoalStat.account_id == account_id,
            DirectGoalStat.stat_date >= start,
            DirectGoalStat.stat_date <= end,
            DirectGoalStat.attribution_model.in_(list(models)),
        )
        if not include_slices:
            for col in DIM_COLUMNS:
                stmt = stmt.where(getattr(DirectGoalStat, col) == "")
        session.execute(stmt)

    # --------------------------------------------------------------- period

    def sync_period(
        self,
        session: Session,
        account: AdAccount,
        start: date | datetime | str,
        end: date | datetime | str,
        *,
        goals: Any = None,
        models: Sequence[str] | None = None,
        include_slices: bool = True,
        include_revenue: bool = True,
        replace: bool = True,
        sync_structure: bool = False,
    ) -> DirectSyncSummary:
        """Синхронизирует структуру (опционально) и статистику за период.

        ``goals`` — цели для конверсионной статистики: отображение
        ``{goal_key: goal_name}``, последовательность ``(key, name)`` или ключей.
        """
        period = resolve_period(start, end)
        summary = DirectSyncSummary(period_start=period.start, period_end=period.end)

        if sync_structure:
            structure = self.sync_structure(session, account)
            summary.campaigns = structure.campaigns
            summary.groups = structure.groups
            summary.ads = structure.ads

        summary.daily_rows = self.sync_daily_stats(
            session,
            account,
            period.start,
            period.end,
            include_slices=include_slices,
            replace=replace,
        )
        if goals is None:
            # Цели берём из справочника Метрики по счётчикам, привязанным к аккаунту.
            goals = self._load_linked_goals(session, account.id)
        goal_list = _normalize_goals(goals)
        summary.goals = len(goal_list)
        if goal_list:
            summary.goal_rows = self.sync_goal_stats(
                session,
                account,
                period.start,
                period.end,
                goal_list,
                models=models,
                include_slices=include_slices,
                include_revenue=include_revenue,
                replace=replace,
            )
        account.last_synced_at = naive_utcnow()
        session.commit()
        return summary

    @staticmethod
    def _load_linked_goals(session: Session, account_id: int) -> dict[str, str]:
        """Целевые цели Метрики по счётчикам, привязанным к аккаунту Директа."""
        counter_ids = list(
            session.execute(
                select(MetricaCounter.id).where(MetricaCounter.linked_ad_account_id == account_id)
            ).scalars()
        )
        if not counter_ids:
            return {}
        rows = session.execute(
            select(MetricaGoal.external_id, MetricaGoal.name)
            .where(
                MetricaGoal.counter_id.in_(counter_ids),
                MetricaGoal.is_target.is_(True),
                MetricaGoal.status != "deleted",
            )
            .order_by(MetricaGoal.id)
        ).all()
        result: dict[str, str] = {}
        for ext_id, name in rows:
            result.setdefault(str(ext_id), name or str(ext_id))
        return result

    def sync_account(
        self,
        session: Session,
        account: AdAccount,
        start: date | datetime | str,
        end: date | datetime | str,
        *,
        goals: Any = None,
        models: Sequence[str] | None = None,
        include_slices: bool = True,
        include_revenue: bool = True,
        replace: bool = True,
    ) -> DirectSyncSummary:
        """Синхронизация аккаунта: структура + статистика периода."""
        return self.sync_period(
            session,
            account,
            start,
            end,
            goals=goals,
            models=models,
            include_slices=include_slices,
            include_revenue=include_revenue,
            replace=replace,
            sync_structure=True,
        )


# ---------------------------------------------------------------------------
# Вспомогательные функции преобразования
# ---------------------------------------------------------------------------


def _extract_ad_name(item: Mapping[str, Any], fallback_id: str) -> str:
    for key in ("TextAd", "TextImageAd", "MobileAppAd", "DynamicTextAd", "CpmBannerAd"):
        creative = item.get(key)
        if isinstance(creative, Mapping):
            title = str(creative.get("Title") or "").strip()
            title2 = str(creative.get("Title2") or "").strip()
            if title and title2:
                return f"{title} — {title2}"
            if title:
                return title
            if creative.get("Name"):
                return str(creative["Name"])
    if item.get("Name"):
        return str(item["Name"])
    return f"Объявление {fallback_id}"


def _transform_daily_row(
    row: Mapping[str, Any],
    account_id: int,
    level: str,
    spec: SliceSpec | None,
    maps: _StructureMaps,
) -> dict[str, Any] | None:
    stat_date = parse_date_value(row.get("Date"))
    if stat_date is None:
        return None
    campaign_ext = str(row.get("CampaignId") or "").strip()
    if not campaign_ext:
        return None
    impressions = parse_int(row.get("Impressions"), 0)
    clicks = parse_int(row.get("Clicks"), 0)
    cost = parse_number(row.get("Cost")) or 0.0
    if impressions == 0 and clicks == 0 and cost == 0.0:
        return None

    group_ext = ""
    ad_ext = ""
    if level in (LEVEL_GROUP, LEVEL_AD):
        group_ext = str(row.get("AdGroupId") or "").strip()
    if level == LEVEL_AD:
        ad_ext = str(row.get("AdId") or "").strip()

    campaign_name = str(row.get("CampaignName") or maps.campaign_names.get(campaign_ext, ""))[:500]
    group_name = ""
    if level in (LEVEL_GROUP, LEVEL_AD):
        group_name = str(
            row.get("AdGroupName") or maps.group_names.get((campaign_ext, group_ext), "")
        )[:500]
    ad_name = ""
    if level == LEVEL_AD:
        ad_name = str(
            row.get("AdName") or maps.ad_names.get((campaign_ext, group_ext, ad_ext), "")
        )[:500]

    dims = dict(_EMPTY_DIMS)
    if spec is not None:
        _dims_for_slice(spec.key, row, dims)

    result: dict[str, Any] = {
        "account_id": account_id,
        "level": level,
        "campaign_ext": campaign_ext[:64],
        "campaign_name": campaign_name,
        "group_ext": group_ext[:64],
        "group_name": group_name,
        "ad_ext": ad_ext[:64],
        "ad_name": ad_name,
        "stat_date": stat_date,
        "impressions": impressions,
        "clicks": clicks,
        "cost": round(float(cost), 6),
    }
    result.update(dims)
    return result


def _build_goal_metric_fields(goal_keys: Sequence[str], models: Sequence[str], include_revenue: bool) -> list[str]:
    prefixes = GOAL_METRIC_PREFIXES if include_revenue else GOAL_METRIC_PREFIXES_NO_REVENUE
    fields: list[str] = []
    for goal_key in goal_keys:
        for model in models:
            for prefix in prefixes:
                fields.append(f"{prefix}_{goal_key}_{model}")
    return fields


def _is_field_related_error(exc: Exception) -> bool:
    code = getattr(exc, "code", None)
    if code in {4000, 5000, 8000}:
        return True
    text = str(exc).lower()
    return "field" in text or "поле" in text or "unknown" in text


def _collect_goal_rows(
    *,
    rows: Sequence[Mapping[str, Any]],
    collected: dict[tuple[Any, ...], dict[str, Any]],
    account_id: int,
    goal_keys: Sequence[str],
    goal_name_map: Mapping[str, str],
    models: Sequence[str],
    slice_spec: SliceSpec | None,
    maps: _StructureMaps,
) -> None:
    if not rows:
        return
    columns = list(rows[0].keys())
    column_by_metric: dict[tuple[str, str, str], str] = {}
    for column in columns:
        parsed = parse_goal_metric_field(column)
        if parsed is None:
            continue
        prefix, goal_key, model = parsed
        if model in models and goal_key in goal_keys:
            column_by_metric[(goal_key, model, prefix)] = column

    if not column_by_metric:
        return

    for row in rows:
        stat_date = parse_date_value(row.get("Date"))
        if stat_date is None:
            continue
        campaign_ext = str(row.get("CampaignId") or "").strip()
        if not campaign_ext:
            continue
        dims = dict(_EMPTY_DIMS)
        if slice_spec is not None:
            _dims_for_slice(slice_spec.key, row, dims)
        campaign_name = str(row.get("CampaignName") or maps.campaign_names.get(campaign_ext, ""))[:500]

        for goal_key in goal_keys:
            for model in models:
                def value(prefix: str, goal_key: str = goal_key, model: str = model, row: dict = row) -> float | None:
                    column = column_by_metric.get((goal_key, model, prefix))
                    if column is None:
                        return None
                    return parse_number(row.get(column))

                conversions_raw = value("Conversions")
                rate = value("ConversionRate")
                cpa = value("CostPerConversion")
                revenue_raw = value("Revenue")
                roi = value("GoalsRoi")
                if all(v is None for v in (conversions_raw, rate, cpa, revenue_raw, roi)):
                    continue
                conversions = float(conversions_raw or 0.0)
                revenue = float(revenue_raw or 0.0)
                if conversions <= 0.0 and revenue <= 0.0:
                    continue

                key = (
                    account_id,
                    campaign_ext,
                    stat_date,
                    goal_key,
                    model,
                    *(dims[col] for col in DIM_COLUMNS),
                )
                existing = collected.get(key)
                if existing is not None:
                    existing["conversions"] += conversions
                    existing["revenue"] += revenue
                    if rate is not None:
                        existing["conversion_rate"] = rate
                    if cpa is not None:
                        existing["cost_per_conversion"] = cpa
                    if roi is not None:
                        existing["roi"] = roi
                    continue
                record: dict[str, Any] = {
                    "account_id": account_id,
                    "campaign_ext": campaign_ext[:64],
                    "campaign_name": campaign_name,
                    "stat_date": stat_date,
                    "goal_key": goal_key[:64],
                    "goal_name": str(goal_name_map.get(goal_key, goal_key))[:255],
                    "attribution_model": model[:64],
                    "conversions": conversions,
                    "conversion_rate": rate,
                    "cost_per_conversion": cpa,
                    "revenue": revenue,
                    "roi": roi,
                }
                record.update(dims)
                collected[key] = record
