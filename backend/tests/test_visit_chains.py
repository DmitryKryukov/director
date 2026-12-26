from __future__ import annotations

import gzip
import json
from datetime import date, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from conftest_connectors import (  # noqa: F401
    db_session,
    make_connection,
    make_counter,
)
from sqlalchemy import func, select

from app.models import VisitChain
from app.services.token_crypto import encrypt_token
from app.services.visit_chains import (
    DEFAULT_VISIT_LOG_FIELDS,
    MetricaLogsClient,
    VisitChainRow,
    VisitChainsError,
    collapse_visit_versions,
    detect_direct_visit,
    import_visit_chains,
    load_fixture_chains,
    parse_goals_field,
    parse_visit_chains,
    parse_visit_datetime,
    parse_visits_tsv,
    sync_visit_chains,
)
from app.timeutil import naive_utcnow

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"

TSV_HEADER = (
    "ym:s:dateTime\tym:s:visitID\tym:s:clientID\tym:s:lastTrafficSource\t"
    "ym:s:lastAdvEngine\tym:s:UTMSource\tym:s:UTMCampaign\tym:s:goalsID"
)
TSV_ROWS = (
    "2026-01-10 10:00:00\t1001\tvisitor-1\tad\tYandex Direct\tyandex\t111_весенняя\t111,222\n"
    "2026-01-10 10:05:00\t1002\tvisitor-1\torganic\tGoogle\tgoogle\t\t--\n"
    "2026-01-10T22:30:00Z\t1003\tvisitor-2\tad\tYandex Direct\tyandex\t111_весенняя\t[\"111\"]\n"
)
TSV_TEXT_PART1 = TSV_HEADER + "\n" + TSV_ROWS


# ---------------------------------------------------------------------------
# Разбор значений и TSV
# ---------------------------------------------------------------------------


def test_parse_goals_and_datetime_and_bool():
    assert parse_goals_field("111,222") == ["111", "222"]
    assert parse_goals_field('["111", "222"]') == ["111", "222"]
    assert parse_goals_field("111; 222|333") == ["111", "222", "333"]
    assert parse_goals_field("--") == []
    assert parse_goals_field("") == []
    assert parse_goals_field(None) == []
    assert parse_goals_field(["5", 6]) == ["5", "6"]
    assert parse_goals_field(42) == ["42"]

    assert parse_visit_datetime("2026-01-10 10:00:00") == datetime(2026, 1, 10, 10, 0, 0)
    assert parse_visit_datetime("2026-01-10T10:00:00") == datetime(2026, 1, 10, 10, 0, 0)
    # 22:30 UTC → 01:30 МСК следующего дня, naive.
    assert parse_visit_datetime("2026-01-10T22:30:00Z") == datetime(2026, 1, 11, 1, 30, 0)
    assert parse_visit_datetime("2026-01-10T22:30:00+00:00") == datetime(2026, 1, 11, 1, 30, 0)
    # 09:15+03:00 — уже МСК.
    assert parse_visit_datetime("2026-01-11T09:15:00+03:00") == datetime(2026, 1, 11, 9, 15, 0)
    assert parse_visit_datetime("10.01.2026 10:00:00") == datetime(2026, 1, 10, 10, 0, 0)
    assert parse_visit_datetime("--") is None
    assert parse_visit_datetime(None) is None

    assert detect_direct_visit(source_engine="Yandex Direct") is True
    assert detect_direct_visit(source_engine="Яндекс.Директ") is True
    assert detect_direct_visit(utm_source="yandex", campaign_ext="111") is True
    assert detect_direct_visit(utm_source="google", source_engine="Google", campaign_ext="111") is False
    assert detect_direct_visit() is False


def test_parse_visits_tsv_full_flow():
    rows = parse_visits_tsv(TSV_TEXT_PART1, counter_id=42)
    assert len(rows) == 3
    first, second, third = rows

    assert isinstance(first, VisitChainRow)
    assert first.counter_id == 42
    assert (first.visitor_id, first.visit_id) == ("visitor-1", "1001")
    assert first.visit_time == datetime(2026, 1, 10, 10, 0, 0)
    assert first.visit_time.tzinfo is None
    assert first.source_name == "ad"
    assert first.source_engine == "Yandex Direct"
    assert first.utm_source == "yandex"
    assert first.utm_campaign == "111_весенняя"
    assert first.campaign_ext == "111"
    assert first.goals == ["111", "222"]
    assert first.is_direct_visit is True
    assert (first.version, first.sign) == (1, 1)

    # Органика: кампании нет, визит не директовский.
    assert (second.visitor_id, second.visit_id) == ("visitor-1", "1002")
    assert second.campaign_ext == ""
    assert second.goals == []
    assert second.is_direct_visit is False
    assert second.source_name == "organic"

    # Время с Z переведено в МСК (01:30 следующего дня).
    assert third.visit_time == datetime(2026, 1, 11, 1, 30, 0)
    assert third.goals == ["111"]
    assert third.campaign_ext == "111"
    assert third.is_direct_visit is True


