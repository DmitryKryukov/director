from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest
from conftest_connectors import db_session, make_ad_account, make_connection  # noqa: F401
from sqlalchemy import select, text
from sqlalchemy.dialects import postgresql, sqlite

from app.models import Campaign
from app.services.connector_common import (
    build_upsert_statement,
    bulk_upsert,
    msk_day_bounds,
    normalize_age,
    normalize_browser,
    normalize_campaign_ext,
    normalize_device_type,
    normalize_gender,
    normalize_geo_country,
    normalize_geo_name,
    normalize_income_grade,
    normalize_mobile_platform,
    normalize_os,
    parse_date_value,
    parse_int,
    parse_number,
    resolve_period,
)

# ---------------------------------------------------------------------------
# bulk_upsert
# ---------------------------------------------------------------------------


def test_bulk_upsert_inserts_and_updates_idempotently(db_session):
    connection = make_connection(db_session)
    account = make_ad_account(db_session, connection)

    rows = [
        {
            "account_id": account.id,
            "external_id": "1",
            "name": "Кампания 1",
            "campaign_type": "TEXT_CAMPAIGN",
            "state": "ON",
            "status": "ACCEPTED",
            "start_date": date(2026, 1, 1),
        }
    ]
    assert bulk_upsert(
        db_session, Campaign, rows, ["account_id", "external_id"],
        ["name", "campaign_type", "state", "status", "start_date"],
    ) == 1
    db_session.commit()

    rows[0]["name"] = "Кампания 1 (обновлено)"
    rows[0]["status"] = "REJECTED"
    assert bulk_upsert(
        db_session, Campaign, rows, ["account_id", "external_id"],
        ["name", "campaign_type", "state", "status", "start_date"],
    ) == 1
    db_session.commit()

    campaigns = db_session.execute(select(Campaign)).scalars().all()
    assert len(campaigns) == 1
    assert campaigns[0].name == "Кампания 1 (обновлено)"
    assert campaigns[0].status == "REJECTED"


def test_bulk_upsert_deduplicates_within_batch_and_uses_last_row(db_session):
    connection = make_connection(db_session)
    account = make_ad_account(db_session, connection)
    rows = [
        {"account_id": account.id, "external_id": "1", "name": "Первая", "state": "ON"},
        {"account_id": account.id, "external_id": "1", "name": "Вторая", "state": "OFF"},
        {"account_id": account.id, "external_id": "2", "name": "Другая", "state": "ON"},
    ]
    processed = bulk_upsert(db_session, Campaign, rows, ["account_id", "external_id"], ["name", "state"])
    db_session.commit()
    assert processed == 2
    campaigns = {c.external_id: c for c in db_session.execute(select(Campaign)).scalars().all()}
    assert set(campaigns) == {"1", "2"}
    assert campaigns["1"].name == "Вторая"
    assert campaigns["1"].state == "OFF"


def test_bulk_upsert_empty_rows_returns_zero(db_session):
    assert bulk_upsert(db_session, Campaign, [], ["account_id", "external_id"]) == 0


def test_bulk_upsert_chunks_and_handles_mixed_row_keys(db_session):
    connection = make_connection(db_session)
    account = make_ad_account(db_session, connection)
    rows = [
        {"account_id": account.id, "external_id": str(i), "name": f"Кампания {i}", "state": "ON"}
        for i in range(4)
    ]
    # Строка с другим набором ключей (status вместо state) — проверяем
    # группировку по набору колонок и чанкование.
    rows.append({"account_id": account.id, "external_id": "4", "name": "Кампания 4", "status": "DRAFT"})
    processed = bulk_upsert(
        db_session, Campaign, rows, ["account_id", "external_id"], chunk_size=2
    )
    db_session.commit()
    assert processed == 5
    assert len(db_session.execute(select(Campaign)).scalars().all()) == 5


def test_bulk_upsert_touches_updated_at(db_session):
    connection = make_connection(db_session)
    account = make_ad_account(db_session, connection)
    old_time = datetime(2020, 1, 1, 12, 0, 0)
    row = {"account_id": account.id, "external_id": "9", "name": "Старая", "updated_at": old_time}
    bulk_upsert(db_session, Campaign, [row], ["account_id", "external_id"], ["name"])
    db_session.commit()
    campaign = db_session.execute(select(Campaign).where(Campaign.external_id == "9")).scalar_one()
    assert campaign.name == "Старая"
    assert campaign.updated_at == old_time

    bulk_upsert(
        db_session,
        Campaign,
        [{"account_id": account.id, "external_id": "9", "name": "Новая"}],
        ["account_id", "external_id"],
        ["name"],
    )
    db_session.commit()
    db_session.refresh(campaign)
    assert campaign.name == "Новая"
    assert campaign.updated_at > old_time


