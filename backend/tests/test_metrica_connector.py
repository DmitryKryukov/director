from __future__ import annotations

from datetime import date

import httpx
import pytest
from conftest_connectors import (  # noqa: F401
    db_session,
    make_ad_account,
    make_connection,
    make_counter,
)
from sqlalchemy import func, select

from app.models import (
    ATTRIBUTION_MODELS,
    Campaign,
    MetricaCounter,
    MetricaGoal,
    MetricaGoalStat,
    MetricaStatDaily,
)
from app.services.metrica_client import (
    MetricaApiClient,
    MetricaApiError,
    StatDataResult,
    parse_stat_response,
)
from app.services.metrica_connector import (
    ALL_GOALS_KEY,
    ALL_GOALS_NAME,
    BASE_METRICS,
    METRICA_ANY_GOAL_REACHES,
    METRICA_ANY_GOAL_USERS,
    MetricaConnector,
    goal_is_revenue,
    goal_metric_name,
)

BASE_URL = "https://api-metrika.yandex.net"


# ===========================================================================
# MetricaApiClient
# ===========================================================================


def make_client(handler, **kwargs) -> tuple[MetricaApiClient, list[float]]:
    sleeps: list[float] = []
    params = dict(
        access_token="secret-token",
        transport=httpx.MockTransport(handler),
        sleep=sleeps.append,
        backoff_seconds=0.5,
        max_retries=3,
    )
    params.update(kwargs)
    return MetricaApiClient(**params), sleeps


def test_metrica_client_counters_goals_and_oauth_header():
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        assert request.headers["Authorization"] == "OAuth secret-token"
        if request.url.path == "/management/v1/counters":
            assert request.url.params["page"] == "1"
            return httpx.Response(
                200,
                json={
                    "counters": [
                        {"id": 42, "name": "Основной сайт", "site": "example.ru", "status": "Active"},
                        {"id": 43, "name": "Лендинг", "site2": {"site": "land.example.ru"}, "status": "Active"},
                    ],
                    "rows": 2,
                },
            )
        if request.url.path == "/management/v1/counter/42/goals":
            return httpx.Response(
                200,
                json={
                    "goals": [
                        {"id": 111, "name": "Покупка", "default_price": 5000},
                        {"id": 222, "name": "Заявка", "is_retargeting": False},
                    ]
                },
            )
        if request.url.path == "/management/v1/counter/42":
            return httpx.Response(200, json={"counter": {"id": 42, "name": "Основной сайт"}})
        return httpx.Response(404, json={"message": "not found"})

    client, sleeps = make_client(handler)
    try:
        counters = client.get_counters()
        assert [c["id"] for c in counters] == [42, 43]
        assert counters[1]["site2"]["site"] == "land.example.ru"

        goals = client.get_goals(42)
        assert [g["id"] for g in goals] == [111, 222]

        counter = client.get_counter(42)
        assert counter == {"id": 42, "name": "Основной сайт"}
        assert seen == ["/management/v1/counters", "/management/v1/counter/42/goals", "/management/v1/counter/42"]
        assert sleeps == []
    finally:
        client.close()


