"""Прототип загрузки цепочек визитов Метрики Про через Logs API.

Назначение — получить неагрегированные визиты (посетитель → визиты →
источник трафика → достигнутые цели → время) для расчёта ассоциированных
конверсий (T-015/T-016).

ВАЖНО (ограничение): реальный доступ к счётчику с пакетом Метрика Про и
точный формат Logs API на момент разработки не проверены — доступов к API
Яндекса нет. Прототип написан по описанию и покрыт тестами на фикстурах и
``httpx.MockTransport``. При интеграции возможно потребуется уточнить:

- путь запроса выгрузки (по умолчанию
  ``POST /management/v1/counter/{counter_id}/logs/request``) — параметры
  ``request_path`` / ``status_path`` настраиваются в :class:`MetricaLogsClient`;
- обёртку тела запроса ``{"log_request": {...}}`` (можно отключить
  ``wrap_request=False``);
- имена полей выгрузки (по умолчанию :data:`DEFAULT_VISIT_LOG_FIELDS`);
- статусы готовности (``processed``/``finished``/``done``/``ready``/``completed``)
  и структуру ссылок на части выгрузки (``parts[].uri`` / ``url`` /
  ``download_url``).

Схема работы:
1. ``MetricaLogsClient.request_logs`` — постановка выгрузки за период;
2. ``get_log_request`` — поллинг статуса до готовности (с ограничением времени);
3. ``download`` — скачивание TSV-частей;
4. ``parse_visits_tsv`` — разбор в :class:`VisitChainRow`;
5. ``import_visit_chains`` — идемпотентный upsert в ``VisitChain``;
6. ``collapse_visit_versions`` — схлопывание версий визитов по ``visit_id``
   суммированием ``sign`` и выбором последней версии.

Визиты Метрики могут обновляться в прошлое (99% завершаются за 3 дня), поэтому
повторная выгрузка за последние дни и ``collapse_visit_versions`` обязательны
для корректности цепочек.
"""

from __future__ import annotations

import gzip
import json
import logging
import re
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from ..config import Settings
from ..models import Connection, MetricaCounter, VisitChain
from ..timeutil import naive_utcnow
from .connector_common import (
    bulk_upsert,
    normalize_campaign_ext,
    utc_to_msk_naive,
)
from .metrica_client import MetricaApiClient

logger = logging.getLogger(__name__)

VISIT_CHAIN_CONFLICT_COLS: tuple[str, ...] = ("counter_id", "visit_id", "version")
VISIT_CHAIN_UPDATE_COLS: tuple[str, ...] = (
    "visitor_id",
    "visit_time",
    "source_name",
    "source_engine",
    "campaign_ext",
    "utm_source",
    "utm_campaign",
    "goals",
    "is_direct_visit",
    "sign",
    "loaded_at",
)

DEFAULT_VISIT_LOG_FIELDS: tuple[str, ...] = (
    "ym:s:dateTime",
    "ym:s:visitID",
    "ym:s:clientID",
    "ym:s:lastTrafficSource",
    "ym:s:lastAdvEngine",
    "ym:s:UTMSource",
    "ym:s:UTMCampaign",
    "ym:s:goalsID",
)

READY_STATUSES: frozenset[str] = frozenset({"processed", "finished", "done", "ready", "completed", "success"})
FAILED_STATUSES: frozenset[str] = frozenset({"failed", "error", "canceled", "cancelled"})
PENDING_STATUSES: frozenset[str] = frozenset(
    {"pending", "queued", "processing", "in_progress", "running", "waiting", "created"}
)

DEFAULT_REQUEST_PATH = "/management/v1/counter/{counter_id}/logs/request"
DEFAULT_STATUS_PATH = "/management/v1/counter/{counter_id}/logs/request/{request_id}"
DEFAULT_PART_FALLBACK_PATH = "/management/v1/counter/{counter_id}/logs/request/{request_id}/part/{part_number}/download"


