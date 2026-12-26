"""Коннектор Яндекс Метрики: счётчики, цели, статистика и срезы в сырые таблицы.

Загружает:
- счётчики (``MetricaCounter``) и цели (``MetricaGoal``, включая ценные
  цели с признаком ``is_revenue``);
- базовую статистику по дням (``MetricaStatDaily``): визиты, посетители,
  просмотры, отказы, среднее время визита — всего счётчика и в разрезе
  кампаний (``campaign_ext`` из UTM Campaign);
- конверсионную статистику (``MetricaGoalStat``) по каждой цели и всем
  моделям атрибуции ``ATTRIBUTION_MODELS``: достижения целей, целевые
  посетители, выручка;
- агрегат ``goal_key='__all__'`` («хотя бы одна цель»): берётся из метрик
  API ``ym:s:anyGoalReaches`` / ``ym:s:anyGoalUsers``, если API/фикстура их
  вернула, иначе рассчитывается суммированием по целям;
- срезы: пол/возраст, устройства/ОС/браузер, гео (страна → регион → город).

Идемпотентность обеспечивает ``bulk_upsert``. Ретроспективные изменения
(visits Метрики могут обновляться в прошлое) обрабатываются заменой данных за
период: перед вставкой строки за период в рамках синхронизируемой области
удаляются, затем вставляются актуальные (``replace=True``).

Границы периода — календарные дни в Europe/Moscow (Метрика отдаёт ``ym:s:date``
в часовом поясе счётчика; для российских счётчиков это МСК).
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

import httpx
from sqlalchemy import delete, or_, select, update
from sqlalchemy.orm import Session

from ..config import Settings
from ..models import (
    ATTRIBUTION_MODELS,
    DIM_COLUMNS,
    Campaign,
    Connection,
    MetricaCounter,
    MetricaGoal,
    MetricaGoalStat,
    MetricaStatDaily,
)
from ..timeutil import naive_utcnow
from .connector_common import (
    bulk_upsert,
    normalize_age,
    normalize_browser,
    normalize_campaign_ext,
    normalize_device_type,
    normalize_gender,
    normalize_geo_city,
    normalize_geo_country,
    normalize_geo_region,
    normalize_os,
    parse_date_value,
    parse_int,
    parse_number,
    resolve_period,
)

logger = logging.getLogger(__name__)

# --- Метрики и измерения Stat API -------------------------------------------

METRICA_VISITS = "ym:s:visits"
METRICA_USERS = "ym:s:users"
METRICA_PAGEVIEWS = "ym:s:pageviews"
METRICA_BOUNCE_RATE = "ym:s:bounceRate"
METRICA_AVG_DURATION = "ym:s:avgVisitDurationSeconds"

BASE_METRICS: tuple[str, ...] = (
    METRICA_VISITS,
    METRICA_USERS,
    METRICA_PAGEVIEWS,
    METRICA_BOUNCE_RATE,
    METRICA_AVG_DURATION,
)

# Агрегатные метрики «хотя бы одна цель» (если доступны в API/фикстуре).
METRICA_ANY_GOAL_REACHES = "ym:s:anyGoalReaches"
METRICA_ANY_GOAL_USERS = "ym:s:anyGoalUsers"
ANY_GOAL_METRICS: tuple[str, ...] = (METRICA_ANY_GOAL_REACHES, METRICA_ANY_GOAL_USERS)

DIM_DATE = "ym:s:date"
DIM_CAMPAIGN = "ym:s:UTMCampaign"
DIM_GENDER = "ym:s:gender"
DIM_AGE = "ym:s:ageInterval"
DIM_DEVICE = "ym:s:deviceCategory"
DIM_OS = "ym:s:operatingSystem"
DIM_BROWSER = "ym:s:browser"
DIM_COUNTRY = "ym:s:country"
DIM_REGION = "ym:s:region"
DIM_CITY = "ym:s:city"

ALL_GOALS_KEY = "__all__"
ALL_GOALS_NAME = "Все цели"

METRICA_STAT_CONFLICT_COLS: tuple[str, ...] = (
    "counter_id",
    "campaign_ext",
    "stat_date",
    *DIM_COLUMNS,
)
METRICA_STAT_UPDATE_COLS: tuple[str, ...] = (
    "account_id",
    "campaign_name",
    "visits",
    "visitors",
    "pageviews",
    "bounce_rate",
    "avg_visit_duration",
)
METRICA_GOAL_CONFLICT_COLS: tuple[str, ...] = (
    "counter_id",
    "campaign_ext",
    "stat_date",
    "attribution_model",
    "goal_key",
    *DIM_COLUMNS,
)
METRICA_GOAL_UPDATE_COLS: tuple[str, ...] = (
    "account_id",
    "campaign_name",
    "goal_name",
    "goal_visits",
    "goal_visitors",
    "revenue",
)

_EMPTY_DIMS: dict[str, str] = {col: "" for col in DIM_COLUMNS}


def goal_metric_name(goal_id: int | str, kind: str) -> str:
    """Имя метрики Метрики для цели: ``kind`` = reaches | users | revenue."""
    return f"ym:s:goal{goal_id}{kind}"


@dataclass(frozen=True)
class StatScope:
    """Набор измерений одного запроса статистики (без даты)."""

    key: str
    dimensions: tuple[str, ...]


STAT_SCOPES: tuple[StatScope, ...] = (
    StatScope("base", ()),
    StatScope("campaign", (DIM_CAMPAIGN,)),
    StatScope("demographics", (DIM_GENDER, DIM_AGE)),
    StatScope("device", (DIM_DEVICE, DIM_OS, DIM_BROWSER)),
    StatScope("geo", (DIM_COUNTRY, DIM_REGION, DIM_CITY)),
)


@dataclass
class _GoalInfo:
    external_id: str
    name: str
    is_revenue: bool = False


@dataclass
class MetricaSyncSummary:
    period_start: date | None = None
    period_end: date | None = None
    counters: int = 0
    goals: int = 0
    base_rows: int = 0
    goal_rows: int = 0
    attribution_models: list[str] | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "period_start": self.period_start.isoformat() if self.period_start else None,
            "period_end": self.period_end.isoformat() if self.period_end else None,
            "counters": self.counters,
            "goals": self.goals,
            "base_rows": self.base_rows,
            "goal_rows": self.goal_rows,
            "attribution_models": list(self.attribution_models or []),
        }


def goal_is_revenue(goal: Mapping[str, Any]) -> bool:
    """Определяет, является ли цель ценной (есть выручка/стоимость достижения)."""
    for key in ("is_revenue", "is_valuable", "is_value", "revenue_goal", "valuable"):
        value = goal.get(key)
        if isinstance(value, bool) and value:
            return True
        if isinstance(value, (int, float)) and value > 0:
            return True
    for key in ("revenue", "price", "value", "default_price", "goal_value", "revenue_value"):
        if key in goal:
            number = parse_number(goal.get(key))
            if number is not None and number > 0:
                return True
    for key in ("conditions", "conditions_list"):
        conditions = goal.get(key)
        if not isinstance(conditions, Sequence) or isinstance(conditions, (str, bytes)):
            continue
        for condition in conditions:
            if not isinstance(condition, Mapping):
                continue
            for price_key in ("price", "value", "revenue", "goal_price"):
                if price_key in condition:
                    number = parse_number(condition.get(price_key))
                    if number is not None and number > 0:
                        return True
    return False


def _normalize_models(models: Sequence[str] | None) -> list[str]:
    if not models:
        return list(ATTRIBUTION_MODELS)
    result: list[str] = []
    for model in models:
        if model not in ATTRIBUTION_MODELS:
            raise ValueError(
                f"Неизвестная модель атрибуции: {model}. Доступны: {', '.join(ATTRIBUTION_MODELS)}."
            )
        if model not in result:
            result.append(model)
    return result


def _is_bad_field_error(exc: Exception) -> bool:
    status = getattr(exc, "status_code", None)
    code = getattr(exc, "code", None)
    if status == 400 or code in (400, "400"):
        return True
    text = str(exc).lower()
    return "metric" in text or "dimension" in text or "метрик" in text


class MetricaConnector:
    """Загрузка справочников и статистики Метрики в БД.

    ``client`` можно передать явно (в т. ч. фейк в тестах). Если он не задан,
    коннектор лениво создаёт :class:`MetricaApiClient` из OAuth-подключения
    счётчика (``counter.connection``), обновляя токен при необходимости.
    """

    def __init__(
        self,
        client: Any | None = None,
        *,
        campaign_dimension: str = DIM_CAMPAIGN,
        transport: httpx.BaseTransport | None = None,
        settings: Settings | None = None,
        sleep: Callable[[float], None] = time.sleep,
        logger_: logging.Logger | None = None,
    ) -> None:
        self.client = client
        self.campaign_dimension = campaign_dimension
        self._transport = transport
        self._settings = settings
        self._sleep = sleep
        self._auto_clients: dict[int, Any] = {}
        self.log = logger_ or logger

    def _resolve_client_for_connection(self, session: Session, connection: Connection | None) -> Any:
        if self.client is not None:
            return self.client
        if connection is None:
            raise ValueError("Не найдено OAuth-подключение Метрики. Переподключите аккаунт.")
        cached = self._auto_clients.get(connection.id)
        if cached is not None:
            return cached
        from .metrica_client import MetricaApiClient
        from .yandex_oauth import YandexOAuthService

        oauth = YandexOAuthService(settings=self._settings, transport=self._transport, sleep=self._sleep)
        try:
            access_token = oauth.get_access_token(session, connection)
        finally:
            oauth.close()
        client = MetricaApiClient(
            access_token,
            transport=self._transport,
            settings=self._settings,
            sleep=self._sleep,
        )
        self._auto_clients[connection.id] = client
        return client

    def _resolve_client_for_counter(self, session: Session, counter: MetricaCounter) -> Any:
        if self.client is not None:
            return self.client
        connection = session.get(Connection, counter.connection_id)
        return self._resolve_client_for_connection(session, connection)

    # -------------------------------------------------------------- counters

    def sync_counters(self, session: Session, connection: Connection) -> list[MetricaCounter]:
        """Загружает/обновляет счётчики Метрики для подключения."""
        client = self._resolve_client_for_connection(session, connection)
        counters = client.get_counters() or []
        rows: list[dict[str, Any]] = []
        for counter in counters:
            counter_id = counter.get("id")
            if counter_id is None:
                continue
            site2 = counter.get("site2") if isinstance(counter.get("site2"), Mapping) else {}
            site = str(counter.get("site") or site2.get("site") or "")
            rows.append(
                {
                    "connection_id": connection.id,
                    "external_id": str(counter_id),
                    "name": str(counter.get("name") or "")[:255],
                    "site": site[:255],
                    "status": str(counter.get("status") or "active").strip().lower()[:24] or "active",
                }
            )
        if rows:
            bulk_upsert(
                session,
                MetricaCounter,
                rows,
                conflict_cols=["connection_id", "external_id"],
                update_cols=["name", "site", "status"],
            )
        session.commit()
        if not rows:
            return []
        external_ids = [row["external_id"] for row in rows]
        return list(
            session.execute(
                select(MetricaCounter)
                .where(
                    MetricaCounter.connection_id == connection.id,
                    MetricaCounter.external_id.in_(external_ids),
                )
                .order_by(MetricaCounter.id)
                .execution_options(populate_existing=True)
            ).scalars()
        )

    # ----------------------------------------------------------------- goals

    def sync_goals(
        self,
        session: Session,
        counter: MetricaCounter,
        *,
        account_id: int | None = None,
    ) -> list[MetricaGoal]:
        """Загружает цели счётчика, включая ценные (``is_revenue``)."""
        client = self._resolve_client_for_counter(session, counter)
        goals_raw = client.get_goals(counter.external_id) or []
        effective_account_id = account_id if account_id is not None else counter.linked_ad_account_id
        rows: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        for goal in goals_raw:
            if not isinstance(goal, Mapping):
                continue
            goal_id = goal.get("id", goal.get("goal_id"))
            if goal_id is None:
                continue
            external_id = str(goal_id)
            if external_id in seen_ids:
                continue
            seen_ids.add(external_id)
            if "is_target" in goal:
                is_target = bool(goal.get("is_target"))
            else:
                is_target = not bool(goal.get("is_retargeting"))
            status = str(goal.get("status") or "active").strip().lower()[:24] or "active"
            rows.append(
                {
                    "counter_id": counter.id,
                    "account_id": effective_account_id,
                    "external_id": external_id[:64],
                    "name": str(goal.get("name") or f"Цель {external_id}")[:255],
                    "is_target": is_target,
                    "is_revenue": goal_is_revenue(goal),
                    "status": status,
                }
            )
        if rows:
            bulk_upsert(
                session,
                MetricaGoal,
                rows,
                conflict_cols=["counter_id", "external_id"],
                update_cols=["account_id", "name", "is_target", "is_revenue", "status"],
            )
            stale_stmt = update(MetricaGoal).where(
                MetricaGoal.counter_id == counter.id,
                MetricaGoal.external_id.notin_(list(seen_ids)),
                MetricaGoal.status != "deleted",
            )
            session.execute(stale_stmt.values(status="deleted"))
        session.commit()
        return list(
            session.execute(
                select(MetricaGoal)
                .where(MetricaGoal.counter_id == counter.id, MetricaGoal.status != "deleted")
                .order_by(MetricaGoal.id)
                .execution_options(populate_existing=True)
            ).scalars()
        )

    # ------------------------------------------------------------ base stats

    def sync_base_stats(
        self,
        session: Session,
        counter: MetricaCounter,
        start: date | datetime | str,
        end: date | datetime | str,
        *,
        include_slices: bool = True,
        include_campaigns: bool = True,
        replace: bool = True,
    ) -> int:
        """Загружает базовую статистику (визиты, посетители, просмотры и т. д.)."""
        period = resolve_period(start, end)
        date1, date2 = period.start.isoformat(), period.end.isoformat()
        campaign_names = self._load_campaign_names(session, counter)
        client = self._resolve_client_for_counter(session, counter)

        scope_keys = ["base"]
        if include_campaigns:
            scope_keys.append("campaign")
        if include_slices:
            scope_keys.extend(["demographics", "device", "geo"])
        scopes = [scope for scope in self._scopes() if scope.key in scope_keys]

        accumulated: dict[tuple[Any, ...], dict[str, Any]] = {}
        for scope in scopes:
            dimensions = [DIM_DATE, *scope.dimensions]
            if scope.key == "campaign":
                dimensions = [DIM_DATE, self.campaign_dimension]
            result = client.get_stat(
                counter_id=counter.external_id,
                metrics=list(BASE_METRICS),
                dimensions=dimensions,
                attribution="last",
                date1=date1,
                date2=date2,
            )
            for row in result.rows:
                _accumulate_base_row(
                    accumulated, row, counter, scope, campaign_names, self._campaign_row_key()
                )

        records = [_finalize_base_record(record) for record in accumulated.values()]
        if replace:
            self._delete_scope(
                session,
                MetricaStatDaily,
                counter.id,
                period.start,
                period.end,
                include_slices=include_slices,
                include_campaigns=include_campaigns,
            )
        written = 0
        if records:
            written = bulk_upsert(
                session,
                MetricaStatDaily,
                records,
                conflict_cols=METRICA_STAT_CONFLICT_COLS,
                update_cols=METRICA_STAT_UPDATE_COLS,
            )
        session.commit()
        self.log.info(
            "Метрика: базовая статистика счётчика %s за %s–%s — строк %s",
            counter.external_id, period.start, period.end, written,
        )
        return written

    def _scopes(self) -> tuple[StatScope, ...]:
        if self.campaign_dimension == DIM_CAMPAIGN:
            return STAT_SCOPES
        return tuple(
            StatScope(scope.key, (self.campaign_dimension,)) if scope.key == "campaign" else scope
            for scope in STAT_SCOPES
        )

    def _campaign_row_key(self) -> str:
        """Короткий ключ измерения кампании в строке ответа (без префикса ``ym:s:``)."""
        dim = self.campaign_dimension
        return dim.rsplit(":", 1)[-1]

    @staticmethod
    def _load_campaign_names(session: Session, counter: MetricaCounter) -> dict[str, str]:
        account_id = counter.linked_ad_account_id
        if account_id is None:
            return {}
        rows = session.execute(
            select(Campaign.external_id, Campaign.name).where(Campaign.account_id == account_id)
        ).all()
        return {str(ext): name or "" for ext, name in rows}

    # ----------------------------------------------------------- goal stats

    def sync_goal_stats(
        self,
        session: Session,
        counter: MetricaCounter,
        start: date | datetime | str,
        end: date | datetime | str,
        *,
        goals: Sequence[MetricaGoal | Mapping[str, Any] | tuple[str, str]] | None = None,
        models: Sequence[str] | None = None,
        include_slices: bool = True,
        include_campaigns: bool = True,
        include_revenue: bool = True,
        replace: bool = True,
    ) -> int:
        """Загружает конверсии по целям и моделям атрибуции.

        Для каждой модели выполняется серия запросов Stat API (база, кампании,
        срезы); строки за период в рамках модели заменяются актуальными.
        """
        period = resolve_period(start, end)
        date1, date2 = period.start.isoformat(), period.end.isoformat()
        model_list = _normalize_models(models)
        goal_infos = self._resolve_goals(session, counter, goals)
        if not goal_infos:
            self.log.info("Метрика: цели для счётчика %s не заданы — пропускаем.", counter.external_id)
            return 0

        client = self._resolve_client_for_counter(session, counter)
        campaign_names = self._load_campaign_names(session, counter)
        scope_keys = ["base"]
        if include_campaigns:
            scope_keys.append("campaign")
        if include_slices:
            scope_keys.extend(["demographics", "device", "geo"])
        scopes = [scope for scope in self._scopes() if scope.key in scope_keys]

        total_written = 0
        for model in model_list:
            accumulated: dict[tuple[Any, ...], dict[str, Any]] = {}
            for scope in scopes:
                dimensions = [DIM_DATE, *scope.dimensions]
                if scope.key == "campaign":
                    dimensions = [DIM_DATE, self.campaign_dimension]
                rows = self._fetch_goal_scope(
                    client=client,
                    counter=counter,
                    goals=goal_infos,
                    dimensions=dimensions,
                    attribution=model,
                    date1=date1,
                    date2=date2,
                    include_revenue=include_revenue,
                )
                for row in rows:
                    _accumulate_goal_row(
                        accumulated,
                        row,
                        counter,
                        scope,
                        model,
                        goal_infos,
                        campaign_names,
                        self._campaign_row_key(),
                    )

            records = list(accumulated.values())
            if replace:
                self._delete_scope(
                    session,
                    MetricaGoalStat,
                    counter.id,
                    period.start,
                    period.end,
                    include_slices=include_slices,
                    include_campaigns=include_campaigns,
                    attribution_model=model,
                )
            if records:
                total_written += bulk_upsert(
                    session,
                    MetricaGoalStat,
                    records,
                    conflict_cols=METRICA_GOAL_CONFLICT_COLS,
                    update_cols=METRICA_GOAL_UPDATE_COLS,
                )
            session.commit()
        self.log.info(
            "Метрика: конверсии счётчика %s по %s целям × %s моделям за %s–%s — строк %s",
            counter.external_id, len(goal_infos), len(model_list), period.start, period.end, total_written,
        )
        return total_written

    def _resolve_goals(
        self,
        session: Session,
        counter: MetricaCounter,
        goals: Sequence[MetricaGoal | Mapping[str, Any] | tuple[str, str]] | None,
    ) -> list[_GoalInfo]:
        if goals is None:
            db_goals = list(
                session.execute(
                    select(MetricaGoal)
                    .where(
                        MetricaGoal.counter_id == counter.id,
                        MetricaGoal.is_target.is_(True),
                        MetricaGoal.status != "deleted",
                    )
                    .order_by(MetricaGoal.id)
                ).scalars()
            )
            return [
                _GoalInfo(external_id=str(g.external_id), name=g.name or str(g.external_id), is_revenue=bool(g.is_revenue))
                for g in db_goals
            ]

        result: list[_GoalInfo] = []
        seen: set[str] = set()
        for item in goals:
            if isinstance(item, MetricaGoal):
                info = _GoalInfo(str(item.external_id), item.name or str(item.external_id), bool(item.is_revenue))
            elif isinstance(item, Mapping):
                gid = item.get("external_id", item.get("id", item.get("goal_id")))
                if gid is None:
                    continue
                info = _GoalInfo(
                    external_id=str(gid),
                    name=str(item.get("name") or gid),
                    is_revenue=bool(item.get("is_revenue")) if "is_revenue" in item else goal_is_revenue(item),
                )
            elif isinstance(item, (tuple, list)) and len(item) >= 2:
                info = _GoalInfo(str(item[0]), str(item[1]), bool(item[2]) if len(item) > 2 else False)
            else:
                info = _GoalInfo(str(item), str(item), False)
            if not info.external_id or info.external_id in seen:
                continue
            seen.add(info.external_id)
            result.append(info)
        return result

    def _fetch_goal_scope(
        self,
        *,
        client: Any,
        counter: MetricaCounter,
        goals: Sequence[_GoalInfo],
        dimensions: Sequence[str],
        attribution: str,
        date1: str,
        date2: str,
        include_revenue: bool,
    ) -> list[dict[str, Any]]:
        """Запрос конверсионной статистики с fallback при неизвестных метриках."""
        goal_metrics: list[str] = []
        for goal in goals:
            goal_metrics.append(goal_metric_name(goal.external_id, "reaches"))
            goal_metrics.append(goal_metric_name(goal.external_id, "users"))
            if include_revenue and goal.is_revenue:
                goal_metrics.append(goal_metric_name(goal.external_id, "revenue"))

        variants: list[list[str]] = []
        if any(m.endswith("revenue") for m in goal_metrics):
            variants.append([*goal_metrics, *ANY_GOAL_METRICS])
            variants.append(list(goal_metrics))
            variants.append([m for m in goal_metrics if not m.endswith("revenue")])
        else:
            variants.append([*goal_metrics, *ANY_GOAL_METRICS])
            variants.append(list(goal_metrics))

        last_error: Exception | None = None
        for metrics in variants:
            try:
                result = client.get_stat(
                    counter_id=counter.external_id,
                    metrics=metrics,
                    dimensions=list(dimensions),
                    attribution=attribution,
                    date1=date1,
                    date2=date2,
                )
                return list(result.rows)
            except Exception as exc:  # noqa: BLE001 - проверяем, можно ли упростить набор метрик
                if _is_bad_field_error(exc) and metrics is not variants[-1]:
                    last_error = exc
                    self.log.warning(
                        "Метрика отклонила часть метрик (%s) — пробуем сокращённый набор", exc
                    )
                    continue
                raise
        if last_error is not None:  # pragma: no cover - последний вариант всегда пробрасывается
            raise last_error
        return []

    # --------------------------------------------------------------- period

    def sync_period(
        self,
        session: Session,
        counter: MetricaCounter,
        start: date | datetime | str,
        end: date | datetime | str,
        *,
        models: Sequence[str] | None = None,
        include_slices: bool = True,
        include_campaigns: bool = True,
        sync_goals: bool = True,
        include_revenue: bool = True,
        replace: bool = True,
    ) -> MetricaSyncSummary:
        """Синхронизирует цели, базовую и конверсионную статистику за период."""
        period = resolve_period(start, end)
        model_list = _normalize_models(models)
        summary = MetricaSyncSummary(
            period_start=period.start,
            period_end=period.end,
            attribution_models=model_list,
        )
        goals_list: list[MetricaGoal] | None = None
        if sync_goals:
            # Ретаргетинговые цели (is_target=False) не являются конверсиями.
            goals_list = [goal for goal in self.sync_goals(session, counter) if goal.is_target]
        if goals_list is None:
            goals_list = list(
                session.execute(
                    select(MetricaGoal)
                    .where(
                        MetricaGoal.counter_id == counter.id,
                        MetricaGoal.is_target.is_(True),
                        MetricaGoal.status != "deleted",
                    )
                    .order_by(MetricaGoal.id)
                ).scalars()
            )
        summary.goals = len(goals_list)

        summary.base_rows = self.sync_base_stats(
            session,
            counter,
            period.start,
            period.end,
            include_slices=include_slices,
            include_campaigns=include_campaigns,
            replace=replace,
        )
        summary.goal_rows = self.sync_goal_stats(
            session,
            counter,
            period.start,
            period.end,
            goals=goals_list,
            models=model_list,
            include_slices=include_slices,
            include_campaigns=include_campaigns,
            include_revenue=include_revenue,
            replace=replace,
        )
        counter.last_synced_at = naive_utcnow()
        session.commit()
        return summary

    def sync_counter(
        self,
        session: Session,
        counter: MetricaCounter,
        account: Any | None = None,
        start: date | datetime | str | None = None,
        end: date | datetime | str | None = None,
        **kwargs: Any,
    ) -> MetricaSyncSummary:
        """Синоним :meth:`sync_period` с необязательной привязкой к аккаунту.

        Удобно для оркестратора: ``sync_counter(session, counter, account, start, end)``.
        Если счётчик ещё не привязан к аккаунту Директа, привязка проставляется.
        """
        if start is None or end is None:
            raise ValueError("Не указан период синхронизации счётчика (start, end).")
        if account is not None and counter.linked_ad_account_id is None:
            counter.linked_ad_account_id = getattr(account, "id", account)
            session.flush()
        return self.sync_period(session, counter, start, end, **kwargs)

    # -------------------------------------------------------------- deletion

    @staticmethod
    def _delete_scope(
        session: Session,
        model: type[MetricaStatDaily] | type[MetricaGoalStat],
        counter_id: int,
        start: date,
        end: date,
        *,
        include_slices: bool,
        include_campaigns: bool,
        attribution_model: str | None = None,
    ) -> None:
        """Удаляет строки за период в рамках перезагружаемой области.

        Полная загрузка (срезы + кампании) заменяет все строки счётчика за
        период; при выключенных срезах/кампаниях удаляются только
        соответствующие им строки, чтобы не затронуть остальные данные.
        """
        stmt = delete(model).where(
            model.counter_id == counter_id,
            model.stat_date >= start,
            model.stat_date <= end,
        )
        if attribution_model is not None:
            stmt = stmt.where(model.attribution_model == attribution_model)

        dims_empty = [getattr(model, col) == "" for col in DIM_COLUMNS]
        if include_slices and include_campaigns:
            # Вся область перезагружается — удаляем все строки за период.
            session.execute(stmt)
            return
        if include_slices and not include_campaigns:
            # Сохраняем разрезы по кампаниям (dims пустые, campaign_ext != "").
            session.execute(stmt.where(or_(model.campaign_ext == "", ~_and_all(dims_empty))))
            return
        if not include_slices and include_campaigns:
            # Удаляем только общие итоги и разрезы по кампаниям (dims пустые).
            session.execute(stmt.where(_and_all(dims_empty)))
            return
        session.execute(stmt.where(_and_all(dims_empty), model.campaign_ext == ""))


def _and_all(conditions: Sequence[Any]) -> Any:
    from sqlalchemy import and_

    return and_(*conditions)


# ---------------------------------------------------------------------------
# Накопление и преобразование строк
# ---------------------------------------------------------------------------


def _dims_for_scope(scope: StatScope, row: Mapping[str, Any]) -> dict[str, str]:
    dims = dict(_EMPTY_DIMS)
    if scope.key == "demographics":
        dims["gender"] = normalize_gender(row.get("gender"))
        dims["age"] = normalize_age(row.get("ageInterval"))
    elif scope.key == "device":
        dims["device_type"] = normalize_device_type(row.get("deviceCategory"))
        dims["os"] = normalize_os(row.get("operatingSystem"))
        dims["browser"] = normalize_browser(row.get("browser"))
    elif scope.key == "geo":
        dims["geo_country"] = normalize_geo_country(row.get("country"))
        dims["geo_region"] = normalize_geo_region(row.get("region"))
        dims["geo_city"] = normalize_geo_city(row.get("city"))
    return dims


def _row_campaign_ext(row: Mapping[str, Any], scope: StatScope, campaign_key: str = "UTMCampaign") -> str:
    if scope.key != "campaign":
        return ""
    raw = row.get(campaign_key)
    if raw is None:
        for key in (campaign_key, "UTMCampaign"):
            if key in row:
                raw = row.get(key)
                break
    if raw is None:
        # Пользовательское измерение кампании может отличаться от UTMCampaign.
        for key, value in row.items():
            if key.lower().startswith("utmcampaign") or key.lower().startswith("campaign"):
                raw = value
                break
    return normalize_campaign_ext(raw)


def _accumulate_base_row(
    accumulated: dict[tuple[Any, ...], dict[str, Any]],
    row: Mapping[str, Any],
    counter: MetricaCounter,
    scope: StatScope,
    campaign_names: Mapping[str, str],
    campaign_key: str = "UTMCampaign",
) -> None:
    stat_date = parse_date_value(row.get("date"))
    if stat_date is None:
        return
    campaign_ext = ""
    if scope.key == "campaign":
        campaign_ext = _row_campaign_ext(row, scope, campaign_key)
        if not campaign_ext:
            return
    visits = parse_int(row.get("visits"), 0)
    visitors = parse_int(row.get("users"), 0)
    pageviews = parse_int(row.get("pageviews"), 0)
    bounce_rate = parse_number(row.get("bounceRate")) or 0.0
    avg_duration = parse_number(row.get("avgVisitDurationSeconds")) or 0.0
    if visits == 0 and visitors == 0 and pageviews == 0:
        return
    dims = _dims_for_scope(scope, row)
    key = (counter.id, campaign_ext, stat_date, *(dims[col] for col in DIM_COLUMNS))
    existing = accumulated.get(key)
    if existing is None:
        existing = {
            "counter_id": counter.id,
            "account_id": counter.linked_ad_account_id,
            "campaign_ext": campaign_ext[:64],
            "campaign_name": str(campaign_names.get(campaign_ext, "") if campaign_ext else "")[:500],
            "stat_date": stat_date,
            "visits": 0,
            "visitors": 0,
            "pageviews": 0,
            "_bounce_weighted": 0.0,
            "_duration_weighted": 0.0,
            "_weight": 0,
            **dims,
        }
        accumulated[key] = existing
    existing["visits"] += visits
    existing["visitors"] += visitors
    existing["pageviews"] += pageviews
    weight = visits if visits > 0 else 1
    existing["_bounce_weighted"] += bounce_rate * weight
    existing["_duration_weighted"] += avg_duration * weight
    existing["_weight"] += weight


def _finalize_base_record(record: dict[str, Any]) -> dict[str, Any]:
    weight = record.pop("_weight", 0) or 1
    bounce_weighted = record.pop("_bounce_weighted", 0.0)
    duration_weighted = record.pop("_duration_weighted", 0.0)
    record["bounce_rate"] = round(bounce_weighted / weight, 6)
    record["avg_visit_duration"] = round(duration_weighted / weight, 6)
    return record


def _accumulate_goal_row(
    accumulated: dict[tuple[Any, ...], dict[str, Any]],
    row: Mapping[str, Any],
    counter: MetricaCounter,
    scope: StatScope,
    model: str,
    goals: Sequence[_GoalInfo],
    campaign_names: Mapping[str, str],
    campaign_key: str = "UTMCampaign",
) -> None:
    stat_date = parse_date_value(row.get("date"))
    if stat_date is None:
        return
    campaign_ext = ""
    if scope.key == "campaign":
        campaign_ext = _row_campaign_ext(row, scope, campaign_key)
        if not campaign_ext:
            return
    dims = _dims_for_scope(scope, row)
    campaign_name = str(campaign_names.get(campaign_ext, "") if campaign_ext else "")[:500]

    def put(goal_key: str, goal_name: str, visits: float, visitors: float, revenue: float) -> None:
        if visits == 0.0 and visitors == 0.0 and revenue == 0.0:
            return
        key = (counter.id, campaign_ext, stat_date, model, goal_key, *(dims[col] for col in DIM_COLUMNS))
        existing = accumulated.get(key)
        if existing is None:
            existing = {
                "counter_id": counter.id,
                "account_id": counter.linked_ad_account_id,
                "campaign_ext": campaign_ext[:64],
                "campaign_name": campaign_name,
                "stat_date": stat_date,
                "attribution_model": model[:64],
                "goal_key": goal_key[:64],
                "goal_name": goal_name[:255],
                "goal_visits": 0.0,
                "goal_visitors": 0.0,
                "revenue": 0.0,
                **dims,
            }
            accumulated[key] = existing
        existing["goal_visits"] += visits
        existing["goal_visitors"] += visitors
        existing["revenue"] += revenue

    sum_visits = 0.0
    sum_visitors = 0.0
    sum_revenue = 0.0
    for goal in goals:
        reaches = parse_number(row.get(f"goal{goal.external_id}reaches"))
        users = parse_number(row.get(f"goal{goal.external_id}users"))
        revenue = parse_number(row.get(f"goal{goal.external_id}revenue"))
        if reaches is None and users is None and revenue is None:
            continue
        gv = float(reaches or 0.0)
        gu = float(users or 0.0)
        gr = float(revenue or 0.0)
        sum_visits += gv
        sum_visitors += gu
        sum_revenue += gr
        put(goal.external_id, goal.name or goal.external_id, gv, gu, gr)

    api_reaches = parse_number(row.get("anyGoalReaches"))
    api_users = parse_number(row.get("anyGoalUsers"))
    if api_reaches is not None or api_users is not None:
        agg_visits = float(api_reaches or 0.0)
        agg_visitors = float(api_users or 0.0)
        agg_revenue = float(parse_number(row.get("anyGoalRevenue")) or 0.0) or sum_revenue
    else:
        # Fallback: суммируем по целям (целевые посетители могут быть завышены,
        # если один посетитель достиг нескольких целей — API-агрегат точнее).
        agg_visits = sum_visits
        agg_visitors = sum_visitors
        agg_revenue = sum_revenue
    put(ALL_GOALS_KEY, ALL_GOALS_NAME, agg_visits, agg_visitors, agg_revenue)