def test_bulk_upsert_validation_errors(db_session):
    with pytest.raises(ValueError, match="Не указаны колонки конфликта"):
        bulk_upsert(db_session, Campaign, [{"external_id": "1"}], [])
    with pytest.raises(ValueError, match="Колонки конфликта не найдены"):
        bulk_upsert(db_session, Campaign, [{"external_id": "1"}], ["missing_col"])
    with pytest.raises(ValueError, match="Неизвестные колонки"):
        bulk_upsert(db_session, Campaign, [{"external_id": "1", "bogus": 1}], ["external_id"])
    with pytest.raises(ValueError, match="положительным"):
        bulk_upsert(db_session, Campaign, [{"external_id": "1"}], ["external_id"], chunk_size=0)


def test_build_upsert_statement_compiles_for_sqlite_and_postgresql():
    rows = [{"account_id": 1, "external_id": "10", "name": "Тест", "updated_at": datetime(2026, 1, 1)}]
    sqlite_stmt = build_upsert_statement(
        "sqlite",
        Campaign,
        rows,
        ["account_id", "external_id"],
        ["name", "updated_at"],
    )
    sqlite_sql = str(sqlite_stmt.compile(dialect=sqlite.dialect()))
    assert "ON CONFLICT (account_id, external_id) DO UPDATE SET" in sqlite_sql
    assert "excluded.name" in sqlite_sql

    pg_stmt = build_upsert_statement(
        "postgresql",
        Campaign,
        rows,
        ["account_id", "external_id"],
        ["name", "updated_at"],
    )
    pg_sql = str(pg_stmt.compile(dialect=postgresql.dialect()))
    assert "ON CONFLICT (account_id, external_id) DO UPDATE SET" in pg_sql
    assert "excluded.name" in pg_sql

    do_nothing = build_upsert_statement("postgresql", Campaign, rows, ["account_id", "external_id"], [])
    assert "DO NOTHING" in str(do_nothing.compile(dialect=postgresql.dialect()))

    with pytest.raises(ValueError, match="не поддерживается"):
        build_upsert_statement("mysql", Campaign, rows, ["account_id"])


def test_bulk_upsert_works_with_raw_table_and_ignores_conflict_cols_in_update(db_session):
    connection = make_connection(db_session)
    account = make_ad_account(db_session, connection)
    rows = [{"account_id": account.id, "external_id": "77", "name": "Через таблицу"}]
    processed = bulk_upsert(
        db_session,
        Campaign.__table__,
        rows,
        ["account_id", "external_id"],
        update_cols=["name", "external_id"],
    )
    db_session.commit()
    assert processed == 1
    stored = db_session.execute(text("SELECT name FROM campaigns WHERE external_id = '77'")).scalar_one()
    assert stored == "Через таблицу"


# ---------------------------------------------------------------------------
# Нормализация справочников
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("male", "Мужчины"),
        ("M", "Мужчины"),
        ("GENDER_MALE", "Мужчины"),
        ("female", "Женщины"),
        ("f", "Женщины"),
        ("женский", "Женщины"),
        ("unknown", "Не определено"),
        ("", ""),
        (None, ""),
        ("Мужчины", "Мужчины"),
    ],
)
def test_normalize_gender(raw, expected):
    assert normalize_gender(raw) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("18-24", "18–24"),
        ("18 - 24", "18–24"),
        ("AGE_25_34", "25–34"),
        ("35-44", "35–44"),
        ("45-54", "45–54"),
        ("55+", "55+"),
        ("age_55_inf", "55+"),
        ("55 и старше", "55+"),
        ("0-17", "До 18"),
        ("AGE_0_17", "До 18"),
        ("25-34 года", "25–34"),
        ("unknown", "Не определено"),
        ("", ""),
    ],
)
def test_normalize_age(raw, expected):
    assert normalize_age(raw) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("TOP_1", "Топ 1%"),
        ("TOP_1_PERCENT", "Топ 1%"),
        ("top_1_percent", "Топ 1%"),
        ("Топ 1%", "Топ 1%"),
        ("TOP_2_5", "2–5%"),
        ("TOP_2_5_PERCENT", "2–5%"),
        ("2-5", "2–5%"),
        ("TOP_6_10", "6–10%"),
        ("TOP_6_10_PERCENT", "6–10%"),
        ("OTHER", "Остальные"),
        ("other", "Остальные"),
        ("Остальные", "Остальные"),
        ("нечто", "Не определено"),
        ("", ""),
    ],
)
def test_normalize_income_grade(raw, expected):
    assert normalize_income_grade(raw) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("smartphone", "Смартфоны"),
        ("mobile", "Смартфоны"),
        ("MOBILE", "Смартфоны"),
        ("desktop", "Компьютеры"),
        ("DESKTOP", "Компьютеры"),
        ("tablet", "Планшеты"),
        ("TABLET", "Планшеты"),
        ("tv", "ТВ"),
        ("нечто", "Другое"),
        ("", ""),
    ],
)
def test_normalize_device_type(raw, expected):
    assert normalize_device_type(raw) == expected