class VisitChainsError(Exception):
    """Ошибка загрузки/разбора цепочек визитов (сообщение на русском)."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


@dataclass
class VisitChainRow:
    """Одна версия визита посетителя (строка для таблицы ``VisitChain``)."""

    counter_id: int
    visitor_id: str
    visit_id: str
    visit_time: datetime
    source_name: str = ""
    source_engine: str = ""
    campaign_ext: str = ""
    utm_source: str = ""
    utm_campaign: str = ""
    goals: list[str] = field(default_factory=list)
    is_direct_visit: bool = False
    version: int = 1
    sign: int = 1

    def to_model_dict(self, *, loaded_at: datetime | None = None) -> dict[str, Any]:
        """Словарь колонок ``VisitChain`` (без ``id``)."""
        return {
            "counter_id": self.counter_id,
            "visitor_id": self.visitor_id[:128],
            "visit_id": self.visit_id[:64],
            "visit_time": self.visit_time,
            "source_name": (self.source_name or "")[:128],
            "source_engine": (self.source_engine or "")[:32],
            "campaign_ext": (self.campaign_ext or "")[:64],
            "utm_source": (self.utm_source or "")[:128],
            "utm_campaign": (self.utm_campaign or "")[:255],
            "goals": list(self.goals),
            "is_direct_visit": bool(self.is_direct_visit),
            "version": int(self.version),
            "sign": int(self.sign),
            "loaded_at": loaded_at or naive_utcnow(),
        }


# ---------------------------------------------------------------------------
# Разбор значений
# ---------------------------------------------------------------------------


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value).strip()


def parse_goals_field(value: Any) -> list[str]:
    """Разбирает список достигнутых целей из строки/массива/JSON."""
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        return [str(item).strip() for item in value if str(item).strip()]
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return [str(int(value))]
    text = str(value).strip()
    if not text or text in {"[]", "{}", "null", "None", "--"}:
        return []
    if text.startswith("["):
        try:
            parsed = json.loads(text)
            if isinstance(parsed, list):
                return [str(item).strip() for item in parsed if str(item).strip()]
        except (ValueError, json.JSONDecodeError):
            pass
    parts = re.split(r"[,;|\s]+", text)
    return [part.strip().strip('"\'') for part in parts if part.strip().strip('"\'')]


def parse_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return False
    if isinstance(value, (int, float)):
        return value != 0
    return str(value).strip().lower() in {"1", "true", "yes", "y", "да", "истина", "on"}


def parse_visit_datetime(value: Any) -> datetime | None:
    """Разбирает дату/время визита в наивное локальное время Europe/Moscow.

    Метрика отдаёт время визита в часовом поясе счётчика (для РФ — МСК);
    aware-значения (с ``Z`` или смещением) переводятся в МСК и сохраняются
    без tzinfo — как того требует колонка ``VisitChain.visit_time`` (DateTime).
    """
    if value is None:
        return None
    if isinstance(value, datetime):
        if value.tzinfo is not None:
            return utc_to_msk_naive(value)
        return value
    text = str(value).strip().strip('"')
    if not text:
        return None
    if re.fullmatch(r"\d{10}(\.\d+)?", text):
        # Unix timestamp (секунды, UTC).
        try:
            return utc_to_msk_naive(datetime.fromtimestamp(float(text), tz=UTC))
        except (OverflowError, OSError, ValueError):
            return None
    normalized = text.replace("Z", "+00:00") if text.endswith("Z") else text
    # «2026-01-15 12:34:56» / «2026-01-15T12:34:56+03:00» / с долями секунды.
    try:
        parsed = datetime.fromisoformat(normalized)
        if parsed.tzinfo is not None:
            return utc_to_msk_naive(parsed)
        return parsed
    except ValueError:
        pass
    for fmt in ("%d.%m.%Y %H:%M:%S", "%d.%m.%Y %H:%M", "%d.%m.%Y", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


_DIRECT_HINTS = ("direct", "директ", "яндекс.директ", "yandex.direct")


def detect_direct_visit(
    source_name: str = "",
    source_engine: str = "",
    campaign_ext: str = "",
    utm_source: str = "",
) -> bool:
    """Эвристика «визит из рекламной кампании Директа».

    Признаки: рекламная система/источник содержит Direct/Директ, либо
    ``utm_source=yandex`` (авторазметка Директа) при наличии кампании.
    """
    haystack = f"{source_name} {source_engine} {utm_source}".lower()
    if any(hint in haystack for hint in _DIRECT_HINTS):
        return True
    if utm_source.strip().lower() in {"yandex", "yandex_direct", "direct"}:
        return True
    return False


# ---------------------------------------------------------------------------
# Разбор фикстур и TSV
# ---------------------------------------------------------------------------


def _norm_key(key: Any) -> str:
    text = str(key).strip().lstrip("\ufeff").strip('"').lower()
    if ":" in text:
        text = text.rsplit(":", 1)[-1]
    return re.sub(r"[\s_\-]+", "", text)


def _normalize_mapping(raw: Mapping[str, Any]) -> dict[str, Any]:
    return {_norm_key(k): v for k, v in raw.items()}


_VISITOR_KEYS = ("visitorid", "clientid", "counteruseridhash", "userid", "ymclientid")
_VISIT_KEYS = ("visitid", "idvisit", "visit")
_TIME_KEYS = ("visittime", "datetime", "visitdatetime", "date", "starttime", "visitstarttime", "time")
_SOURCE_NAME_KEYS = ("sourcename", "lasttrafficsource", "trafficsource", "source")
_SOURCE_ENGINE_KEYS = ("sourceengine", "lastadvengine", "advengine", "engine")
_CAMPAIGN_EXT_KEYS = ("campaignext", "campaignid", "directcampaignid", "orderid")
_UTM_SOURCE_KEYS = ("utmsource",)
_UTM_CAMPAIGN_KEYS = ("utmcampaign",)
_GOALS_KEYS = ("goals", "goalsid", "goalid", "goalids", "goalsreached", "reachedgoals")
_VERSION_KEYS = ("version", "visitversion")
_SIGN_KEYS = ("sign",)
_DIRECT_KEYS = ("isdirectvisit", "directvisit", "direct")
_COUNTER_KEYS = ("counterid", "counter")


def _pick(data: Mapping[str, Any], keys: Sequence[str], default: Any = None) -> Any:
    for key in keys:
        if key in data and data[key] not in (None, ""):
            return data[key]
    return default


def _row_from_mapping(
    raw: Mapping[str, Any],
    *,
    counter_id: int | None = None,
    default_version: int = 1,
    default_sign: int = 1,
) -> VisitChainRow | None:
    data = _normalize_mapping(raw)
    visitor_id = _text(_pick(data, _VISITOR_KEYS))
    visit_id = _text(_pick(data, _VISIT_KEYS))
    visit_time = parse_visit_datetime(_pick(data, _TIME_KEYS))
    effective_counter = counter_id
    if effective_counter is None:
        raw_counter = _pick(data, _COUNTER_KEYS)
        if raw_counter is not None:
            try:
                effective_counter = int(raw_counter)
            except (TypeError, ValueError):
                effective_counter = None
    if effective_counter is None:
        raise ValueError("Не указан counter_id для цепочек визитов.")
    if not visitor_id or not visit_id or visit_time is None:
        return None

    utm_source = _text(_pick(data, _UTM_SOURCE_KEYS))
    utm_campaign = _text(_pick(data, _UTM_CAMPAIGN_KEYS))
    campaign_raw = _pick(data, _CAMPAIGN_EXT_KEYS)
    campaign_ext = normalize_campaign_ext(campaign_raw) if campaign_raw not in (None, "") else normalize_campaign_ext(utm_campaign)
    source_name = _text(_pick(data, _SOURCE_NAME_KEYS))
    source_engine = _text(_pick(data, _SOURCE_ENGINE_KEYS))

    explicit_direct = _pick(data, _DIRECT_KEYS)
    if explicit_direct is not None:
        is_direct = parse_bool(explicit_direct)
    else:
        is_direct = detect_direct_visit(source_name, source_engine, campaign_ext, utm_source)

    try:
        version = int(_pick(data, _VERSION_KEYS, default_version))
    except (TypeError, ValueError):
        version = default_version
    try:
        sign = int(_pick(data, _SIGN_KEYS, default_sign))
    except (TypeError, ValueError):
        sign = default_sign

    return VisitChainRow(
        counter_id=effective_counter,
        visitor_id=visitor_id,
        visit_id=visit_id,
        visit_time=visit_time,
        source_name=source_name,
        source_engine=source_engine,
        campaign_ext=campaign_ext,
        utm_source=utm_source,
        utm_campaign=utm_campaign,
        goals=parse_goals_field(_pick(data, _GOALS_KEYS)),
        is_direct_visit=is_direct,
        version=version,
        sign=sign,
    )


def parse_visit_chains(
    raw_rows: Iterable[Mapping[str, Any]],
    *,
    counter_id: int | None = None,
    default_version: int = 1,
    default_sign: int = 1,
) -> list[VisitChainRow]:
    """Преобразует «сырые» словари (JSON-фикстуры) в :class:`VisitChainRow`."""
    result: list[VisitChainRow] = []
    for raw in raw_rows:
        if not isinstance(raw, Mapping):
            continue
        try:
            row = _row_from_mapping(
                raw,
                counter_id=counter_id,
                default_version=default_version,
                default_sign=default_sign,
            )
        except ValueError:
            raise
        if row is None:
            logger.warning("Строка цепочки визитов пропущена: не хватает visit_id/visitor_id/времени.")
            continue
        result.append(row)
    return result


def parse_visits_tsv(
    text: str,
    counter_id: int,
    *,
    version: int | None = None,
    sign: int | None = None,
    default_version: int = 1,
    default_sign: int = 1,
) -> list[VisitChainRow]:
    """Разбирает TSV-выгрузку Logs API в строки :class:`VisitChainRow`.

    Понимает заголовки как ``ym:s:visitID``, так и ``visitID``/``VisitID``.
    Если колонки ``version``/``sign`` отсутствуют, используются переданные
    значения (или 1). Время визита приводится к наивному времени Europe/Moscow.
    """
    lines = [line for line in (text or "").lstrip("\ufeff").splitlines() if line.strip()]
    if not lines:
        return []
    header = [col.strip().strip('"') for col in lines[0].split("\t")]
    normalized_header = [_norm_key(col) for col in header]

    aliases: dict[str, tuple[str, ...]] = {
        "visitor_id": _VISITOR_KEYS,
        "visit_id": _VISIT_KEYS,
        "visit_time": _TIME_KEYS,
        "source_name": _SOURCE_NAME_KEYS,
        "source_engine": _SOURCE_ENGINE_KEYS,
        "campaign_ext": _CAMPAIGN_EXT_KEYS,
        "utm_source": _UTM_SOURCE_KEYS,
        "utm_campaign": _UTM_CAMPAIGN_KEYS,
        "goals": _GOALS_KEYS,
        "version": _VERSION_KEYS,
        "sign": _SIGN_KEYS,
        "is_direct_visit": _DIRECT_KEYS,
    }
    col_index: dict[str, int] = {}
    for field_name, field_aliases in aliases.items():
        for idx, col in enumerate(normalized_header):
            if col in field_aliases:
                col_index[field_name] = idx
                break

    if "visit_id" not in col_index or "visitor_id" not in col_index:
        raise ValueError(
            "В TSV-выгрузке цепочек визитов не найдены обязательные колонки visitID и clientID."
        )

    def cell(values: list[str], field_name: str) -> Any:
        idx = col_index.get(field_name)
        if idx is None or idx >= len(values):
            return None
        value = values[idx].strip()
        return value if value != "" else None

    rows: list[VisitChainRow] = []
    for line in lines[1:]:
        values = [value.strip().strip('"') for value in line.split("\t")]
        visit_id = _text(cell(values, "visit_id"))
        visitor_id = _text(cell(values, "visitor_id"))
        visit_time = parse_visit_datetime(cell(values, "visit_time"))
        if not visit_id or not visitor_id or visit_time is None:
            logger.warning("Строка TSV цепочек визитов пропущена (visit_id=%r, visitor_id=%r).", visit_id, visitor_id)
            continue
        utm_source = _text(cell(values, "utm_source"))
        utm_campaign = _text(cell(values, "utm_campaign"))
        campaign_raw = cell(values, "campaign_ext")
        campaign_ext = normalize_campaign_ext(campaign_raw) if campaign_raw else normalize_campaign_ext(utm_campaign)
        source_name = _text(cell(values, "source_name"))
        source_engine = _text(cell(values, "source_engine"))
        explicit_direct = cell(values, "is_direct_visit")
        if explicit_direct is not None:
            is_direct = parse_bool(explicit_direct)
        else:
            is_direct = detect_direct_visit(source_name, source_engine, campaign_ext, utm_source)
        version_cell = cell(values, "version")
        sign_cell = cell(values, "sign")
        try:
            row_version = int(version_cell) if version_cell is not None else (
                version if version is not None else default_version
            )
        except ValueError:
            row_version = version if version is not None else default_version
        try:
            row_sign = int(sign_cell) if sign_cell is not None else (
                sign if sign is not None else default_sign
            )
        except ValueError:
            row_sign = sign if sign is not None else default_sign
        rows.append(
            VisitChainRow(
                counter_id=counter_id,
                visitor_id=visitor_id,
                visit_id=visit_id,
                visit_time=visit_time,
                source_name=source_name,
                source_engine=source_engine,
                campaign_ext=campaign_ext,
                utm_source=utm_source,
                utm_campaign=utm_campaign,
                goals=parse_goals_field(cell(values, "goals")),
                is_direct_visit=is_direct,
                version=row_version,
                sign=row_sign,
            )
        )
    return rows


def load_fixture_chains(path: str | Path, *, counter_id: int | None = None) -> list[VisitChainRow]:
    """Загружает цепочки визитов из фикстуры (JSON, JSONL или TSV).

    - ``.json`` — массив объектов или ``{"chains"|"rows"|"visits": [...]}``;
      ``counter_id`` может быть указан в каждом объекте или передан параметром.
    - ``.jsonl`` / ``.ndjson`` — по одному JSON-объекту в строке.
    - ``.tsv`` / ``.txt`` — TSV формата Logs API (нужен ``counter_id``).
    """
    file_path = Path(path)
    if not file_path.is_file():
        raise FileNotFoundError(f"Файл фикстуры цепочек визитов не найден: {file_path}.")
    text = file_path.read_text(encoding="utf-8-sig")
    suffix = file_path.suffix.lower()

    if suffix in {".tsv", ".txt"}:
        if counter_id is None:
            raise ValueError("Для TSV-фикстуры цепочек визитов необходимо указать counter_id.")
        return parse_visits_tsv(text, counter_id)

    if suffix in {".jsonl", ".ndjson"}:
        raw_rows: list[Mapping[str, Any]] = []
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            item = json.loads(line)
            if isinstance(item, Mapping):
                raw_rows.append(item)
        return parse_visit_chains(raw_rows, counter_id=counter_id)

    if suffix == ".json":
        payload = json.loads(text) if text.strip() else []
        if isinstance(payload, Mapping):
            for key in ("chains", "rows", "visits", "items"):
                if isinstance(payload.get(key), list):
                    payload = payload[key]
                    break
            else:
                payload = [payload]
        if not isinstance(payload, list):
            raise ValueError("Некорректный формат JSON-фикстуры цепочек визитов: ожидался список.")
        return parse_visit_chains(payload, counter_id=counter_id)

    # Неизвестное расширение: пробуем JSON, затем TSV.
    try:
        payload = json.loads(text)
    except ValueError:
        if counter_id is None:
            raise ValueError("Не удалось определить формат фикстуры; для TSV укажите counter_id.") from None
        return parse_visits_tsv(text, counter_id)
    if isinstance(payload, Mapping):
        payload = payload.get("chains") or payload.get("rows") or payload.get("visits") or [payload]
    if not isinstance(payload, list):
        raise ValueError("Некорректный формат фикстуры цепочек визитов.")
    return parse_visit_chains(payload, counter_id=counter_id)


# ---------------------------------------------------------------------------
# Схлопывание версий и импорт
# ---------------------------------------------------------------------------


def _coerce_row(item: VisitChainRow | Mapping[str, Any], counter_id: int | None = None) -> VisitChainRow:
    if isinstance(item, VisitChainRow):
        return item
    if isinstance(item, Mapping):
        row = _row_from_mapping(item, counter_id=counter_id)
        if row is None:
            raise ValueError("Строка цепочки визитов не содержит обязательных полей.")
        return row
    raise TypeError("Ожидалась строка VisitChainRow или словарь.")


def collapse_visit_versions(rows: Iterable[VisitChainRow | Mapping[str, Any]]) -> list[VisitChainRow]:
    """Схлопывает версии визитов по ``visit_id``.

    Алгоритм:
    1. строки группируются по ``(counter_id, visit_id, version)`` и ``sign``
       суммируется (как в CollapsingMergeTree: +1 — визит есть, −1 — отмена);
    2. для каждого ``visit_id`` берётся последняя версия (максимальный
       ``version``) — более ранние версии считаются устаревшими;
    3. если сумма ``sign`` последней версии <= 0, визит считается удалённым
       (отменённым) и отбрасывается — более ранние версии его не "воскрешают".

    Результат — по одной актуальной строке на визит; поле ``sign`` равно
    суммарному sign последней версии (обычно 1).
    """
    coerced = [_coerce_row(item) for item in rows]
    if not coerced:
        return []

    by_version: dict[tuple[int, str, int], list[VisitChainRow]] = {}
    visit_order: list[tuple[int, str]] = []
    latest_version: dict[tuple[int, str], int] = {}
    for row in coerced:
        visit_key = (row.counter_id, row.visit_id)
        if visit_key not in latest_version:
            visit_order.append(visit_key)
            latest_version[visit_key] = int(row.version)
        else:
            latest_version[visit_key] = max(latest_version[visit_key], int(row.version))
        by_version.setdefault((row.counter_id, row.visit_id, int(row.version)), []).append(row)

    result: list[VisitChainRow] = []
    for visit_key in visit_order:
        counter_id, visit_id = visit_key
        version = latest_version[visit_key]
        version_rows = by_version[(counter_id, visit_id, version)]
        sign_sum = sum(int(r.sign) for r in version_rows)
        if sign_sum <= 0:
            continue
        representative = version_rows[-1]
        result.append(
            replace(
                representative,
                version=int(version),
                sign=int(sign_sum),
                goals=list(representative.goals),
            )
        )
    return result


def import_visit_chains(
    session: Session,
    counter_id: int,
    rows: Sequence[VisitChainRow],
    *,
    chunk_size: int = 500,
    commit: bool = True,
) -> int:
    """Идемпотентно сохраняет версии визитов в ``VisitChain``.

    Ключ конфликта — ``(counter_id, visit_id, version)``: повторный импорт той
    же выгрузки не создаёт дублей, а изменившиеся данные той же версии
    обновляются.
    """
    if not rows:
        return 0
    loaded_at = naive_utcnow()
    payload: list[dict[str, Any]] = []
    for row in rows:
        item = row.to_model_dict(loaded_at=loaded_at)
        item["counter_id"] = counter_id
        payload.append(item)
    written = bulk_upsert(
        session,
        VisitChain,
        payload,
        conflict_cols=VISIT_CHAIN_CONFLICT_COLS,
        update_cols=VISIT_CHAIN_UPDATE_COLS,
        chunk_size=chunk_size,
    )
    if commit:
        session.commit()
    return written


# ---------------------------------------------------------------------------
# Logs API: запрос выгрузки, поллинг, скачивание
# ---------------------------------------------------------------------------


class MetricaLogsClient:
    """Прототип клиента Logs API Метрики (Метрика Про).

    ``client`` — :class:`MetricaApiClient` (переиспользуем его ретраи и
    авторизацию). Если передан ``access_token``, клиент создаётся сразу.
    Допускается создать клиент без аргументов — тогда он лениво инициализируется
    по OAuth-подключению счётчика в :meth:`load_period` (токен берётся из
    ``MetricaCounter.connection`` и при необходимости обновляется).
    ``sleep`` инъектируется для тестов.
    """

    def __init__(
        self,
        *,
        client: MetricaApiClient | None = None,
        access_token: str | None = None,
        base_url: str | None = None,
        transport: Any | None = None,
        settings: Settings | None = None,
        sleep: Callable[[float], None] = time.sleep,
        poll_interval: float = 2.0,
        max_wait_seconds: float = 600.0,
        request_path: str = DEFAULT_REQUEST_PATH,
        status_path: str = DEFAULT_STATUS_PATH,
        wrap_request: bool = True,
    ) -> None:
        self._base_url = base_url
        self._transport = transport
        self._settings = settings
        self._sleep = sleep
        self._owns_client = False
        self._lazy = False
        self._token_connection_id: int | None = None
        if client is not None:
            self.client: MetricaApiClient | None = client
        elif access_token:
            self.client = MetricaApiClient(
                access_token,
                base_url=base_url,
                transport=transport,
                settings=settings,
                sleep=sleep,
            )
            self._owns_client = True
        else:
            # Ленивая инициализация: токен возьмём из подключения счётчика.
            self.client = None
            self._lazy = True
        self.poll_interval = float(poll_interval)
        self.max_wait_seconds = float(max_wait_seconds)
        self.request_path = request_path
        self.status_path = status_path
        self.wrap_request = wrap_request

    def close(self) -> None:
        if self._owns_client and self.client is not None:
            self.client.close()

    def _require_client(self) -> MetricaApiClient:
        if self.client is None:
            raise VisitChainsError(
                "Клиент логов Метрики не инициализирован: передайте access_token, "
                "готовый MetricaApiClient или используйте load_period для счётчика из БД."
            )
        return self.client

    def _ensure_client_for_counter(self, session: Session, counter: Any) -> MetricaApiClient:
        """Возвращает API-клиент для счётчика (для ленивого режима — по токену подключения)."""
        if not self._lazy and self.client is not None:
            return self.client
        connection = getattr(counter, "connection", None)
        if connection is None:
            connection = session.get(Connection, counter.connection_id)
        if connection is None:
            raise VisitChainsError("Не найдено OAuth-подключение Метрики для счётчика. Переподключите аккаунт.")
        if self.client is not None and self._token_connection_id == connection.id:
            return self.client
        from .yandex_oauth import YandexOAuthService

        oauth = YandexOAuthService(settings=self._settings, transport=self._transport, sleep=self._sleep)
        try:
            access_token = oauth.get_access_token(session, connection)
        finally:
            oauth.close()
        if self._owns_client and self.client is not None:
            self.client.close()
        self.client = MetricaApiClient(
            access_token,
            base_url=self._base_url,
            transport=self._transport,
            settings=self._settings,
            sleep=self._sleep,
        )
        self._owns_client = True
        self._token_connection_id = connection.id
        return self.client

    # ------------------------------------------------------------- protocol

    def request_logs(
        self,
        counter_id: int | str,
        date1: str,
        date2: str,
        *,
        fields: Sequence[str] | None = None,
        source: str = "visits",
        extra_params: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Создаёт запрос выгрузки логов и возвращает объект ``log_request``."""
        client = self._require_client()
        body: dict[str, Any] = {
            "date1": date1,
            "date2": date2,
            "fields": list(fields or DEFAULT_VISIT_LOG_FIELDS),
            "source": source,
        }
        if extra_params:
            body.update(extra_params)
        payload = {"log_request": body} if self.wrap_request else body
        path = self.request_path.format(counter_id=counter_id)
        response = client.post_json(path, payload)
        return self._extract_inner(response)

    def get_log_request(self, counter_id: int | str, request_id: str) -> dict[str, Any]:
        """Возвращает текущий статус запроса выгрузки."""
        client = self._require_client()
        path = self.status_path.format(counter_id=counter_id, request_id=request_id)
        response = client.get_json(path)
        return self._extract_inner(response)

    @staticmethod
    def _extract_inner(payload: Any) -> dict[str, Any]:
        if not isinstance(payload, Mapping):
            raise VisitChainsError("Некорректный ответ Logs API Метрики: ожидался JSON-объект.")
        inner = payload.get("log_request")
        if isinstance(inner, Mapping):
            return dict(inner)
        return dict(payload)

    @staticmethod
    def extract_request_id(info: Mapping[str, Any]) -> str:
        for key in ("request_id", "id", "jobId", "job_id", "requestId"):
            value = info.get(key)
            if value not in (None, ""):
                return str(value)
        raise VisitChainsError("Logs API Метрики не вернул идентификатор запроса выгрузки.")

    @staticmethod
    def extract_status(info: Mapping[str, Any]) -> str:
        for key in ("status", "state"):
            value = info.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip().lower()
        return ""

    @staticmethod
    def extract_parts(info: Mapping[str, Any]) -> list[Any]:
        for key in ("parts", "files", "urls"):
            value = info.get(key)
            if isinstance(value, list):
                return value
        return []

    def _resolve_part_url(
        self, part: Any, *, counter_id: int | str, request_id: str, part_index: int
    ) -> str:
        if isinstance(part, str):
            url = part
        elif isinstance(part, Mapping):
            url = ""
            for key in ("uri", "url", "download_url", "downloadUrl", "href"):
                value = part.get(key)
                if isinstance(value, str) and value.strip():
                    url = value.strip()
                    break
            if not url:
                part_number = part.get("part_number", part.get("number", part_index))
                url = DEFAULT_PART_FALLBACK_PATH.format(
                    counter_id=counter_id, request_id=request_id, part_number=part_number
                )
        else:
            url = DEFAULT_PART_FALLBACK_PATH.format(
                counter_id=counter_id, request_id=request_id, part_number=part_index
            )
        if url.startswith("http://") or url.startswith("https://"):
            return url
        if not url.startswith("/"):
            url = "/" + url
        return url

    def _download_part(self, url: str) -> str:
        response = self._require_client().request("GET", url, headers={"Accept": "text/tab-separated-values, */*"})
        content = response.content or b""
        if content[:2] == b"\x1f\x8b":
            try:
                content = gzip.decompress(content)
            except OSError as exc:
                raise VisitChainsError("Не удалось распаковать gzip-часть выгрузки логов Метрики.") from exc
        return content.decode("utf-8-sig", errors="replace")

    def wait_for_log_request(
        self,
        counter_id: int | str,
        request_id: str,
        *,
        poll_interval: float | None = None,
        max_wait_seconds: float | None = None,
    ) -> dict[str, Any]:
        """Поллит статус выгрузки до готовности/ошибки/таймаута."""
        interval = float(poll_interval) if poll_interval is not None else self.poll_interval
        interval = max(interval, 0.01)
        timeout = float(max_wait_seconds) if max_wait_seconds is not None else self.max_wait_seconds
        max_attempts = max(1, int(timeout / interval) + 1)

        info: dict[str, Any] = {}
        for attempt in range(max_attempts):
            info = self.get_log_request(counter_id, request_id)
            status = self.extract_status(info)
            parts = self.extract_parts(info)
            if status in FAILED_STATUSES:
                detail = info.get("error") or info.get("error_message") or info.get("message") or ""
                message = "Метрика не смогла сформировать выгрузку логов."
                if detail:
                    message = f"{message} {detail}"
                raise VisitChainsError(message)
            if status in READY_STATUSES:
                return info
            if not status and parts:
                return info
            if status and status not in PENDING_STATUSES:
                logger.warning("Logs API вернул неизвестный статус %r — продолжаем ожидание.", status)
            if attempt + 1 < max_attempts and interval > 0:
                self._sleep(interval)
        raise VisitChainsError(
            "Не дождались готовности выгрузки логов Метрики за отведённое время. Повторите попытку позже."
        )

    def fetch_parts(
        self,
        counter_id: int | str,
        date1: str,
        date2: str,
        *,
        fields: Sequence[str] | None = None,
        source: str = "visits",
        extra_params: Mapping[str, Any] | None = None,
        poll_interval: float | None = None,
        max_wait_seconds: float | None = None,
    ) -> list[str]:
        """Полный цикл: запрос выгрузки → поллинг → скачивание всех TSV-частей."""
        created = self.request_logs(
            counter_id, date1, date2, fields=fields, source=source, extra_params=extra_params
        )
        request_id = self.extract_request_id(created)
        status = self.extract_status(created)
        parts = self.extract_parts(created)
        if status in READY_STATUSES:
            info = created
        else:
            info = self.wait_for_log_request(
                counter_id, request_id, poll_interval=poll_interval, max_wait_seconds=max_wait_seconds
            )
        parts = self.extract_parts(info) or parts
        if not parts:
            # Иногда ссылка на результат лежит в одном поле.
            single = ""
            for key in ("uri", "url", "download_url", "downloadUrl", "result_url"):
                value = info.get(key)
                if isinstance(value, str) and value.strip():
                    single = value.strip()
                    break
            if single:
                parts = [single]
        if not parts:
            raise VisitChainsError("Logs API Метрики не вернул ссылок на части выгрузки.")
        texts: list[str] = []
        for index, part in enumerate(parts):
            url = self._resolve_part_url(part, counter_id=counter_id, request_id=request_id, part_index=index)
            texts.append(self._download_part(url))
        return texts

    def fetch_tsv(
        self,
        counter_id: int | str,
        date1: str,
        date2: str,
        *,
        fields: Sequence[str] | None = None,
        source: str = "visits",
        poll_interval: float | None = None,
        max_wait_seconds: float | None = None,
    ) -> str:
        """Возвращает склеенный TSV-текст выгрузки (все части через перевод строки)."""
        parts = self.fetch_parts(
            counter_id,
            date1,
            date2,
            fields=fields,
            source=source,
            poll_interval=poll_interval,
            max_wait_seconds=max_wait_seconds,
        )
        return "\n".join(part.rstrip("\n") for part in parts if part.strip())

    def fetch_visits(
        self,
        counter_id: int,
        date1: str,
        date2: str,
        *,
        fields: Sequence[str] | None = None,
        version: int | None = None,
        sign: int | None = None,
        poll_interval: float | None = None,
        max_wait_seconds: float | None = None,
    ) -> list[VisitChainRow]:
        """Скачивает и разбирает цепочки визитов в :class:`VisitChainRow`."""
        parts = self.fetch_parts(
            counter_id,
            date1,
            date2,
            fields=fields,
            source="visits",
            poll_interval=poll_interval,
            max_wait_seconds=max_wait_seconds,
        )
        rows: list[VisitChainRow] = []
        for part in parts:
            if part.strip():
                rows.extend(parse_visits_tsv(part, counter_id, version=version, sign=sign))
        return rows

    def load_period(
        self,
        session: Session,
        counter: MetricaCounter,
        date1: date | datetime | str,
        date2: date | datetime | str,
        *,
        version: int | None = None,
        fields: Sequence[str] | None = None,
        chunk_size: int = 500,
        commit: bool = True,
    ) -> int:
        """Загружает цепочки визитов за период для счётчика из БД и импортирует их.

        В ленивом режиме (клиент создан без ``access_token``) токен берётся из
        OAuth-подключения счётчика и при необходимости обновляется. Возвращает
        количество импортированных строк.
        """
        self._ensure_client_for_counter(session, counter)
        rows = self.fetch_visits(
            str(counter.external_id),
            _iso_date(date1),
            _iso_date(date2),
            fields=fields,
            version=version,
        )
        return import_visit_chains(session, counter.id, rows, chunk_size=chunk_size, commit=commit)


def _iso_date(value: date | datetime | str) -> str:
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


def sync_visit_chains(
    session: Session,
    counter_id: int,
    date1: date | datetime | str,
    date2: date | datetime | str,
    *,
    logs_client: MetricaLogsClient,
    fields: Sequence[str] | None = None,
    version: int | None = None,
    chunk_size: int = 500,
    commit: bool = True,
) -> int:
    """Загружает цепочки визитов за период через Logs API и импортирует в БД."""
    rows = logs_client.fetch_visits(
        str(counter_id), _iso_date(date1), _iso_date(date2), fields=fields, version=version
    )
    return import_visit_chains(session, counter_id, rows, chunk_size=chunk_size, commit=commit)
