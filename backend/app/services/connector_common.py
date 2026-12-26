"""Общие утилиты коннекторов Яндекс Директа и Яндекс Метрики.

Модуль содержит:
- ``bulk_upsert`` — переносимый (SQLite + PostgreSQL) идемпотентный upsert
  чанками через ``INSERT ... ON CONFLICT DO UPDATE``;
- нормализацию справочников API (пол, возраст, платёжеспособность, устройства,
  ОС, браузеры, гео, кампании) в русские подписи;
- разбор чисел/дат из табличных отчётов и периодов в границах Europe/Moscow.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time
from typing import Any, TypeVar
from zoneinfo import ZoneInfo

from sqlalchemy import Table, and_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import Base
from ..timeutil import naive_utcnow

logger = logging.getLogger(__name__)

ModelType = TypeVar("ModelType", bound=Base)

UNKNOWN_LABEL = "Не определено"
OTHER_LABEL = "Другое"


# ---------------------------------------------------------------------------
# Идемпотентный bulk upsert
# ---------------------------------------------------------------------------


def _resolve_table(model: type[Base] | Table) -> Table:
    if isinstance(model, Table):
        return model
    table = getattr(model, "__table__", None)
    if not isinstance(table, Table):
        raise ValueError("Модель для bulk_upsert должна быть ORM-классом или таблицей SQLAlchemy.")
    return table


def _dedupe_rows(
    rows: Sequence[Mapping[str, Any]], conflict_cols: Sequence[str]
) -> list[dict[str, Any]]:
    """Убирает дубли по ключу конфликта (оставляет последнюю строку).

    PostgreSQL не позволяет в одном ``INSERT ... ON CONFLICT DO UPDATE``
    обновить одну и ту же строку дважды, поэтому дедупликация обязательна.
    """
    deduped: dict[tuple[Any, ...], dict[str, Any]] = {}
    for row in rows:
        key = tuple(row.get(col) for col in conflict_cols)
        deduped[key] = dict(row)
    return list(deduped.values())


def build_upsert_statement(
    dialect: str,
    model: type[Base] | Table,
    rows: Sequence[Mapping[str, Any]],
    conflict_cols: Sequence[str],
    update_cols: Sequence[str] | None = None,
    *,
    values_override: Mapping[str, Any] | None = None,
) -> Any:
    """Строит ``INSERT ... ON CONFLICT DO UPDATE`` для SQLite или PostgreSQL.

    Строки должны иметь одинаковый набор колонок (вызывающий код группирует их
    по набору ключей). Используется внутри ``bulk_upsert`` и в тестах для
    проверки компиляции под оба диалекта.
    """
    if dialect not in {"sqlite", "postgresql"}:
        raise ValueError(f"Диалект {dialect!r} не поддерживается ON CONFLICT.")
    table = _resolve_table(model)
    chunk = [dict(row) for row in rows]
    if not chunk:
        raise ValueError("Нельзя построить INSERT без строк.")
    columns = list(chunk[0].keys())
    conflict_elems = [table.c[col] for col in conflict_cols]
    stmt = sqlite_insert(table).values(chunk) if dialect == "sqlite" else pg_insert(table).values(chunk)

    resolved_update = [c for c in (update_cols or []) if c in columns and c not in conflict_cols]
    update_set: dict[str, Any] = {col: stmt.excluded[col] for col in resolved_update}
    for col, value in (values_override or {}).items():
        if col in table.c and col not in conflict_cols:
            update_set[col] = value

    if update_set:
        return stmt.on_conflict_do_update(index_elements=conflict_elems, set_=update_set)
    return stmt.on_conflict_do_nothing(index_elements=conflict_elems)


def _exec_statement(session: Session, dialect: str, table: Table, chunk: list[dict[str, Any]],
                    conflict_cols: Sequence[str], update_cols: Sequence[str],
                    values_override: Mapping[str, Any]) -> None:
    stmt = build_upsert_statement(
        dialect,
        table,
        chunk,
        conflict_cols,
        update_cols,
        values_override=values_override,
    )
    session.execute(stmt)


def _fallback_upsert(session: Session, table: Table, rows: list[dict[str, Any]],
                     conflict_cols: Sequence[str], update_cols: Sequence[str],
                     values_override: Mapping[str, Any]) -> None:
    """Переносимый вариант для диалектов без ON CONFLICT (на всякий случай)."""
    for row in rows:
        conditions = [table.c[col] == row.get(col) for col in conflict_cols]
        existing_id = session.execute(select(table.c.id).where(and_(*conditions))).first()
        if existing_id is not None:
            values = {col: row[col] for col in update_cols if col in row and col not in conflict_cols}
            values.update(values_override)
            if values:
                session.execute(update(table).where(and_(*conditions)).values(**values))
        else:
            session.execute(table.insert().values(**row))


def bulk_upsert(
    session: Session,
    model: type[Base] | Table,
    rows: Iterable[Mapping[str, Any]],
    conflict_cols: Sequence[str],
    update_cols: Sequence[str] | None = None,
    *,
    chunk_size: int = 500,
    touch_updated_at: bool = True,
) -> int:
    """Идемпотентно вставляет/обновляет строки чанками.

    Поддерживает SQLite и PostgreSQL через ``insert().on_conflict_do_update``.
    Возвращает количество обработанных уникальных строк (после дедупликации
    по ``conflict_cols``). Транзакцию не коммитит — это делает вызывающий код.

    :param session: сессия SQLAlchemy.
    :param model: ORM-модель или таблица.
    :param rows: итерируемое словарей значений колонок.
    :param conflict_cols: колонки уникального ограничения (цель ON CONFLICT).
    :param update_cols: какие колонки обновлять при конфликте; по умолчанию —
        все переданные в строках, кроме конфликтных.
    :param chunk_size: размер одного INSERT-запроса.
    :param touch_updated_at: если у таблицы есть ``updated_at`` и он не передан
        явно — проставлять ``naive_utcnow()`` при обновлении существующих строк.
    """
    table = _resolve_table(model)
    table_cols = set(table.c.keys())
    if not conflict_cols:
        raise ValueError("Не указаны колонки конфликта для bulk_upsert.")
    missing_conflict = [c for c in conflict_cols if c not in table_cols]
    if missing_conflict:
        raise ValueError(
            f"Колонки конфликта не найдены в таблице {table.name}: {', '.join(missing_conflict)}."
        )
    if chunk_size <= 0:
        raise ValueError("Размер чанка для bulk_upsert должен быть положительным.")

    raw_rows = [dict(r) for r in rows]
    if not raw_rows:
        return 0

    for row in raw_rows:
        unknown = [c for c in row if c not in table_cols]
        if unknown:
            raise ValueError(
                f"Неизвестные колонки для таблицы {table.name}: {', '.join(sorted(unknown))}."
            )

    deduped = _dedupe_rows(raw_rows, conflict_cols)
    all_keys: list[str] = []
    for row in deduped:
        for key in row:
            if key not in all_keys:
                all_keys.append(key)

    if update_cols is None:
        resolved_update = [c for c in all_keys if c not in conflict_cols and c != "updated_at"]
        if "updated_at" in all_keys and "updated_at" not in conflict_cols:
            resolved_update.append("updated_at")
    else:
        resolved_update = [c for c in update_cols if c not in conflict_cols]
        missing_update = [c for c in resolved_update if c not in table_cols]
        if missing_update:
            raise ValueError(
                f"Колонки обновления не найдены в таблице {table.name}: {', '.join(missing_update)}."
            )

    values_override: dict[str, Any] = {}
    if (
        touch_updated_at
        and "updated_at" in table_cols
        and "updated_at" not in conflict_cols
        and "updated_at" not in resolved_update
    ):
        values_override["updated_at"] = naive_utcnow()

    # Группируем строки с одинаковым набором ключей, чтобы колонки в одном
    # INSERT были согласованы (например, если часть строк опускает необязательное поле).
    groups: dict[tuple[str, ...], list[dict[str, Any]]] = {}
    for row in deduped:
        groups.setdefault(tuple(sorted(row.keys())), []).append(row)

    bind = session.get_bind()
    dialect = bind.dialect.name
    processed = 0
    for group_rows in groups.values():
        for start in range(0, len(group_rows), chunk_size):
            chunk = group_rows[start:start + chunk_size]
            if dialect in {"sqlite", "postgresql"}:
                _exec_statement(session, dialect, table, chunk, conflict_cols, resolved_update, values_override)
            else:  # pragma: no cover - экзотические диалекты
                _fallback_upsert(session, table, chunk, conflict_cols, resolved_update, values_override)
            processed += len(chunk)
    session.flush()
    return processed


# ---------------------------------------------------------------------------
# Нормализация справочников
# ---------------------------------------------------------------------------


def _clean(value: Any) -> str:
    if value is None:
        return ""
    text = str(value).replace("\xa0", " ").strip()
    return re.sub(r"\s+", " ", text)


def _key(value: Any) -> str:
    """Ключ для сопоставления справочников: нижний регистр, ё→е, пробелы/дефисы."""
    text = _clean(value).lower().replace("ё", "е")
    return text


def _compact(value: Any) -> str:
    """Ключ без пробелов и разделителей: «Top 2–5%» → «top25»."""
    text = _key(value).replace("–", "-").replace("—", "-")
    return re.sub(r"[\s_\-%]+", "", text)


# --- Пол --------------------------------------------------------------------

GENDER_MALE = "Мужчины"
GENDER_FEMALE = "Женщины"

_GENDER_ALIASES: dict[str, str] = {
    "male": GENDER_MALE,
    "m": GENDER_MALE,
    "man": GENDER_MALE,
    "men": GENDER_MALE,
    "gender_male": GENDER_MALE,
    "мужчины": GENDER_MALE,
    "мужской": GENDER_MALE,
    "муж": GENDER_MALE,
    "female": GENDER_FEMALE,
    "f": GENDER_FEMALE,
    "woman": GENDER_FEMALE,
    "women": GENDER_FEMALE,
    "gender_female": GENDER_FEMALE,
    "женщины": GENDER_FEMALE,
    "женский": GENDER_FEMALE,
    "жен": GENDER_FEMALE,
    "unknown": UNKNOWN_LABEL,
    "undefined": UNKNOWN_LABEL,
    "gender_unknown": UNKNOWN_LABEL,
    "не определено": UNKNOWN_LABEL,
    "не указан": UNKNOWN_LABEL,
}


def normalize_gender(value: Any) -> str:
    """Пол → «Мужчины» / «Женщины» / «Не определено» (пусто → "")."""
    raw = _clean(value)
    if not raw:
        return ""
    if raw in (GENDER_MALE, GENDER_FEMALE, UNKNOWN_LABEL):
        return raw
    return _GENDER_ALIASES.get(_key(raw), _GENDER_ALIASES.get(_compact(raw), UNKNOWN_LABEL))


# --- Возраст ----------------------------------------------------------------

AGE_UNDER_18 = "До 18"
AGE_18_24 = "18–24"
AGE_25_34 = "25–34"
AGE_35_44 = "35–44"
AGE_45_54 = "45–54"
AGE_55_PLUS = "55+"

_AGE_CANONICAL: dict[str, str] = {
    "0-17": AGE_UNDER_18,
    "0-18": AGE_UNDER_18,
    "до 18": AGE_UNDER_18,
    "до 18 лет": AGE_UNDER_18,
    "under 18": AGE_UNDER_18,
    "18-24": AGE_18_24,
    "18-25": AGE_18_24,
    "25-34": AGE_25_34,
    "25-35": AGE_25_34,
    "35-44": AGE_35_44,
    "35-45": AGE_35_44,
    "45-54": AGE_45_54,
    "45-55": AGE_45_54,
    "55+": AGE_55_PLUS,
    "55 и старше": AGE_55_PLUS,
    "55-99": AGE_55_PLUS,
    "55-inf": AGE_55_PLUS,
    "55_inf": AGE_55_PLUS,
    "55-": AGE_55_PLUS,
    "старше 55": AGE_55_PLUS,
    "60+": "60+",
    "unknown": UNKNOWN_LABEL,
    "не определено": UNKNOWN_LABEL,
    "не указан": UNKNOWN_LABEL,
}


def normalize_age(value: Any) -> str:
    """Возрастной интервал → «До 18», «18–24», «25–34», «35–44», «45–54», «55+»."""
    raw = _clean(value)
    if not raw:
        return ""
    if raw in {AGE_UNDER_18, AGE_18_24, AGE_25_34, AGE_35_44, AGE_45_54, AGE_55_PLUS, UNKNOWN_LABEL}:
        return raw
    key = _key(raw)
    if key.startswith("age_"):
        key = key[4:]
    # «18 - 24», «18_24», «18–24» → «18-24»
    key = key.replace("–", "-").replace("—", "-").replace("_", "-")
    key = re.sub(r"\s*-\s*", "-", key)
    key = re.sub(r"\s+", " ", key).strip()
    if key in _AGE_CANONICAL:
        return _AGE_CANONICAL[key]
    # «18-24 года», «25-34 лет» и т. п.
    short = re.sub(r"\s*(год|года|лет|г\.?)$", "", key).strip()
    if short in _AGE_CANONICAL:
        return _AGE_CANONICAL[short]
    if key.startswith("до") or key.startswith("under"):
        return AGE_UNDER_18
    if "+" in key:
        digits = re.findall(r"\d+", key)
        if digits:
            return f"{digits[0]}+" if digits[0] == "60" else AGE_55_PLUS
    return UNKNOWN_LABEL


# --- Платёжеспособность (IncomeGrade) ---------------------------------------

INCOME_TOP_1 = "Топ 1%"
INCOME_TOP_2_5 = "2–5%"
INCOME_TOP_6_10 = "6–10%"
INCOME_OTHER = "Остальные"


def normalize_income_grade(value: Any) -> str:
    """Уровень дохода (IncomeGrade) → «Топ 1%», «2–5%», «6–10%», «Остальные»."""
    raw = _clean(value)
    if not raw:
        return ""
    if raw in {INCOME_TOP_1, INCOME_TOP_2_5, INCOME_TOP_6_10, INCOME_OTHER, UNKNOWN_LABEL}:
        return raw
    compact = _compact(raw)
    if compact in {"top1", "top1percent", "top1p", "incomegradetop1", "incomegradetop1percent", "топ1", "1"}:
        return INCOME_TOP_1
    if compact in {
        "top25", "top25percent", "top2_5", "top2_5percent", "incomegradetop25",
        "incomegradetop25percent", "топ25", "25",
    }:
        return INCOME_TOP_2_5
    if compact in {"top610", "top610percent", "incomegradetop610", "incomegradetop610percent", "топ610", "610"}:
        return INCOME_TOP_6_10
    if compact in {"other", "others", "rest", "incomegradeother", "остальные", "прочие"}:
        return INCOME_OTHER
    if compact.startswith("top1"):
        return INCOME_TOP_1
    if compact.startswith("top25") or compact.startswith("top2"):
        return INCOME_TOP_2_5
    if compact.startswith("top610") or compact.startswith("top6"):
        return INCOME_TOP_6_10
    if "other" in compact or "остальн" in compact or "проч" in compact:
        return INCOME_OTHER
    return UNKNOWN_LABEL


# --- Устройства, платформа, ОС, браузер -------------------------------------

DEVICE_DESKTOP = "Компьютеры"
DEVICE_SMARTPHONE = "Смартфоны"
DEVICE_TABLET = "Планшеты"
DEVICE_TV = "ТВ"


def normalize_device_type(value: Any) -> str:
    """Тип устройства → «Смартфоны», «Компьютеры», «Планшеты», «ТВ», «Другое»."""
    raw = _clean(value)
    if not raw:
        return ""
    if raw in {DEVICE_DESKTOP, DEVICE_SMARTPHONE, DEVICE_TABLET, DEVICE_TV, OTHER_LABEL}:
        return raw
    key = _compact(raw)
    if key in {"smartphone", "mobile", "phone", "cellphone", "смартфон", "смартфоны", "телефон", "мобильные", "mobilephone"}:
        return DEVICE_SMARTPHONE
    if key in {"desktop", "desktoponly", "pc", "computer", "компьютер", "компьютеры", "пк", "десктоп"}:
        return DEVICE_DESKTOP
    if key in {"tablet", "tablets", "планшет", "планшеты"}:
        return DEVICE_TABLET
    if key in {"tv", "tvdevice", "тв", "телевизор"}:
        return DEVICE_TV
    return OTHER_LABEL


def normalize_mobile_platform(value: Any) -> str:
    """Мобильная платформа (Директ: MobilePlatform) → «Android» / «iOS» / «Другое»."""
    raw = _clean(value)
    if not raw:
        return ""
    if raw in {"Android", "iOS", OTHER_LABEL}:
        return raw
    key = _compact(raw)
    if key in {"android", "андроид"}:
        return "Android"
    if key in {"ios", "iphone", "иос", "iosplatform"}:
        return "iOS"
    if key in {"other", "unknown", "другое", "другие"}:
        return OTHER_LABEL
    return raw[:32]


_OS_ALIASES: dict[str, str] = {
    "android": "Android",
    "ios": "iOS",
    "iphone": "iOS",
    "ipados": "iPadOS",
    "windows": "Windows",
    "win": "Windows",
    "macos": "macOS",
    "macosx": "macOS",
    "osx": "macOS",
    "mac": "macOS",
    "linux": "Linux",
    "ubuntu": "Linux",
    "chromeos": "Chrome OS",
    "other": OTHER_LABEL,
    "unknown": UNKNOWN_LABEL,
    "другое": OTHER_LABEL,
    "не определено": UNKNOWN_LABEL,
}


def normalize_os(value: Any) -> str:
    """Операционная система → «Android», «iOS», «Windows», «macOS», «Linux» и т. д."""
    raw = _clean(value)
    if not raw:
        return ""
    key = _compact(raw)
    if key in _OS_ALIASES:
        return _OS_ALIASES[key]
    return raw[:32]


_BROWSER_ALIASES: dict[str, str] = {
    "chrome": "Chrome",
    "googlechrome": "Chrome",
    "chromeheadless": "Chrome",
    "chromium": "Chrome",
    "yabrowser": "Яндекс Браузер",
    "yandexbrowser": "Яндекс Браузер",
    "яндексбраузер": "Яндекс Браузер",
    "safari": "Safari",
    "mobilesafari": "Safari",
    "firefox": "Firefox",
    "mozillafirefox": "Firefox",
    "mozilla": "Firefox",
    "edge": "Microsoft Edge",
    "microsoftedge": "Microsoft Edge",
    "edg": "Microsoft Edge",
    "opera": "Opera",
    "operamini": "Opera",
    "ie": "Internet Explorer",
    "msie": "Internet Explorer",
    "internetexplorer": "Internet Explorer",
    "androidbrowser": "Android Browser",
    "samsunginternet": "Samsung Internet",
    "ucbrowser": "UC Browser",
    "other": OTHER_LABEL,
    "unknown": UNKNOWN_LABEL,
    "другое": OTHER_LABEL,
    "не определено": UNKNOWN_LABEL,
}


def normalize_browser(value: Any) -> str:
    """Браузер → «Chrome», «Яндекс Браузер», «Safari», «Firefox» и т. д."""
    raw = _clean(value)
    if not raw:
        return ""
    key = _compact(raw)
    if key in _BROWSER_ALIASES:
        return _BROWSER_ALIASES[key]
    return raw[:32]


# --- Гео --------------------------------------------------------------------

GEO_COUNTRY_ALIASES: dict[str, str] = {
    "russia": "Россия",
    "russianfederation": "Россия",
    "rf": "Россия",
    "россия": "Россия",
    "российскаяфедерация": "Россия",
    "belarus": "Беларусь",
    "беларусь": "Беларусь",
    "белоруссия": "Беларусь",
    "kazakhstan": "Казахстан",
    "казахстан": "Казахстан",
    "ukraine": "Украина",
    "украина": "Украина",
    "uzbekistan": "Узбекистан",
    "узбекистан": "Узбекистан",
    "kyrgyzstan": "Кыргызстан",
    "кыргызстан": "Кыргызстан",
    "armenia": "Армения",
    "армения": "Армения",
    "azerbaijan": "Азербайджан",
    "азербайджан": "Азербайджан",
    "georgia": "Грузия",
    "грузия": "Грузия",
    "moldova": "Молдова",
    "молдова": "Молдова",
    "turkey": "Турция",
    "turkiye": "Турция",
    "турция": "Турция",
    "germany": "Германия",
    "германия": "Германия",
    "usa": "США",
    "unitedstates": "США",
    "сша": "США",
    "france": "Франция",
    "франция": "Франция",
    "italy": "Италия",
    "italia": "Италия",
    "spain": "Испания",
    "poland": "Польша",
    "unitedkingdom": "Великобритания",
    "uk": "Великобритания",
    "cyprus": "Кипр",
    "кипр": "Кипр",
    "israel": "Израиль",
    "израиль": "Израиль",
    "china": "Китай",
    "китай": "Китай",
    "india": "Индия",
    "индия": "Индия",
    "other": OTHER_LABEL,
    "unknown": UNKNOWN_LABEL,
    "другое": OTHER_LABEL,
    "не определено": UNKNOWN_LABEL,
}


def normalize_geo_name(value: Any) -> str:
    """Название гео-объекта: чистка пробелов + перевод частых стран на русский."""
    raw = _clean(value)
    if not raw:
        return ""
    compact = _compact(raw)
    if compact in GEO_COUNTRY_ALIASES:
        return GEO_COUNTRY_ALIASES[compact]
    # Регион/город: убираем лишние пробелы, сохраняем название; ограничиваем длину.
    return raw[:128]


def normalize_geo_country(value: Any) -> str:
    return normalize_geo_name(value)


def normalize_geo_region(value: Any) -> str:
    return normalize_geo_name(value)


def normalize_geo_city(value: Any) -> str:
    return normalize_geo_name(value)


# --- Идентификатор кампании из UTM / Метрики --------------------------------

_CAMPAIGN_PREFIX_RE = re.compile(r"^(\d+)(?:[_\-\s:].*)?$")


def normalize_campaign_ext(value: Any) -> str:
    """Извлекает идентификатор кампании Директа из значения UTM Campaign / ID.

    «123456» и «123456_весенняя-акция» → «123456» (числовой ID кампании
    Директа); нечисловые значения (например, «summer_sale») сохраняются как
    есть, чтобы не терять разрезы по UTM-кампаниям.
    """
    raw = _clean(value)
    if not raw:
        return ""
    match = _CAMPAIGN_PREFIX_RE.match(raw)
    if match:
        return match.group(1)
    return raw[:64]


# ---------------------------------------------------------------------------
# Разбор чисел, дат и периодов
# ---------------------------------------------------------------------------

_EMPTY_NUMBERS = {"", "--", "-", "—", "–", "nan", "none", "null", "n/a", "na"}


def parse_number(value: Any) -> float | None:
    """Число из ответа API («--», пусто, NaN → None; запятая как разделитель)."""
    if value is None or isinstance(value, bool):
        return None if value is None else float(value)
    if isinstance(value, (int, float)):
        if value != value:  # NaN
            return None
        return float(value)
    text = str(value).strip().replace("\xa0", "").replace(" ", "")
    if text.lower() in _EMPTY_NUMBERS:
        return None
    text = text.replace("%", "").replace("₽", "").replace("руб.", "").replace("руб", "")
    if "," in text and "." in text:
        # «1 234,56» и «1,234.56» — определяем по последнему разделителю.
        if text.rfind(",") > text.rfind("."):
            text = text.replace(".", "").replace(",", ".")
        else:
            text = text.replace(",", "")
    elif "," in text:
        text = text.replace(",", ".")
    try:
        return float(text)
    except ValueError:
        return None


def parse_int(value: Any, default: int = 0) -> int:
    number = parse_number(value)
    if number is None:
        return default
    return int(round(number))


def parse_date_value(value: Any) -> date | None:
    """Дата из ответа API: date/datetime/«YYYY-MM-DD»/«DD.MM.YYYY»/ISO."""
    if value is None:
        return None
    if isinstance(value, datetime):
        if value.tzinfo is not None:
            return value.astimezone(_tz()).date()
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip()
    if not text:
        return None
    if "T" in text or " " in text:
        text = re.split(r"[T ]", text, maxsplit=1)[0]
    for fmt in ("%Y-%m-%d", "%d.%m.%Y", "%Y/%m/%d"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def _tz() -> ZoneInfo:
    return ZoneInfo(get_settings().timezone)


@dataclass(frozen=True)
class Period:
    """Период дат включительно (в часовом поясе проекта, по умолчанию Europe/Moscow)."""

    start: date
    end: date

    def days(self) -> int:
        return (self.end - self.start).days + 1

    def as_tuple(self) -> tuple[date, date]:
        return self.start, self.end


def _coerce_date(value: date | datetime | str | None, *, field_name: str, tz: ZoneInfo) -> date:
    if isinstance(value, datetime):
        if value.tzinfo is not None:
            return value.astimezone(tz).date()
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        parsed = parse_date_value(value)
        if parsed is not None:
            return parsed
    raise ValueError(f"Некорректная дата ({field_name}): {value!r}. Ожидается ГГГГ-ММ-ДД.")


def resolve_period(
    start: date | datetime | str,
    end: date | datetime | str,
    *,
    tz_name: str | None = None,
) -> Period:
    """Приводит границы периода к датам в Europe/Moscow и проверяет порядок.

    Осознанно работаем с календарными датами: API Директа и Метрики отдают
    статистику по дням в часовом поясе аккаунта/счётчика (для РФ — Europe/Moscow).
    """
    tz = ZoneInfo(tz_name or get_settings().timezone)
    start_date = _coerce_date(start, field_name="начало периода", tz=tz)
    end_date = _coerce_date(end, field_name="окончание периода", tz=tz)
    if end_date < start_date:
        raise ValueError(
            f"Дата начала периода ({start_date:%d.%m.%Y}) больше даты окончания ({end_date:%d.%m.%Y})."
        )
    return Period(start=start_date, end=end_date)


def msk_day_bounds(start: date, end: date, *, tz_name: str | None = None) -> tuple[datetime, datetime]:
    """Границы дней в Europe/Moscow: [00:00:00 первого дня; 23:59:59.999999 последнего]."""
    tz = ZoneInfo(tz_name or get_settings().timezone)
    begin = datetime.combine(start, time.min, tzinfo=tz)
    finish = datetime.combine(end, time.max, tzinfo=tz)
    return begin, finish


def utc_to_msk_naive(value: datetime) -> datetime:
    """Переводит aware/naive-UTC время в наивное локальное время Europe/Moscow."""
    tz = _tz()
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(tz).replace(tzinfo=None)