def test_normalize_platform_os_browser_geo():
    assert normalize_mobile_platform("android") == "Android"
    assert normalize_mobile_platform("IOS") == "iOS"
    assert normalize_mobile_platform("other") == "Другое"
    assert normalize_mobile_platform("") == ""

    assert normalize_os("android") == "Android"
    assert normalize_os("iOS") == "iOS"
    assert normalize_os("Mac OS") == "macOS"
    assert normalize_os("Windows") == "Windows"
    assert normalize_os("Linux") == "Linux"
    assert normalize_os("Plan 9") == "Plan 9"
    assert normalize_os("") == ""

    assert normalize_browser("Chrome") == "Chrome"
    assert normalize_browser("YaBrowser") == "Яндекс Браузер"
    assert normalize_browser("yandex browser") == "Яндекс Браузер"
    assert normalize_browser("safari") == "Safari"
    assert normalize_browser("firefox") == "Firefox"
    assert normalize_browser("Edge") == "Microsoft Edge"
    assert normalize_browser("") == ""

    assert normalize_geo_country("Russia") == "Россия"
    assert normalize_geo_country("  russia ") == "Россия"
    assert normalize_geo_name("  Москва   и   область ") == "Москва и область"
    assert normalize_geo_name("") == ""
    assert normalize_geo_name(None) == ""


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("123456", "123456"),
        ("123456_весенняя-акция", "123456"),
        ("123456-summer", "123456"),
        ("summer_sale", "summer_sale"),
        ("", ""),
        (None, ""),
        (98765, "98765"),
    ],
)
def test_normalize_campaign_ext(raw, expected):
    assert normalize_campaign_ext(raw) == expected


# ---------------------------------------------------------------------------
# Числа, даты, периоды
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("--", None),
        ("", None),
        (None, None),
        ("NaN", None),
        ("1 234,50", 1234.5),
        ("1,234.56", 1234.56),
        ("12.5%", 12.5),
        ("150 ₽", 150.0),
        ("0.5", 0.5),
        (10, 10.0),
        (3.5, 3.5),
        ("abc", None),
        ("-", None),
    ],
)
def test_parse_number(raw, expected):
    assert parse_number(raw) == expected


def test_parse_int_and_parse_date_value():
    assert parse_int("1 234") == 1234
    assert parse_int("--") == 0
    assert parse_int(None, default=7) == 7
    assert parse_date_value("2026-01-15") == date(2026, 1, 15)
    assert parse_date_value("15.01.2026") == date(2026, 1, 15)
    assert parse_date_value("2026-01-15T10:20:30") == date(2026, 1, 15)
    assert parse_date_value(datetime(2026, 1, 15, 10, 0)) == date(2026, 1, 15)
    assert parse_date_value(datetime(2026, 1, 15, 23, 30, tzinfo=UTC)) == date(2026, 1, 16)
    assert parse_date_value("--") is None
    assert parse_date_value(None) is None


def test_resolve_period_uses_moscow_and_validates_order():
    period = resolve_period("2026-01-10", "2026-01-20")
    assert period.start == date(2026, 1, 10)
    assert period.end == date(2026, 1, 20)
    assert period.days() == 11
    assert period.as_tuple() == (date(2026, 1, 10), date(2026, 1, 20))

    # 23:30 UTC 15 января = 02:30 МСК 16 января.
    aware = datetime(2026, 1, 15, 23, 30, tzinfo=UTC)
    period2 = resolve_period(aware, aware + timedelta(days=1))
    assert period2.start == date(2026, 1, 16)
    assert period2.end == date(2026, 1, 17)

    with pytest.raises(ValueError, match="больше даты окончания"):
        resolve_period(date(2026, 1, 20), date(2026, 1, 10))
    with pytest.raises(ValueError, match="Некорректная дата"):
        resolve_period("не дата", "2026-01-10")


def test_msk_day_bounds():
    begin, finish = msk_day_bounds(date(2026, 1, 10), date(2026, 1, 11))
    assert begin.date() == date(2026, 1, 10)
    assert begin.hour == 0 and begin.minute == 0
    assert finish.date() == date(2026, 1, 11)
    assert finish.hour == 23 and finish.minute == 59
    assert begin.utcoffset() == timedelta(hours=3)
    assert finish.utcoffset() == timedelta(hours=3)