def test_parse_visits_tsv_supports_plain_headers_version_sign_and_crlf():
    text = (
        "dateTime\tvisitID\tclientID\tUTMSource\tUTMCampaign\tgoalsID\tversion\tsign\tisDirectVisit\r\n"
        "2026-01-10 11:00:00\t501\tvisitor-9\tyandex\t777_promo\t5\t2\t-1\ttrue\r\n"
        "2026-01-10 11:05:00\t502\tvisitor-9\tyandex\t777_promo\t\t1\t1\t\r\n"
    )
    rows = parse_visits_tsv(text, counter_id=7)
    assert len(rows) == 2
    assert (rows[0].visit_id, rows[0].version, rows[0].sign) == ("501", 2, -1)
    assert rows[0].is_direct_visit is True
    assert rows[0].goals == ["5"]
    assert rows[0].campaign_ext == "777"
    assert rows[1].is_direct_visit is True  # определено эвристикой: yandex + кампания
    assert (rows[1].version, rows[1].sign) == (1, 1)

    # Явные version/sign применяются, если колонок нет.
    rows2 = parse_visits_tsv(TSV_TEXT_PART1, counter_id=42, version=3, sign=-1)
    assert {(r.version, r.sign) for r in rows2} == {(3, -1)}

    # Пустой текст и отсутствие обязательных колонок.
    assert parse_visits_tsv("", counter_id=1) == []
    with pytest.raises(ValueError, match="visitID и clientID"):
        parse_visits_tsv("date\tvisits\n2026-01-10\t5\n", counter_id=1)


def test_parse_visit_chains_from_mappings_with_aliases():
    raw = [
        {
            "clientID": "visitor-a",
            "visitID": 9001,
            "dateTime": "2026-01-10 12:00:00",
            "UTMSource": "yandex",
            "UTMCampaign": "555_акция",
            "goalsID": "111,222",
        },
        {
            "visitor_id": "visitor-b",
            "visit_id": "9002",
            "visit_time": "2026-01-10T13:00:00+03:00",
            "source_name": "organic",
            "source_engine": "Google",
            "utm_source": "google",
            "goals": [333],
            "is_direct_visit": False,
            "version": 2,
            "sign": 1,
        },
        {"visitor_id": "no-visit", "dateTime": "2026-01-10 12:00:00"},  # пропускается
    ]
    rows = parse_visit_chains(raw, counter_id=42)
    assert len(rows) == 2
    assert (rows[0].visit_id, rows[0].visitor_id) == ("9001", "visitor-a")
    assert rows[0].campaign_ext == "555"
    assert rows[0].goals == ["111", "222"]
    assert rows[0].is_direct_visit is True  # yandex + кампания
    assert (rows[1].visit_id, rows[1].version) == ("9002", 2)
    assert rows[1].is_direct_visit is False
    assert rows[1].goals == ["333"]
    assert rows[1].visit_time == datetime(2026, 1, 10, 13, 0, 0)

    # counter_id берётся из записи, если не передан.
    with_counter = parse_visit_chains([{"counter_id": 77, "clientID": "v", "visitID": "1", "dateTime": "2026-01-10 10:00:00"}])
    assert with_counter[0].counter_id == 77
    with pytest.raises(ValueError, match="Не указан counter_id"):
        parse_visit_chains([{"clientID": "v", "visitID": "1", "dateTime": "2026-01-10 10:00:00"}])