def test_metrica_client_get_stat_pagination_and_parsing():
    calls: list[dict[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/stat/v1/data"
        assert request.headers["Authorization"] == "OAuth secret-token"
        q = {key: request.url.params[key] for key in request.url.params.keys()}
        calls.append(q)
        assert q["ids"] == "42"
        assert q["metrics"] == "ym:s:visits,ym:s:goal111reaches"
        assert q["dimensions"] == "ym:s:date,ym:s:gender"
        assert q["attribution"] == "automatic"
        assert q["date1"] == "2026-01-10" and q["date2"] == "2026-01-11"
        assert q["lang"] == "ru" and q["accuracy"] == "full"
        assert q["limit"] == "2"
        offset = int(q["offset"])
        if offset == 0:
            payload = {
                "query": {"metrics": ["ym:s:visits", "ym:s:goal111reaches"]},
                "data": {
                    "dimensions": [{"name": "ym:s:date"}, {"name": "ym:s:gender"}],
                    "metrics": [
                        ["2026-01-10", "male", 10, 2],
                        ["2026-01-10", "female", "5.5", "--"],
                    ],
                    "total_rows": 3,
                    "sampled": False,
                    "sample_share": 1.0,
                },
            }
        else:
            payload = {
                "query": {"metrics": ["ym:s:visits", "ym:s:goal111reaches"]},
                "data": {
                    "dimensions": [{"name": "ym:s:date"}, {"name": "ym:s:gender"}],
                    "metrics": [["2026-01-11", "male", "NaN", 1]],
                    "total_rows": 3,
                    "sampled": True,
                    "sample_share": 0.5,
                },
            }
        return httpx.Response(200, json=payload)

    client, sleeps = make_client(handler)
    try:
        result = client.get_stat(
            counter_id=42,
            metrics=["ym:s:visits", "ym:s:goal111reaches"],
            dimensions=["ym:s:date", "ym:s:gender"],
            attribution="automatic",
            date1="2026-01-10",
            date2="2026-01-11",
            limit=2,
        )
        assert [call["offset"] for call in calls] == ["0", "2"]
        assert isinstance(result, StatDataResult)
        assert result.total_rows == 3
        assert result.sampled is True
        assert result.sample_share == 0.5
        assert result.rows == [
            {"date": "2026-01-10", "gender": "male", "visits": 10, "goal111reaches": 2},
            {"date": "2026-01-10", "gender": "female", "visits": 5.5, "goal111reaches": None},
            {"date": "2026-01-11", "gender": "male", "visits": None, "goal111reaches": 1},
        ]
        assert sleeps == []
    finally:
        client.close()


def test_parse_stat_response_without_query_and_with_filters():
    payload = {
        "query": {"metrics": ["ym:s:visits", "ym:s:bounceRate", "ym:s:goal5users"]},
        "data": {
            "dimensions": [{"name": "ym:s:date"}],
            "metrics": [["2026-01-10", 100, 25.5, 3]],
            "total_rows": 1,
            "sampled": False,
            "sample_share": 1.0,
        },
    }
    parsed = parse_stat_response(payload)
    assert parsed.rows == [{"date": "2026-01-10", "visits": 100, "bounceRate": 25.5, "goal5users": 3}]
    assert parsed.total_rows == 1

    empty = parse_stat_response({})
    assert empty.rows == [] and empty.total_rows == 0

    # Метрики без query: имена берутся по индексам.
    anon = parse_stat_response({"data": {"dimensions": [{"name": "ym:s:date"}], "metrics": [["2026-01-10", 7]]}})
    assert anon.rows == [{"date": "2026-01-10", "metric0": 7}]


def test_metrica_client_retries_429_5xx_and_network():
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        if len(calls) == 1:
            return httpx.Response(429, headers={"Retry-After": "0.1"}, json={"message": "quota"})
        if len(calls) == 2:
            return httpx.Response(503, json={"message": "unavailable"})
        if len(calls) == 3:
            raise httpx.ConnectError("reset", request=request)
        return httpx.Response(200, json={"goals": [{"id": 1}]})

    client, sleeps = make_client(handler, max_retries=4)
    try:
        goals = client.get_goals(42)
        assert goals == [{"id": 1}]
        # 429 c Retry-After 0.1 -> 0.1; 503 -> 1.0 (0.5*2); network -> 2.0 (0.5*4)
        assert sleeps == [0.1, 1.0, 2.0]
        assert len(calls) == 4
    finally:
        client.close()


def test_metrica_client_error_statuses_are_user_friendly():
    calls: list[int] = []
    responses = [
        httpx.Response(403, json={"message": "Access denied"}),
        httpx.Response(401, json={"message": "Invalid token"}),
        httpx.Response(400, json={"message": "Неправильный параметр metrics", "code": 400}),
        httpx.Response(404, json={"message": "Counter not found"}),
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return responses[len(calls) - 1]

    client, sleeps = make_client(handler)
    try:
        with pytest.raises(MetricaApiError, match="Недостаточно прав доступа к Яндекс Метрике"):
            client.get_counters()
        with pytest.raises(MetricaApiError, match="Токен доступа Яндекса недействителен"):
            client.get_counters()
        with pytest.raises(MetricaApiError, match="Неправильный параметр metrics"):
            client.get_goals(42)
        with pytest.raises(MetricaApiError, match="Ресурс Яндекс Метрики не найден"):
            client.get_goals(42)
        assert len(calls) == 4
        assert sleeps == []  # 4xx (кроме 429/420) не ретраятся
    finally:
        client.close()


def test_metrica_client_network_error_exhausts_retries():
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        raise httpx.ConnectTimeout("timeout", request=request)

    client, sleeps = make_client(handler, max_retries=1, backoff_seconds=0.3)
    try:
        with pytest.raises(MetricaApiError, match="Не удалось соединиться с API Яндекс Метрики"):
            client.get_counters()
        assert len(calls) == 2
        assert sleeps == [0.3]
    finally:
        client.close()


# ===========================================================================
# MetricaConnector (на фикстурах)
# ===========================================================================


class FakeMetricaClient:
    """Фейковый клиент Метрики: отдаёт строки-фикстуры по виду запроса."""

    def __init__(self) -> None:
        self.counters: list[dict] = []
        self.goals: list[dict] = []
        self.base_rows: dict[str, list[dict]] = {}
        self.goal_rows: dict[str, list[dict]] = {}
        self.calls: list[dict] = []
        self.reject_metrics: set[str] = set()

    def get_counters(self):
        return [dict(item) for item in self.counters]

    def get_goals(self, counter_id):
        return [dict(item) for item in self.goals]

    def get_stat(self, counter_id, *, metrics, dimensions, attribution="last", date1, date2, **kwargs):
        self.calls.append(
            {
                "counter_id": counter_id,
                "metrics": list(metrics),
                "dimensions": list(dimensions),
                "attribution": attribution,
                "date1": date1,
                "date2": date2,
            }
        )
        for metric in metrics:
            if metric in self.reject_metrics:
                raise MetricaApiError(f"Неизвестная метрика {metric}", status_code=400, code=400)
        short_metrics = [metric.split(":")[-1] for metric in metrics]
        is_goal = any("goal" in name.lower() for name in short_metrics)
        dim_keys = [dim.split(":")[-1] for dim in dimensions if dim != "ym:s:date"]
        if "gender" in dim_keys:
            scope = "demographics"
        elif "deviceCategory" in dim_keys:
            scope = "device"
        elif "country" in dim_keys:
            scope = "geo"
        elif "UTMCampaign" in dim_keys:
            scope = "campaign"
        else:
            scope = "base"
        source = (self.goal_rows if is_goal else self.base_rows).get(scope, [])
        rows: list[dict] = []
        for raw in source:
            row: dict = {}
            for key, value in raw.items():
                if key == "date" or key in dim_keys:
                    row[key] = value
            for metric in short_metrics:
                if metric in raw:
                    row[metric] = raw[metric]
            rows.append(row)
        return StatDataResult(rows=rows, total_rows=len(rows), sampled=False, sample_share=1.0)


def build_fake_metrica() -> FakeMetricaClient:
    fake = FakeMetricaClient()
    fake.counters = [
        {"id": 42, "name": "Основной сайт", "site": "example.ru", "status": "Active"},
        {"id": 43, "name": "Лендинг", "site2": {"site": "land.example.ru"}, "status": "Active"},
    ]
    fake.goals = [
        {
            "id": 111,
            "name": "Покупка",
            "default_price": 5000,
            "conditions": [{"type": "contain", "url": "/thanks"}],
            "is_retargeting": False,
        },
        {"id": 222, "name": "Заявка"},
        {"id": 333, "name": "Ретаргетинг", "is_retargeting": True},
    ]
    fake.base_rows = {
        "base": [
            {"date": "2026-01-10", "visits": 100, "users": 80, "pageviews": 250, "bounceRate": 20.0, "avgVisitDurationSeconds": 60.5},
            {"date": "2026-01-11", "visits": 50, "users": 40, "pageviews": 100, "bounceRate": "--", "avgVisitDurationSeconds": "30"},
            {"date": "2026-01-12", "visits": 0, "users": 0, "pageviews": 0, "bounceRate": 0, "avgVisitDurationSeconds": 0},
        ],
        "campaign": [
            {"date": "2026-01-10", "UTMCampaign": "111_весенняя", "visits": 40, "users": 30, "pageviews": 120, "bounceRate": 25.0, "avgVisitDurationSeconds": 70},
            {"date": "2026-01-10", "UTMCampaign": "222", "visits": 10, "users": 8, "pageviews": 20, "bounceRate": 10.0, "avgVisitDurationSeconds": 40},
            {"date": "2026-01-11", "UTMCampaign": "111_весенняя", "visits": 20, "users": 15, "pageviews": 50, "bounceRate": 15.0, "avgVisitDurationSeconds": 55},
            {"date": "2026-01-10", "UTMCampaign": "", "visits": 50, "users": 40, "pageviews": 100, "bounceRate": 30, "avgVisitDurationSeconds": 50},
            {"date": "2026-01-10", "UTMCampaign": "summer_sale", "visits": 5, "users": 5, "pageviews": 10, "bounceRate": 50, "avgVisitDurationSeconds": 10},
        ],
        "demographics": [
            {"date": "2026-01-10", "gender": "male", "ageInterval": "25-34", "visits": 30, "users": 25, "pageviews": 90, "bounceRate": 20.0, "avgVisitDurationSeconds": 60},
            {"date": "2026-01-10", "gender": "female", "ageInterval": "35-44", "visits": 20, "users": 15, "pageviews": 50, "bounceRate": 10.0, "avgVisitDurationSeconds": 45},
            {"date": "2026-01-10", "gender": "male", "ageInterval": "25-34", "visits": 5, "users": 5, "pageviews": 10, "bounceRate": 40.0, "avgVisitDurationSeconds": 100},
        ],
        "device": [
            {"date": "2026-01-10", "deviceCategory": "mobile", "operatingSystem": "Android", "browser": "Chrome", "visits": 60, "users": 50, "pageviews": 180, "bounceRate": 22.0, "avgVisitDurationSeconds": 65},
            {"date": "2026-01-10", "deviceCategory": "desktop", "operatingSystem": "Windows", "browser": "YaBrowser", "visits": 30, "users": 25, "pageviews": 90, "bounceRate": 15.0, "avgVisitDurationSeconds": 50},
            {"date": "2026-01-10", "deviceCategory": "tablet", "operatingSystem": "iOS", "browser": "Safari", "visits": 10, "users": 8, "pageviews": 20, "bounceRate": 30.0, "avgVisitDurationSeconds": 40},
        ],
        "geo": [
            {"date": "2026-01-10", "country": "Russia", "region": "Москва и Московская область", "city": "Москва", "visits": 70, "users": 60, "pageviews": 200, "bounceRate": 18.0, "avgVisitDurationSeconds": 62},
            {"date": "2026-01-10", "country": "Russia", "region": "Ленинградская область", "city": "Санкт-Петербург", "visits": 30, "users": 25, "pageviews": 50, "bounceRate": 25.0, "avgVisitDurationSeconds": 55},
        ],
    }
    fake.goal_rows = {
        "base": [
            {
                "date": "2026-01-10",
                "goal111reaches": 5, "goal111users": 4, "goal111revenue": 25000,
                "goal222reaches": 3, "goal222users": 2,
                "anyGoalReaches": 7, "anyGoalUsers": 5,
            },
            {
                "date": "2026-01-11",
                "goal111reaches": 0, "goal111users": 0, "goal111revenue": 0,
                "goal222reaches": 2, "goal222users": 2,
                "anyGoalReaches": 2, "anyGoalUsers": 2,
            },
        ],
        "campaign": [
            {
                "date": "2026-01-10", "UTMCampaign": "111_весенняя",
                "goal111reaches": 4, "goal111users": 3, "goal111revenue": 20000,
                "goal222reaches": 1, "goal222users": 1,
                "anyGoalReaches": 5, "anyGoalUsers": 3,
            },
            {
                "date": "2026-01-10", "UTMCampaign": "",
                "goal111reaches": 1, "goal111users": 1, "goal111revenue": 5000,
                "anyGoalReaches": 1, "anyGoalUsers": 1,
            },
        ],
        "demographics": [
            {
                "date": "2026-01-10", "gender": "male", "ageInterval": "25-34",
                "goal111reaches": 2, "goal111users": 2, "goal111revenue": 10000,
                "goal222reaches": 1, "goal222users": 1,
                "anyGoalReaches": 3, "anyGoalUsers": 2,
            },
            {
                "date": "2026-01-10", "gender": "female", "ageInterval": "35-44",
                "goal222reaches": 1, "goal222users": 1,
                "anyGoalReaches": 1, "anyGoalUsers": 1,
            },
        ],
        "device": [
            {
                "date": "2026-01-10", "deviceCategory": "mobile", "operatingSystem": "Android", "browser": "Chrome",
                "goal111reaches": 3, "goal111users": 2, "goal111revenue": 15000,
                "anyGoalReaches": 3, "anyGoalUsers": 2,
            },
            {
                "date": "2026-01-10", "deviceCategory": "desktop", "operatingSystem": "Windows", "browser": "Yandex Browser",
                "goal222reaches": 1, "goal222users": 1,
                "anyGoalReaches": 1, "anyGoalUsers": 1,
            },
        ],
        "geo": [
            {
                "date": "2026-01-10", "country": "Russia", "region": "Москва и Московская область", "city": "Москва",
                "goal111reaches": 4, "goal111users": 3, "goal111revenue": 20000,
                "anyGoalReaches": 4, "anyGoalUsers": 3,
            },
        ],
    }
    return fake


def make_linked_counter(db_session, linked_account_id=None):
    connection = make_connection(db_session, provider="metrica", yandex_login="metrica-login")
    counter = make_counter(db_session, connection, external_id="42", linked_ad_account_id=linked_account_id)
    return connection, counter


@pytest.fixture()
def metrica_setup(db_session):
    connection = make_connection(db_session, provider="direct", yandex_login="direct-login")
    account = make_ad_account(db_session, connection)
    db_session.add(
        Campaign(
            account_id=account.id,
            external_id="111",
            name="Весенняя кампания",
            campaign_type="TEXT_CAMPAIGN",
            state="ON",
            status="ACCEPTED",
        )
    )
    db_session.commit()
    metrica_connection, counter = make_linked_counter(db_session, linked_account_id=account.id)
    return {
        "account": account,
        "counter": counter,
        "metrica_connection": metrica_connection,
    }


# --- справочники -----------------------------------------------------------


def test_goal_is_revenue_variants():
    assert goal_is_revenue({"is_revenue": True}) is True
    assert goal_is_revenue({"is_valuable": True}) is True
    assert goal_is_revenue({"default_price": 5000}) is True
    assert goal_is_revenue({"conditions": [{"type": "contain", "price": "100.5"}]}) is True
    assert goal_is_revenue({"price": "0"}) is False
    assert goal_is_revenue({"name": "Заявка", "is_retargeting": False}) is False
    assert goal_is_revenue({}) is False
    assert goal_metric_name("111", "reaches") == "ym:s:goal111reaches"
    assert goal_metric_name(111, "users") == "ym:s:goal111users"


def test_sync_counters_and_goals(db_session, metrica_setup):
    fake = build_fake_metrica()
    connector = MetricaConnector(fake)
    counter = metrica_setup["counter"]
    connection = metrica_setup["metrica_connection"]
    account = metrica_setup["account"]

    counters = connector.sync_counters(db_session, connection)
    assert {(c.external_id, c.name, c.site) for c in counters} == {
        ("42", "Основной сайт", "example.ru"),
        ("43", "Лендинг", "land.example.ru"),
    }
    # Связь с аккаунтом Директа не затирается обновлением справочника.
    db_session.expire_all()
    counter42 = db_session.execute(
        select(MetricaCounter).where(MetricaCounter.external_id == "42", MetricaCounter.connection_id == connection.id)
    ).scalar_one()
    assert counter42.linked_ad_account_id == account.id

    goals = connector.sync_goals(db_session, counter)
    assert [(g.external_id, g.name, g.is_target, g.is_revenue, g.status) for g in goals] == [
        ("111", "Покупка", True, True, "active"),
        ("222", "Заявка", True, False, "active"),
        ("333", "Ретаргетинг", False, False, "active"),
    ]
    assert all(g.account_id == account.id for g in goals)
    assert db_session.execute(select(func.count(MetricaGoal.id))).scalar_one() == 3

    # Повторная синхронизация идемпотентна; исчезнувшая цель помечается deleted.
    fake.goals = [
        {"id": 111, "name": "Покупка", "default_price": 5000},
        {"id": 222, "name": "Заявка (обновлено)", "is_revenue": True},
    ]
    goals2 = connector.sync_goals(db_session, counter)
    assert [(g.external_id, g.name, g.is_revenue) for g in goals2] == [
        ("111", "Покупка", True),
        ("222", "Заявка (обновлено)", True),
    ]
    all_goals = db_session.execute(select(MetricaGoal).order_by(MetricaGoal.external_id)).scalars().all()
    assert len(all_goals) == 3
    assert next(g for g in all_goals if g.external_id == "333").status == "deleted"
    assert next(g for g in all_goals if g.external_id == "222").name == "Заявка (обновлено)"


# --- базовая статистика ----------------------------------------------------


def test_sync_base_stats_all_scopes_and_idempotency(db_session, metrica_setup):
    fake = build_fake_metrica()
    connector = MetricaConnector(fake)
    counter = metrica_setup["counter"]

    written = connector.sync_base_stats(db_session, counter, "2026-01-10", "2026-01-11")
    rows = db_session.execute(select(MetricaStatDaily)).scalars().all()
    assert written == len(rows) == 13

    # Запросы: база, кампании, соцдем, устройства, гео; attribution=last, даты периода.
    assert len(fake.calls) == 5
    for call in fake.calls:
        assert call["counter_id"] == "42"
        assert call["attribution"] == "last"
        assert call["date1"] == "2026-01-10" and call["date2"] == "2026-01-11"
        assert call["metrics"] == list(BASE_METRICS)
    assert any(call["dimensions"] == ["ym:s:date"] for call in fake.calls)
    assert any("ym:s:UTMCampaign" in call["dimensions"] for call in fake.calls)
    assert any("ym:s:gender" in call["dimensions"] and "ym:s:ageInterval" in call["dimensions"] for call in fake.calls)
    assert any(
        "ym:s:deviceCategory" in call["dimensions"] and "ym:s:operatingSystem" in call["dimensions"]
        and "ym:s:browser" in call["dimensions"]
        for call in fake.calls
    )
    assert any(
        "ym:s:country" in call["dimensions"] and "ym:s:region" in call["dimensions"] and "ym:s:city" in call["dimensions"]
        for call in fake.calls
    )

    def find(**criteria):
        matches = [r for r in rows if all(getattr(r, key) == value for key, value in criteria.items())]
        assert len(matches) == 1, f"ожидалась одна строка по {criteria}, найдено {len(matches)}"
        return matches[0]

    empty_dims = dict(gender="", age="", income_grade="", device_type="", mobile_platform="", os="", browser="", geo_country="", geo_region="", geo_city="")

    base_day1 = find(counter_id=counter.id, campaign_ext="", stat_date=date(2026, 1, 10), **empty_dims)
    assert (base_day1.visits, base_day1.visitors, base_day1.pageviews) == (100, 80, 250)
    assert (base_day1.bounce_rate, base_day1.avg_visit_duration) == (20.0, 60.5)
    assert base_day1.account_id == metrica_setup["account"].id
    base_day2 = find(counter_id=counter.id, campaign_ext="", stat_date=date(2026, 1, 11), **empty_dims)
    assert base_day2.visits == 50
    assert base_day2.bounce_rate == 0.0 and base_day2.avg_visit_duration == 30.0
    # Нулевая строка 12.01 отброшена.
    assert not any(r.stat_date == date(2026, 1, 12) for r in rows)

    # Разрезы по кампаниям (campaign_ext из UTMCampaign, имя из справочника Campaign).
    camp111 = find(counter_id=counter.id, campaign_ext="111", stat_date=date(2026, 1, 10), **empty_dims)
    assert (camp111.campaign_name, camp111.visits, camp111.visitors) == ("Весенняя кампания", 40, 30)
    assert find(counter_id=counter.id, campaign_ext="111", stat_date=date(2026, 1, 11), **empty_dims).visits == 20
    camp222 = find(counter_id=counter.id, campaign_ext="222", stat_date=date(2026, 1, 10), **empty_dims)
    assert (camp222.campaign_name, camp222.visits) == ("", 10)
    camp_named = find(counter_id=counter.id, campaign_ext="summer_sale", stat_date=date(2026, 1, 10), **empty_dims)
    assert camp_named.visits == 5
    # Строка без UTM Campaign в разрез по кампаниям не попадает.
    assert not any(r.campaign_ext == "" and r.visits == 50 and r.stat_date == date(2026, 1, 10) and r.gender == "Мужчины" for r in rows)

    # Соцдем: дубль male/25-34 после нормализации суммируется, средние — взвешенные по визитам.
    male = find(counter_id=counter.id, campaign_ext="", stat_date=date(2026, 1, 10), gender="Мужчины", age="25–34", income_grade="", device_type="", mobile_platform="", os="", browser="", geo_country="", geo_region="", geo_city="")
    assert (male.visits, male.visitors, male.pageviews) == (35, 30, 100)
    assert male.bounce_rate == pytest.approx((20.0 * 30 + 40.0 * 5) / 35, rel=1e-6)
    assert male.avg_visit_duration == pytest.approx((60.0 * 30 + 100.0 * 5) / 35, rel=1e-6)
    female = find(counter_id=counter.id, campaign_ext="", stat_date=date(2026, 1, 10), gender="Женщины", age="35–44", income_grade="", device_type="", mobile_platform="", os="", browser="", geo_country="", geo_region="", geo_city="")
    assert female.visits == 20

    # Устройства / ОС / браузеры.
    mobile = find(counter_id=counter.id, campaign_ext="", stat_date=date(2026, 1, 10), device_type="Смартфоны", os="Android", browser="Chrome", gender="", age="", income_grade="", mobile_platform="", geo_country="", geo_region="", geo_city="")
    assert (mobile.visits, mobile.visitors, mobile.pageviews) == (60, 50, 180)
    desktop = find(counter_id=counter.id, campaign_ext="", stat_date=date(2026, 1, 10), device_type="Компьютеры", os="Windows", browser="Яндекс Браузер", gender="", age="", income_grade="", mobile_platform="", geo_country="", geo_region="", geo_city="")
    assert desktop.visits == 30
    tablet = find(counter_id=counter.id, campaign_ext="", stat_date=date(2026, 1, 10), device_type="Планшеты", os="iOS", browser="Safari", gender="", age="", income_grade="", mobile_platform="", geo_country="", geo_region="", geo_city="")
    assert tablet.visits == 10

    # Гео.
    moscow = find(counter_id=counter.id, campaign_ext="", stat_date=date(2026, 1, 10), geo_country="Россия", geo_region="Москва и Московская область", geo_city="Москва", gender="", age="", income_grade="", device_type="", mobile_platform="", os="", browser="")
    assert (moscow.visits, moscow.visitors) == (70, 60)
    spb = find(counter_id=counter.id, campaign_ext="", stat_date=date(2026, 1, 10), geo_country="Россия", geo_region="Ленинградская область", geo_city="Санкт-Петербург", gender="", age="", income_grade="", device_type="", mobile_platform="", os="", browser="")
    assert spb.visits == 30

    # Повторный запуск идемпотентен.
    written_again = connector.sync_base_stats(db_session, counter, "2026-01-10", "2026-01-11")
    assert written_again == 13
    assert db_session.execute(select(func.count(MetricaStatDaily.id))).scalar_one() == 13


def test_base_stats_replace_retrospective_and_partial_scope(db_session, metrica_setup):
    fake = build_fake_metrica()
    connector = MetricaConnector(fake)
    counter = metrica_setup["counter"]
    connector.sync_base_stats(db_session, counter, "2026-01-10", "2026-01-11")

    slice_rows_before = db_session.execute(
        select(func.count(MetricaStatDaily.id)).where(
            (MetricaStatDaily.device_type != "") | (MetricaStatDaily.geo_country != "")
            | (MetricaStatDaily.gender != "")
        )
    ).scalar_one()
    assert slice_rows_before == 7

    # Ретроспектива: визиты за 10.01 выросли, строка за 11.01 исчезла из выгрузки API.
    fake.base_rows["base"] = [
        {"date": "2026-01-10", "visits": 120, "users": 90, "pageviews": 280, "bounceRate": 21.0, "avgVisitDurationSeconds": 61.0},
    ]
    written = connector.sync_base_stats(db_session, counter, "2026-01-10", "2026-01-11")
    assert written == 12
    db_session.expire_all()
    base_rows = db_session.execute(
        select(MetricaStatDaily).where(
            MetricaStatDaily.counter_id == counter.id,
            MetricaStatDaily.campaign_ext == "",
            MetricaStatDaily.gender == "",
            MetricaStatDaily.age == "",
            MetricaStatDaily.device_type == "",
            MetricaStatDaily.geo_country == "",
        )
    ).scalars().all()
    assert [(r.stat_date, r.visits, r.visitors, r.pageviews) for r in base_rows] == [
        (date(2026, 1, 10), 120, 90, 280)
    ]
    total_after_replace = db_session.execute(select(func.count(MetricaStatDaily.id))).scalar_one()
    assert total_after_replace == 12

    # Частичная загрузка без срезов: срезы сохраняются, база и кампании обновляются.
    fake.base_rows["base"][0]["visits"] = 130
    written_partial = connector.sync_base_stats(
        db_session, counter, "2026-01-10", "2026-01-11", include_slices=False
    )
    assert written_partial == 5  # 1 базовая строка + 4 строки кампаний (111 за 2 даты, 222, summer_sale)
    assert db_session.execute(
        select(func.count(MetricaStatDaily.id)).where(
            (MetricaStatDaily.device_type != "") | (MetricaStatDaily.geo_country != "")
            | (MetricaStatDaily.gender != "")
        )
    ).scalar_one() == 7  # срезы не тронуты
    db_session.expire_all()
    base_row = db_session.execute(
        select(MetricaStatDaily).where(
            MetricaStatDaily.counter_id == counter.id,
            MetricaStatDaily.campaign_ext == "",
            MetricaStatDaily.gender == "",
            MetricaStatDaily.age == "",
            MetricaStatDaily.device_type == "",
            MetricaStatDaily.geo_country == "",
        )
    ).scalar_one()
    assert base_row.visits == 130


# --- конверсионная статистика ----------------------------------------------


def test_sync_goal_stats_all_models_slices_and_api_aggregate(db_session, metrica_setup):
    fake = build_fake_metrica()
    connector = MetricaConnector(fake)
    counter = metrica_setup["counter"]
    goals = connector.sync_goals(db_session, counter)
    target_goals = [g for g in goals if g.is_target]
    assert [g.external_id for g in target_goals] == ["111", "222"]

    written = connector.sync_goal_stats(db_session, counter, "2026-01-10", "2026-01-11", goals=target_goals)
    rows = db_session.execute(select(MetricaGoalStat)).scalars().all()
    assert written == len(rows) == 76  # 19 строк на модель × 4 модели

    # Все 4 модели атрибуции запрошены, с корректными датами и периодом.
    goal_calls = [call for call in fake.calls if any("goal" in m for m in call["metrics"])]
    assert {call["attribution"] for call in goal_calls} == set(ATTRIBUTION_MODELS)
    assert all(call["attribution"] in ATTRIBUTION_MODELS for call in goal_calls)
    assert all(call["date1"] == "2026-01-10" and call["date2"] == "2026-01-11" for call in goal_calls)
    assert {row.attribution_model for row in rows} == set(ATTRIBUTION_MODELS)
    # Метрика выручки запрашивается только для ценной цели 111.
    last_base_metrics = next(
        call["metrics"] for call in goal_calls
        if call["attribution"] == "last" and call["dimensions"] == ["ym:s:date"]
    )
    assert "ym:s:goal111revenue" in last_base_metrics
    assert "ym:s:goal222revenue" not in last_base_metrics
    assert METRICA_ANY_GOAL_REACHES in last_base_metrics and METRICA_ANY_GOAL_USERS in last_base_metrics

    def find(model, stat_date, goal_key, *, campaign_ext="", **dims):
        base_dims = dict(gender="", age="", income_grade="", device_type="", mobile_platform="", os="", browser="", geo_country="", geo_region="", geo_city="")
        base_dims.update(dims)
        matches = [
            r for r in rows
            if r.attribution_model == model and r.stat_date == stat_date and r.goal_key == goal_key
            and r.campaign_ext == campaign_ext
            and all(getattr(r, key) == value for key, value in base_dims.items())
        ]
        assert len(matches) == 1, f"ожидалась одна строка: model={model}, date={stat_date}, goal={goal_key}, camp={campaign_ext}, dims={dims}; найдено {len(matches)}"
        return matches[0]

    # Ценная цель 111: достижения, целевые посетители, выручка.
    g111 = find("last", date(2026, 1, 10), "111")
    assert (g111.goal_name, g111.goal_visits, g111.goal_visitors, g111.revenue) == ("Покупка", 5.0, 4.0, 25000.0)
    assert g111.counter_id == counter.id
    assert g111.account_id == metrica_setup["account"].id
    # Те же данные по всем моделям (в фикстуре одинаковые, т.к. фейк не зависит от модели).
    for model in ATTRIBUTION_MODELS:
        row = find(model, date(2026, 1, 10), "111")
        assert (row.goal_visits, row.goal_visitors, row.revenue) == (5.0, 4.0, 25000.0)

    # Неценная цель 222: выручки нет.
    g222 = find("last", date(2026, 1, 10), "222")
    assert (g222.goal_name, g222.goal_visits, g222.goal_visitors, g222.revenue) == ("Заявка", 3.0, 2.0, 0.0)

    # Агрегат «хотя бы одна цель» берётся из API (anyGoal*), а не суммированием по целям:
    # сумма целевых посетителей по целям = 4 + 2 = 6, но API вернула 5.
    agg = find("last", date(2026, 1, 10), ALL_GOALS_KEY)
    assert (agg.goal_name, agg.goal_visits, agg.goal_visitors, agg.revenue) == (ALL_GOALS_NAME, 7.0, 5.0, 25000.0)

    # 11.01: цель 111 с нулевыми значениями не создаётся, цель 222 и агрегат есть.
    assert not any(
        r.goal_key == "111" and r.stat_date == date(2026, 1, 11) and r.campaign_ext == "" and r.gender == ""
        and r.device_type == "" and r.geo_country == "" for r in rows
    )
    g222_day2 = find("last", date(2026, 1, 11), "222")
    assert (g222_day2.goal_visits, g222_day2.goal_visitors) == (2.0, 2.0)
    agg_day2 = find("last", date(2026, 1, 11), ALL_GOALS_KEY)
    assert (agg_day2.goal_visits, agg_day2.goal_visitors, agg_day2.revenue) == (2.0, 2.0, 0.0)

    # Разрез по кампаниям: campaign_ext из UTMCampaign, имя из Campaign; anyGoalUsers=3 (не сумма 4).
    camp_agg = find("cross_device_first", date(2026, 1, 10), ALL_GOALS_KEY, campaign_ext="111")
    assert (camp_agg.campaign_name, camp_agg.goal_visits, camp_agg.goal_visitors, camp_agg.revenue) == (
        "Весенняя кампания", 5.0, 3.0, 20000.0
    )
    camp_111 = find("last", date(2026, 1, 10), "111", campaign_ext="111")
    assert (camp_111.goal_visits, camp_111.goal_visitors, camp_111.revenue) == (4.0, 3.0, 20000.0)
    # Строка с пустым UTM Campaign в разрез по кампаниям не попадает: в базе у цели 111
    # ровно 5 достижений (а не 4 + 1 из отброшенной строки с пустой кампанией).
    assert find("last", date(2026, 1, 10), "111").goal_visits == 5.0

    # Срез «пол/возраст».
    demo_agg = find("automatic", date(2026, 1, 10), ALL_GOALS_KEY, gender="Мужчины", age="25–34")
    assert (demo_agg.goal_visits, demo_agg.goal_visitors, demo_agg.revenue) == (3.0, 2.0, 10000.0)
    demo_f = find("last", date(2026, 1, 10), "222", gender="Женщины", age="35–44")
    assert (demo_f.goal_visits, demo_f.goal_visitors, demo_f.revenue) == (1.0, 1.0, 0.0)
    assert not any(r.gender == "Мужчины" and r.goal_key == "222" and r.goal_visits == 0 for r in rows)

    # Срез «устройства/ОС/браузер».
    device_agg = find("last", date(2026, 1, 10), ALL_GOALS_KEY, device_type="Смартфоны", os="Android", browser="Chrome")
    assert (device_agg.goal_visits, device_agg.goal_visitors, device_agg.revenue) == (3.0, 2.0, 15000.0)
    device_222 = find("last", date(2026, 1, 10), "222", device_type="Компьютеры", os="Windows", browser="Яндекс Браузер")
    assert device_222.goal_visits == 1.0

    # Срез «гео».
    geo_agg = find("last", date(2026, 1, 10), ALL_GOALS_KEY, geo_country="Россия", geo_region="Москва и Московская область", geo_city="Москва")
    assert (geo_agg.goal_visits, geo_agg.goal_visitors, geo_agg.revenue) == (4.0, 3.0, 20000.0)
    geo_111 = find("last", date(2026, 1, 10), "111", geo_country="Россия", geo_region="Москва и Московская область", geo_city="Москва")
    assert geo_111.goal_visits == 4.0

    # Повторный запуск идемпотентен.
    written_again = connector.sync_goal_stats(db_session, counter, "2026-01-10", "2026-01-11", goals=target_goals)
    assert written_again == 76
    assert db_session.execute(select(func.count(MetricaGoalStat.id))).scalar_one() == 76


def test_goal_stats_computes_aggregate_when_api_has_no_any_goal_metrics(db_session, metrica_setup):
    fake = build_fake_metrica()
    fake.reject_metrics = {METRICA_ANY_GOAL_REACHES, METRICA_ANY_GOAL_USERS}
    connector = MetricaConnector(fake)
    counter = metrica_setup["counter"]
    goals = [g for g in connector.sync_goals(db_session, counter) if g.is_target]

    written = connector.sync_goal_stats(db_session, counter, "2026-01-10", "2026-01-11", goals=goals)
    assert written == 76
    rows = db_session.execute(select(MetricaGoalStat)).scalars().all()

    # Запросы с anyGoal* отклонялись API (400), коннектор повторил без них.
    rejected_calls = [c for c in fake.calls if any(m in fake.reject_metrics for m in c["metrics"])]
    assert rejected_calls, "должна была быть попытка запроса с агрегатными метриками"
    successful_last = [
        c for c in fake.calls
        if c["attribution"] == "last" and c["dimensions"] == ["ym:s:date"]
        and not any(m in fake.reject_metrics for m in c["metrics"])
    ]
    assert successful_last
    # Выручка при этом сохраняется (используется вариант без anyGoal, но с revenue).
    assert "ym:s:goal111revenue" in successful_last[-1]["metrics"]

    agg = next(
        r for r in rows
        if r.attribution_model == "last" and r.stat_date == date(2026, 1, 10)
        and r.goal_key == ALL_GOALS_KEY and r.campaign_ext == ""
        and r.gender == "" and r.device_type == "" and r.geo_country == ""
    )
    # Агрегат посчитан суммированием по целям: достижения 5+3=8, посетители 4+2=6, выручка 25000.
    assert (agg.goal_visits, agg.goal_visitors, agg.revenue) == (8.0, 6.0, 25000.0)

    # В срезе «мужчины 25–34»: 2+1=3 достижения, 2+1=3 посетителя (сумма по целям).
    demo_agg = next(
        r for r in rows
        if r.attribution_model == "automatic" and r.stat_date == date(2026, 1, 10)
        and r.goal_key == ALL_GOALS_KEY and r.gender == "Мужчины" and r.age == "25–34"
    )
    assert (demo_agg.goal_visits, demo_agg.goal_visitors, demo_agg.revenue) == (3.0, 3.0, 10000.0)


def test_goal_stats_fallback_without_revenue_metrics(db_session, metrica_setup):
    fake = build_fake_metrica()
    fake.reject_metrics = {
        METRICA_ANY_GOAL_REACHES,
        METRICA_ANY_GOAL_USERS,
        "ym:s:goal111revenue",
    }
    connector = MetricaConnector(fake)
    counter = metrica_setup["counter"]
    goals = [g for g in connector.sync_goals(db_session, counter) if g.is_target]

    written = connector.sync_goal_stats(db_session, counter, "2026-01-10", "2026-01-11", goals=goals)
    assert written == 76
    rows = db_session.execute(select(MetricaGoalStat)).scalars().all()
    assert all(r.revenue == 0.0 for r in rows)
    agg = next(
        r for r in rows
        if r.attribution_model == "last" and r.stat_date == date(2026, 1, 10)
        and r.goal_key == ALL_GOALS_KEY and r.campaign_ext == ""
        and r.gender == "" and r.device_type == "" and r.geo_country == ""
    )
    assert (agg.goal_visits, agg.goal_visitors, agg.revenue) == (8.0, 6.0, 0.0)
    # Успешный запрос не содержит ни агрегатных, ни revenue-метрик.
    successful = [
        c for c in fake.calls
        if not any(m in fake.reject_metrics for m in c["metrics"])
    ]
    assert successful
    assert all("revenue" not in " ".join(c["metrics"]) for c in successful)


def test_goal_stats_models_filter_replace_and_idempotency(db_session, metrica_setup):
    fake = build_fake_metrica()
    connector = MetricaConnector(fake)
    counter = metrica_setup["counter"]
    goals = [g for g in connector.sync_goals(db_session, counter) if g.is_target]

    written = connector.sync_goal_stats(
        db_session, counter, "2026-01-10", "2026-01-11", goals=goals, models=["last"]
    )
    assert written == 19
    rows = db_session.execute(select(MetricaGoalStat)).scalars().all()
    assert {r.attribution_model for r in rows} == {"last"}
    goal_calls = [c for c in fake.calls if any("goal" in m for m in c["metrics"])]
    assert {c["attribution"] for c in goal_calls} == {"last"}
    # В запросе только last-метрики.
    assert all("_cross_device" not in m and not m.endswith("_automatic") for m in goal_calls[0]["metrics"])

    # Повтор идемпотентен.
    assert connector.sync_goal_stats(
        db_session, counter, "2026-01-10", "2026-01-11", goals=goals, models=["last"]
    ) == 19
    assert db_session.execute(select(func.count(MetricaGoalStat.id))).scalar_one() == 19

    # Ретроспектива: достижения выросли, строка за 11.01 исчезла.
    fake.goal_rows["base"] = [
        {
            "date": "2026-01-10",
            "goal111reaches": 8, "goal111users": 6, "goal111revenue": 40000,
            "goal222reaches": 3, "goal222users": 2,
            "anyGoalReaches": 9, "anyGoalUsers": 7,
        }
    ]
    written_after = connector.sync_goal_stats(
        db_session, counter, "2026-01-10", "2026-01-11", goals=goals, models=["last"]
    )
    # base: 111, 222, __all__ = 3; campaign 3; demographics 5; device 4; geo 2 = 17
    assert written_after == 17
    db_session.expire_all()
    rows_after = db_session.execute(select(MetricaGoalStat)).scalars().all()
    assert len(rows_after) == 17
    assert not any(r.stat_date == date(2026, 1, 11) for r in rows_after)
    updated = next(
        r for r in rows_after
        if r.stat_date == date(2026, 1, 10) and r.goal_key == "111" and r.campaign_ext == ""
        and r.gender == "" and r.device_type == "" and r.geo_country == ""
    )
    assert (updated.goal_visits, updated.goal_visitors, updated.revenue) == (8.0, 6.0, 40000.0)
    updated_agg = next(
        r for r in rows_after
        if r.stat_date == date(2026, 1, 10) and r.goal_key == ALL_GOALS_KEY and r.campaign_ext == ""
        and r.gender == "" and r.device_type == "" and r.geo_country == ""
    )
    assert (updated_agg.goal_visits, updated_agg.goal_visitors, updated_agg.revenue) == (9.0, 7.0, 40000.0)

    with pytest.raises(ValueError, match="Неизвестная модель атрибуции"):
        connector.sync_goal_stats(db_session, counter, "2026-01-10", "2026-01-11", goals=goals, models=["unknown"])


def test_metrica_connector_auto_client_sync_counter_like_sync_service(db_session):
    """Режим без явного клиента: токен из Connection, вызов sync_counter(session, counter, account, start, end)."""
    from datetime import timedelta

    from app.config import Settings
    from app.services.token_crypto import encrypt_token
    from app.timeutil import naive_utcnow

    direct_connection = make_connection(db_session, provider="direct", yandex_login="auto-direct")
    account = make_ad_account(db_session, direct_connection)
    metrica_connection = make_connection(db_session, provider="metrica", yandex_login="auto-metrica")
    metrica_connection.access_token_enc = encrypt_token("auto-metrica-token")
    metrica_connection.expires_at = naive_utcnow() + timedelta(hours=1)
    db_session.commit()
    counter = make_counter(db_session, metrica_connection, external_id="42")

    seen_auth: list[str | None] = []

    def short(name: str) -> str:
        return name.rsplit(":", 1)[-1]

    def handler(request: httpx.Request) -> httpx.Response:
        seen_auth.append(request.headers.get("Authorization"))
        if request.url.host != "api-metrika.yandex.net":
            return httpx.Response(404, json={"message": "not found"})
        if request.url.path == "/management/v1/counter/42/goals":
            return httpx.Response(200, json={"goals": [{"id": 111, "name": "Покупка", "default_price": 5000}]})
        if request.url.path == "/stat/v1/data":
            metrics = request.url.params["metrics"].split(",")
            dims = request.url.params["dimensions"].split(",")
            dim_values = {
                "date": "2026-01-10",
                "UTMCampaign": "111_кампания",
                "gender": "male",
                "ageInterval": "25-34",
                "deviceCategory": "smartphone",
                "operatingSystem": "Android",
                "browser": "Chrome",
                "country": "Russia",
                "region": "Москва",
                "city": "Москва",
            }
            row: list = [dim_values[short(dim)] for dim in dims]
            for metric in metrics:
                key = short(metric)
                if key == "visits":
                    row.append(10)
                elif key in {"users", "visitors"}:
                    row.append(8)
                elif key == "pageviews":
                    row.append(25)
                elif key == "bounceRate":
                    row.append(20.0)
                elif key == "avgVisitDurationSeconds":
                    row.append(45.0)
                elif key.lower().endswith("reaches"):
                    row.append(2)
                elif key.lower().endswith("users"):
                    row.append(2)
                elif key.lower().endswith("revenue"):
                    row.append(1000)
                else:
                    row.append(1)
            payload = {
                "query": {"metrics": metrics},
                "data": {
                    "dimensions": [{"name": dim} for dim in dims],
                    "metrics": [row],
                    "total_rows": 1,
                    "sampled": False,
                    "sample_share": 1.0,
                },
            }
            return httpx.Response(200, json=payload)
        return httpx.Response(404, json={"message": "not found"})

    connector = MetricaConnector(
        transport=httpx.MockTransport(handler),
        settings=Settings(yandex_api_max_retries=0, yandex_api_backoff_seconds=0),
        sleep=lambda _: None,
    )
    summary = connector.sync_counter(db_session, counter, account, "2026-01-10", "2026-01-10")
    assert summary.goals == 1
    assert summary.base_rows == 5  # база, кампании, соцдем, устройства, гео
    assert summary.goal_rows == 40  # 4 модели × 5 областей × (цель 111 + агрегат __all__)
    assert counter.linked_ad_account_id == account.id
    assert seen_auth and all(value == "OAuth auto-metrica-token" for value in seen_auth)

    db_session.expire_all()
    rows = db_session.execute(select(MetricaGoalStat)).scalars().all()
    assert len(rows) == 40
    assert {r.attribution_model for r in rows} == set(ATTRIBUTION_MODELS)
    assert {r.goal_key for r in rows} == {"111", ALL_GOALS_KEY}
    base_row = next(
        r for r in rows
        if r.attribution_model == "last" and r.goal_key == "111" and r.campaign_ext == ""
        and r.gender == "" and r.device_type == "" and r.geo_country == ""
    )
    assert (base_row.goal_visits, base_row.goal_visitors, base_row.revenue) == (2.0, 2.0, 1000.0)
    agg_row = next(
        r for r in rows
        if r.attribution_model == "last" and r.goal_key == ALL_GOALS_KEY and r.campaign_ext == ""
        and r.gender == "" and r.device_type == "" and r.geo_country == ""
    )
    assert (agg_row.goal_visits, agg_row.goal_visitors, agg_row.revenue) == (2.0, 2.0, 1000.0)
    # Явный sync_counter без периода — понятная ошибка.
    with pytest.raises(ValueError, match="Не указан период"):
        connector.sync_counter(db_session, counter, account)


# --- полный период ---------------------------------------------------------


def test_sync_period_end_to_end_and_idempotency(db_session, metrica_setup):
    fake = build_fake_metrica()
    connector = MetricaConnector(fake)
    counter = metrica_setup["counter"]

    summary = connector.sync_period(db_session, counter, "2026-01-10", "2026-01-11")
    assert (summary.period_start, summary.period_end) == (date(2026, 1, 10), date(2026, 1, 11))
    # Ретаргетинговая цель 333 не считается конверсионной.
    assert summary.goals == 2
    assert summary.base_rows == 13
    assert summary.goal_rows == 76
    assert summary.attribution_models == list(ATTRIBUTION_MODELS)
    assert counter.last_synced_at is not None

    # В БД все 4 модели, 3 цели в справочнике (включая ретаргетинг).
    assert db_session.execute(select(func.count(MetricaStatDaily.id))).scalar_one() == 13
    assert db_session.execute(select(func.count(MetricaGoalStat.id))).scalar_one() == 76
    assert db_session.execute(select(func.count(MetricaGoal.id))).scalar_one() == 3
    models_in_db = set(db_session.execute(select(MetricaGoalStat.attribution_model).distinct()).scalars().all())
    assert models_in_db == set(ATTRIBUTION_MODELS)
    # Ретаргетинговая цель 333 не попала в статистику.
    goal_keys = set(db_session.execute(select(MetricaGoalStat.goal_key).distinct()).scalars().all())
    assert goal_keys == {"111", "222", ALL_GOALS_KEY}

    # Повторный запуск не создаёт дублей.
    summary2 = connector.sync_period(db_session, counter, "2026-01-10", "2026-01-11")
    assert (summary2.goals, summary2.base_rows, summary2.goal_rows) == (2, 13, 76)
    assert db_session.execute(select(func.count(MetricaStatDaily.id))).scalar_one() == 13
    assert db_session.execute(select(func.count(MetricaGoalStat.id))).scalar_one() == 76

    # Период с неверными датами отклоняется.
    with pytest.raises(ValueError, match="больше даты окончания"):
        connector.sync_period(db_session, counter, "2026-01-11", "2026-01-10")