def test_load_fixture_chains_json_tsv_and_jsonl(tmp_path):
    json_rows = load_fixture_chains(FIXTURES_DIR / "visit_chains.json")
    assert len(json_rows) == 4
    assert {r.counter_id for r in json_rows} == {42}
    assert [(r.visit_id, r.version) for r in json_rows] == [("1001", 1), ("1001", 2), ("1002", 1), ("2001", 1)]
    visit_1002 = json_rows[2]
    assert visit_1002.campaign_ext == ""
    assert visit_1002.is_direct_visit is False
    visit_2001 = json_rows[3]
    assert visit_2001.campaign_ext == "222"
    assert visit_2001.is_direct_visit is True

    tsv_rows = load_fixture_chains(FIXTURES_DIR / "visit_chains.tsv", counter_id=42)
    assert len(tsv_rows) == 3
    assert [r.visit_id for r in tsv_rows] == ["1001", "1002", "1003"]

    with pytest.raises(ValueError, match="необходимо указать counter_id"):
        load_fixture_chains(FIXTURES_DIR / "visit_chains.tsv")
    with pytest.raises(FileNotFoundError):
        load_fixture_chains(FIXTURES_DIR / "missing.json")

    jsonl_path = tmp_path / "chains.jsonl"
    lines = [
        {"clientID": "v1", "visitID": "1", "dateTime": "2026-01-10 10:00:00", "UTMCampaign": "111_a", "goalsID": "1"},
        {"clientID": "v1", "visitID": "2", "dateTime": "2026-01-10 11:00:00", "UTMCampaign": "111_a"},
    ]
    jsonl_path.write_text("\n".join(json.dumps(line, ensure_ascii=False) for line in lines), encoding="utf-8")
    jsonl_rows = load_fixture_chains(jsonl_path, counter_id=5)
    assert [(r.counter_id, r.visit_id) for r in jsonl_rows] == [(5, "1"), (5, "2")]
    assert jsonl_rows[0].goals == ["1"]

    wrapped = tmp_path / "wrapped.json"
    wrapped.write_text(
        json.dumps({"chains": [{"clientID": "v", "visitID": "10", "dateTime": "2026-01-10 10:00:00"}]}),
        encoding="utf-8",
    )
    wrapped_rows = load_fixture_chains(wrapped, counter_id=3)
    assert [r.visit_id for r in wrapped_rows] == ["10"]


# ---------------------------------------------------------------------------
# Схлопывание версий и импорт
# ---------------------------------------------------------------------------


def _row(visit_id: str, version: int = 1, sign: int = 1, *, visitor_id: str = "v1", goals=None, source: str = "ad",
         visit_time: str = "2026-01-10 10:00:00") -> VisitChainRow:
    return VisitChainRow(
        counter_id=42,
        visitor_id=visitor_id,
        visit_id=visit_id,
        visit_time=datetime.fromisoformat(visit_time),
        source_name=source,
        goals=list(goals or []),
        version=version,
        sign=sign,
    )


def test_collapse_visit_versions_picks_latest_positive_version():
    rows = [
        _row("1", 1, 1, goals=["111"]),
        _row("1", 2, 1, goals=["111", "222"]),
        _row("1", 3, 1, goals=["111", "222", "333"]),
        _row("2", 1, 1, visitor_id="v2"),
    ]
    collapsed = collapse_visit_versions(rows)
    assert [(r.visit_id, r.version, r.sign, r.goals) for r in collapsed] == [
        ("1", 3, 1, ["111", "222", "333"]),
        ("2", 1, 1, []),
    ]


def test_collapse_visit_versions_sums_sign_and_drops_cancelled():
    rows = [
        # Визит 1: версия 1 отменена (+1 и -1), версия 2 актуальна.
        _row("1", 1, 1),
        _row("1", 1, -1),
        _row("1", 2, 1, goals=["555"]),
        # Визит 2: последняя версия 2 отменена (сумма 0) → визит удалён,
        # более ранняя версия его не воскрешает.
        _row("2", 1, 1, goals=["111"]),
        _row("2", 2, 1),
        _row("2", 2, -1),
        # Визит 3: единственная версия отменена → визита нет.
        _row("3", 1, 1),
        _row("3", 1, -1),
        # Визит 4: две строки одной последней версии +1 → sign суммируется (=2).
        _row("4", 1, 1, goals=["old"]),
        _row("4", 2, 1, goals=["222"]),
        _row("4", 2, 1, goals=["222"]),
    ]
    collapsed = collapse_visit_versions(rows)
    by_id = {r.visit_id: r for r in collapsed}
    assert set(by_id) == {"1", "4"}
    assert (by_id["1"].version, by_id["1"].sign, by_id["1"].goals) == (2, 1, ["555"])
    assert (by_id["4"].version, by_id["4"].sign, by_id["4"].goals) == (2, 2, ["222"])

    # Пустой ввод и ввод-словари.
    assert collapse_visit_versions([]) == []
    from_dicts = collapse_visit_versions(
        [
            {"counter_id": 42, "visitor_id": "v", "visit_id": "9", "visit_time": "2026-01-10 10:00:00", "version": 1},
            {"counter_id": 42, "visitor_id": "v", "visit_id": "9", "visit_time": "2026-01-10 10:00:00", "version": 2, "goals": ["7"]},
        ]
    )
    assert [(r.visit_id, r.version, r.goals) for r in from_dicts] == [("9", 2, ["7"])]


def test_import_visit_chains_idempotent_update_and_versions(db_session):
    connection = make_connection(db_session, provider="metrica", yandex_login="m")
    counter = make_counter(db_session, connection, external_id="42")

    rows = load_fixture_chains(FIXTURES_DIR / "visit_chains.json")
    imported = import_visit_chains(db_session, counter.id, rows)
    assert imported == 4
    stored = db_session.execute(select(VisitChain).order_by(VisitChain.id)).scalars().all()
    assert len(stored) == 4
    assert all(row.counter_id == counter.id for row in stored)
    assert stored[1].goals == ["111", "222"] and stored[1].version == 2
    assert stored[0].visit_time == datetime(2026, 1, 10, 10, 0, 0)

    # Повторный импорт не создаёт дублей.
    assert import_visit_chains(db_session, counter.id, rows) == 4
    assert db_session.execute(select(func.count(VisitChain.id))).scalar_one() == 4

    # Обновление той же версии (ретроспективное изменение) перезаписывает строку.
    updated_rows = []
    for row in rows:
        if row.visit_id == "1001" and row.version == 2:
            row.goals = ["111", "222", "333"]
            row.source_name = "ad_updated"
        updated_rows.append(row)
    import_visit_chains(db_session, counter.id, updated_rows)
    db_session.expire_all()
    assert db_session.execute(select(func.count(VisitChain.id))).scalar_one() == 4
    v2 = db_session.execute(
        select(VisitChain).where(VisitChain.visit_id == "1001", VisitChain.version == 2)
    ).scalar_one()
    assert v2.goals == ["111", "222", "333"]
    assert v2.source_name == "ad_updated"

    # Новая версия визита добавляется отдельной строкой.
    new_version = _row("1001", 3, 1, visitor_id="visitor-1", goals=["111", "222", "333", "444"])
    import_visit_chains(db_session, counter.id, [new_version])
    assert db_session.execute(select(func.count(VisitChain.id))).scalar_one() == 5

    # Схлопывание строк из БД: по одному актуальному визиту на visit_id.
    db_rows = db_session.execute(select(VisitChain)).scalars().all()
    as_dicts = [
        {col.name: getattr(row, col.name) for col in VisitChain.__table__.columns}
        for row in db_rows
    ]
    collapsed = collapse_visit_versions(as_dicts)
    effective = {r.visit_id: r for r in collapsed}
    assert set(effective) == {"1001", "1002", "2001"}
    assert effective["1001"].version == 3
    assert effective["1001"].goals == ["111", "222", "333", "444"]
    assert effective["1002"].is_direct_visit is False
    assert effective["2001"].campaign_ext == "222"

    # Пустой импорт — no-op.
    assert import_visit_chains(db_session, counter.id, []) == 0


# ---------------------------------------------------------------------------
# MetricaLogsClient (MockTransport)
# ---------------------------------------------------------------------------


def _logs_tsv_for_test() -> tuple[str, str]:
    part0 = TSV_TEXT_PART1
    part1 = TSV_HEADER + "\n" + '2026-01-11 09:00:00\t1004\tvisitor-3\tad\tYandex Direct\tyandex\t222_летняя\t222\n'
    return part0, part1


def make_logs_client(handler, **kwargs) -> tuple[MetricaLogsClient, list[float]]:
    sleeps: list[float] = []
    params = dict(
        access_token="logs-token",
        transport=httpx.MockTransport(handler),
        sleep=sleeps.append,
        poll_interval=0.05,
        max_wait_seconds=5.0,
    )
    params.update(kwargs)
    return MetricaLogsClient(**params), sleeps


def test_logs_client_request_poll_download_gzip_and_parse():
    part0, part1 = _logs_tsv_for_test()
    state = {"status_calls": 0, "requests": [], "status_requests": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == "OAuth logs-token"
        path = request.url.path
        if request.method == "POST" and path == "/management/v1/counter/42/logs/request":
            body = json.loads(request.content.decode())
            state["requests"].append(body)
            assert body["log_request"]["date1"] == "2026-01-10"
            assert body["log_request"]["date2"] == "2026-01-11"
            assert body["log_request"]["source"] == "visits"
            assert body["log_request"]["fields"] == list(DEFAULT_VISIT_LOG_FIELDS)
            return httpx.Response(200, json={"log_request": {"request_id": "req-1", "status": "pending"}})
        if path == "/management/v1/counter/42/logs/request/req-1":
            state["status_requests"] += 1
            state["status_calls"] += 1
            if state["status_calls"] == 1:
                return httpx.Response(200, json={"log_request": {"request_id": "req-1", "status": "processing"}})
            return httpx.Response(
                200,
                json={
                    "log_request": {
                        "request_id": "req-1",
                        "status": "processed",
                        "parts": [
                            {"part_number": 0, "uri": "/download/part-0.tsv"},
                            {"part_number": 1, "url": "https://files.example/part-1.tsv"},
                        ],
                    }
                },
            )
        if path == "/download/part-0.tsv":
            # Часть отдаётся gzip-ом без заголовка Content-Encoding.
            return httpx.Response(200, content=gzip.compress(part0.encode("utf-8")))
        if request.url.host == "files.example" and path == "/part-1.tsv":
            return httpx.Response(200, text=part1)
        return httpx.Response(404, json={"message": "not found"})

    client, sleeps = make_logs_client(handler)
    try:
        rows = client.fetch_visits(42, "2026-01-10", "2026-01-11")
        assert [r.visit_id for r in rows] == ["1001", "1002", "1003", "1004"]
        assert all(r.counter_id == 42 for r in rows)
        assert rows[3].campaign_ext == "222" and rows[3].goals == ["222"] and rows[3].is_direct_visit is True
        assert rows[2].visit_time == datetime(2026, 1, 11, 1, 30, 0)
        # Один цикл ожидания (processing → processed).
        assert sleeps == [0.05]
        assert state["status_requests"] == 2
        assert len(state["requests"]) == 1

        # fetch_tsv склеивает части.
        state["status_calls"] = 0
        sleeps.clear()
        text = client.fetch_tsv(42, "2026-01-10", "2026-01-11")
        assert "1001" in text and "1004" in text
    finally:
        client.close()


def test_logs_client_failed_status_timeout_and_flat_request():
    def failed_handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            return httpx.Response(200, json={"log_request": {"request_id": "req-f", "status": "pending"}})
        if "/logs/request/req-f" in request.url.path and request.method == "GET":
            return httpx.Response(
                200,
                json={"log_request": {"request_id": "req-f", "status": "failed", "error_message": "Нет доступа к логам счётчика"}},
            )
        return httpx.Response(404)

    client, _ = make_logs_client(failed_handler)
    try:
        with pytest.raises(VisitChainsError, match="Нет доступа к логам счётчика"):
            client.fetch_parts(42, "2026-01-10", "2026-01-11")
    finally:
        client.close()

    def pending_handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            return httpx.Response(200, json={"log_request": {"request_id": "req-p", "status": "pending"}})
        return httpx.Response(200, json={"log_request": {"request_id": "req-p", "status": "processing"}})

    client2, sleeps = make_logs_client(pending_handler, poll_interval=0.05, max_wait_seconds=0.1)
    try:
        with pytest.raises(VisitChainsError, match="Не дождались готовности выгрузки"):
            client2.fetch_parts(42, "2026-01-10", "2026-01-11")
        # 3 попытки опроса, 2 паузы.
        assert sleeps == [0.05, 0.05]
    finally:
        client2.close()

    # Без обёртки log_request и с готовым ответом сразу.
    seen_bodies: list[dict] = []

    def flat_handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            body = json.loads(request.content.decode())
            seen_bodies.append(body)
            return httpx.Response(
                200,
                json={
                    "request_id": 777,
                    "status": "done",
                    "parts": [{"uri": "https://files.example/ready.tsv"}],
                },
            )
        if request.url.host == "files.example":
            return httpx.Response(200, text=TSV_TEXT_PART1)
        return httpx.Response(404)

    client3, sleeps3 = make_logs_client(flat_handler, wrap_request=False)
    try:
        rows = client3.fetch_visits(42, "2026-01-10", "2026-01-11", fields=["ym:s:visitID", "ym:s:clientID", "ym:s:dateTime"])
        assert "log_request" not in seen_bodies[0]
        assert seen_bodies[0]["fields"] == ["ym:s:visitID", "ym:s:clientID", "ym:s:dateTime"]
        assert len(rows) == 3
        assert sleeps3 == []
    finally:
        client3.close()


def test_logs_client_retries_transient_errors_and_missing_parts():
    state = {"post_calls": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            state["post_calls"] += 1
            if state["post_calls"] == 1:
                return httpx.Response(503, json={"message": "unavailable"})
            return httpx.Response(200, json={"log_request": {"request_id": "req-r", "status": "processed", "parts": []}})
        return httpx.Response(404)

    client, sleeps = make_logs_client(handler)
    try:
        with pytest.raises(VisitChainsError, match="не вернул ссылок на части выгрузки"):
            client.fetch_parts(42, "2026-01-10", "2026-01-11")
        assert state["post_calls"] == 2
        assert len(sleeps) == 1  # пауза ретрая MetricaApiClient (backoff из настроек)
    finally:
        client.close()

    # Клиент без токена создаётся лениво (для load_period), но без инициализации
    # обращаться к API нельзя.
    lazy = MetricaLogsClient()
    assert lazy.client is None
    with pytest.raises(VisitChainsError, match="не инициализирован"):
        lazy.fetch_parts(42, "2026-01-10", "2026-01-11")


def test_logs_client_lazy_load_period_uses_counter_connection_token(db_session):
    connection = make_connection(db_session, provider="metrica", yandex_login="m-lazy")
    connection.access_token_enc = encrypt_token("metrica-logs-token")
    connection.expires_at = naive_utcnow() + timedelta(hours=1)
    db_session.commit()
    counter = make_counter(db_session, connection, external_id="42")
    part0, _ = _logs_tsv_for_test()
    seen_auth: list[str | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_auth.append(request.headers.get("Authorization"))
        if request.method == "POST" and request.url.path == "/management/v1/counter/42/logs/request":
            return httpx.Response(
                200,
                json={
                    "log_request": {
                        "request_id": "req-lazy",
                        "status": "processed",
                        "parts": [{"uri": "/download/lazy.tsv"}],
                    }
                },
            )
        if request.url.path == "/download/lazy.tsv":
            return httpx.Response(200, text=part0)
        return httpx.Response(404, json={"message": "not found"})

    client = MetricaLogsClient(transport=httpx.MockTransport(handler), sleep=lambda _: None)
    try:
        imported = client.load_period(db_session, counter, date(2026, 1, 10), date(2026, 1, 11))
        assert imported == 3
        assert db_session.execute(select(func.count(VisitChain.id))).scalar_one() == 3
        assert seen_auth and all(value == "OAuth metrica-logs-token" for value in seen_auth)
        # Повторная загрузка идемпотентна и переиспользует созданный клиент.
        calls_before = len(seen_auth)
        assert client.load_period(db_session, counter, date(2026, 1, 10), date(2026, 1, 11)) == 3
        assert len(seen_auth) == calls_before + 2
        assert db_session.execute(select(func.count(VisitChain.id))).scalar_one() == 3
    finally:
        client.close()


def test_sync_visit_chains_end_to_end_idempotent(db_session):
    connection = make_connection(db_session, provider="metrica", yandex_login="m-sync")
    counter = make_counter(db_session, connection, external_id="42")
    part0, _ = _logs_tsv_for_test()

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            return httpx.Response(
                200,
                json={
                    "log_request": {
                        "request_id": "req-sync",
                        "status": "processed",
                        "parts": [{"uri": "/download/sync.tsv"}],
                    }
                },
            )
        if request.url.path == "/download/sync.tsv":
            return httpx.Response(200, text=part0)
        return httpx.Response(404)

    client, _ = make_logs_client(handler)
    try:
        imported = sync_visit_chains(db_session, counter.id, "2026-01-10", "2026-01-11", logs_client=client)
        assert imported == 3
        assert db_session.execute(select(func.count(VisitChain.id))).scalar_one() == 3
        # Повторная загрузка не создаёт дублей.
        imported_again = sync_visit_chains(db_session, counter.id, "2026-01-10", "2026-01-11", logs_client=client)
        assert imported_again == 3
        assert db_session.execute(select(func.count(VisitChain.id))).scalar_one() == 3
        stored = db_session.execute(
            select(VisitChain).where(VisitChain.visit_id == "1001")
        ).scalar_one()
        assert stored.visitor_id == "visitor-1"
        assert stored.goals == ["111", "222"]
        assert stored.is_direct_visit is True
        assert stored.campaign_ext == "111"
    finally:
        client.close()
