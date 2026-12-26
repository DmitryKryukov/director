from __future__ import annotations

import json
from datetime import date

import httpx
import pytest
from conftest_connectors import (  # noqa: F401
    db_session,
    make_ad_account,
    make_connection,
)
from sqlalchemy import func, select

from app.models import (
    ATTRIBUTION_MODELS,
    Ad,
    AdGroup,
    Campaign,
    DirectGoalStat,
    DirectStatDaily,
)
from app.services.direct_client import (
    DirectApiClient,
    DirectApiError,
    ReportResult,
    parse_report,
)
from app.services.direct_connector import (
    DirectConnector,
    build_report_definition,
    normalize_attribution_model,
    parse_goal_metric_field,
)

BASE_URL = "https://api.direct.yandex.com/json/v5"


# ===========================================================================
# DirectApiClient
# ===========================================================================


def make_client(handler, **kwargs) -> tuple[DirectApiClient, list[float]]:
    sleeps: list[float] = []
    params = dict(
        access_token="test-token",
        transport=httpx.MockTransport(handler),
        sleep=sleeps.append,
        backoff_seconds=0.5,
        max_retries=3,
    )
    params.update(kwargs)
    return DirectApiClient(**params), sleeps


def test_direct_client_call_and_client_info():
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == f"{BASE_URL}/clients"
        assert request.headers["Authorization"] == "Bearer test-token"
        assert request.headers["Accept-Language"] == "ru"
        body = json.loads(request.content.decode())
        seen.append(body)
        assert body["method"] == "get"
        return httpx.Response(
            200,
            json={"result": {"Clients": [{"Login": "client-a", "ClientId": 101, "Currency": "RUB"}]}},
        )

    client, sleeps = make_client(handler)
    try:
        info = client.get_client_info()
        assert info == {"Login": "client-a", "ClientId": 101, "Currency": "RUB"}
        assert seen[0]["params"]["FieldNames"][:2] == ["Login", "ClientId"]
        assert sleeps == []

        result = client.call("clients", "get", {"FieldNames": ["Login"]})
        assert result == {"Clients": [{"Login": "client-a", "ClientId": 101, "Currency": "RUB"}]}
    finally:
        client.close()


def test_direct_client_retries_limit_codes_5xx_429_and_network():
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        if len(calls) == 1:
            return httpx.Response(
                200,
                json={"error": {"error_code": 52, "error_string": "Not enough units", "error_detail": "wait"}},
            )
        if len(calls) == 2:
            return httpx.Response(503, text="Service Unavailable")
        if len(calls) == 3:
            return httpx.Response(429, headers={"Retry-After": "0.25"}, json={"error": {"error_code": 53, "error_string": "Too many"}})
        if len(calls) == 4:
            raise httpx.ConnectError("connection reset", request=request)
        return httpx.Response(200, json={"result": {"Campaigns": [{"Id": 1, "Name": "Ок"}]}})

    client, sleeps = make_client(handler, max_retries=5)
    try:
        result = client.call("campaigns", "get", {})
        assert result == {"Campaigns": [{"Id": 1, "Name": "Ок"}]}
        assert len(calls) == 5
        # 52 -> 0.5, 503 -> 1.0, 429 c Retry-After 0.25 -> 0.25, network -> 4.0
        assert sleeps == [0.5, 1.0, 0.25, 4.0]
    finally:
        client.close()


def test_direct_client_non_retryable_error_and_401():
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        if request.url.path.endswith("/campaigns"):
            return httpx.Response(
                200,
                json={"error": {"error_code": 1000, "error_string": "Неизвестная ошибка", "request_id": "req-1"}},
            )
        return httpx.Response(401, json={"error": {"error_code": 401, "error_string": "Unauthorized"}})

    client, sleeps = make_client(handler)
    try:
        with pytest.raises(DirectApiError) as exc_info:
            client.get_campaigns()
        err = exc_info.value
        assert err.code == 1000
        assert "1000" in err.message and "Неизвестная ошибка" in err.message
        assert err.request_id == "req-1"
        assert err.retryable is False
        assert len(calls) == 1
        assert sleeps == []

        with pytest.raises(DirectApiError, match="Токен доступа Яндекса недействителен"):
            client.call("clients", "get", {})
        assert len(calls) == 2
    finally:
        client.close()


def test_direct_client_network_error_exhausts_retries():
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        raise httpx.ConnectTimeout("timeout", request=request)

    client, sleeps = make_client(handler, max_retries=1, backoff_seconds=0.3)
    try:
        with pytest.raises(DirectApiError, match="Не удалось соединиться с API Директа"):
            client.call("clients", "get", {})
        assert len(calls) == 2
        assert sleeps == [0.3]
    finally:
        client.close()


def test_direct_client_pagination_and_default_fields():
    requests_seen: list[tuple[str, dict]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        service = request.url.path.rsplit("/", 1)[-1]
        body = json.loads(request.content.decode())
        requests_seen.append((service, body))
        if service == "campaigns":
            offset = body["params"]["Page"]["Offset"]
            if offset == 0:
                return httpx.Response(
                    200,
                    json={"result": {"Campaigns": [{"Id": 1, "Name": "A"}, {"Id": 2, "Name": "B"}], "LimitedBy": 2}},
                )
            return httpx.Response(200, json={"result": {"Campaigns": [{"Id": 3, "Name": "C"}]}})
        if service == "adgroups":
            return httpx.Response(200, json={"result": {"AdGroups": [{"Id": 11, "CampaignId": 1, "Name": "Группа"}]}})
        if service == "ads":
            return httpx.Response(
                200,
                json={
                    "result": {
                        "Ads": [
                            {
                                "Id": 111,
                                "CampaignId": 1,
                                "AdGroupId": 11,
                                "Type": "TEXT_AD",
                                "TextAd": {"Title": "Заголовок", "Title2": "Второй"},
                            }
                        ]
                    }
                },
            )
        return httpx.Response(404, json={"error": {"error_code": 404, "error_string": "Not found"}})

    client, _ = make_client(handler)
    try:
        campaigns = client.get_campaigns(limit=2)
        assert [c["Id"] for c in campaigns] == [1, 2, 3]
        campaign_calls = [body for service, body in requests_seen if service == "campaigns"]
        assert [body["params"]["Page"]["Offset"] for body in campaign_calls] == [0, 2]
        assert campaign_calls[0]["params"]["Page"]["Limit"] == 2
        assert campaign_calls[0]["params"]["FieldNames"] == ["Id", "Name", "Type", "State", "Status", "StartDate"]
        assert campaign_calls[0]["params"]["SelectionCriteria"] == {}

        groups = client.get_ad_groups()
        assert groups == [{"Id": 11, "CampaignId": 1, "Name": "Группа"}]
        group_call = [body for service, body in requests_seen if service == "adgroups"][0]
        assert "CampaignId" in group_call["params"]["FieldNames"]

        ads = client.get_ads()
        assert ads[0]["TextAd"]["Title"] == "Заголовок"
        ads_call = [body for service, body in requests_seen if service == "ads"][0]
        assert "TextAd" in ads_call["params"]["FieldNames"]
        assert "AdGroupId" in ads_call["params"]["FieldNames"]
    finally:
        client.close()


def test_direct_client_report_polls_and_parses_tsv():
    posts: list[httpx.Request] = []
    responses = [
        httpx.Response(202, json={"retry_in": 3}),
        httpx.Response(200, json={"status": "pending", "jobId": "job-42", "retry_in": 1}),
        httpx.Response(
            200,
            text=(
                "Date\tCampaignId\tImpressions\tClicks\tCost\n"
                "2026-01-10\t1\t100\t5\t12.50\n"
                "2026-01-11\t1\t--\t0\t--\n"
                "Total rows: 2\n"
                "Total cost: 12.50\n"
            ),
        ),
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        posts.append(request)
        assert str(request.url) == f"{BASE_URL}/reports"
        assert request.headers["Authorization"] == "Bearer test-token"
        assert request.headers["processingMode"] == "auto"
        assert request.headers["skipReportHeader"] == "true"
        assert request.headers["skipReportSummary"] == "true"
        assert request.headers["returnMoneyInMicros"] == "false"
        return responses[len(posts) - 1]

    client, sleeps = make_client(handler)
    try:
        definition = {
            "SelectionCriteria": {"DateFrom": "2026-01-10", "DateTo": "2026-01-11"},
            "FieldNames": ["Date", "CampaignId", "Impressions", "Clicks", "Cost"],
            "ReportName": "test-report",
            "ReportType": "CUSTOM_REPORT",
            "DateRangeType": "CUSTOM_DATE",
        }
        report = client.get_report(definition)
        assert isinstance(report, ReportResult)
        assert report.columns == ["Date", "CampaignId", "Impressions", "Clicks", "Cost"]
        assert report.row_count == 2
        assert report.rows[0] == {"Date": "2026-01-10", "CampaignId": "1", "Impressions": "100", "Clicks": "5", "Cost": "12.50"}
        assert report.rows[1]["Impressions"] == "--"
        assert sleeps == [3.0, 1.0]
        body = json.loads(posts[0].content.decode())
        assert body["params"]["Format"] == "TSV"
        assert body["params"]["SelectionCriteria"]["DateFrom"] == "2026-01-10"
    finally:
        client.close()


def test_direct_client_report_supports_done_job_status_with_inline_data():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "status": "done",
                "jobId": "job-7",
                "data": "Date\tCampaignId\tImpressions\n2026-01-10\t1\t42\n",
            },
        )

    client, sleeps = make_client(handler)
    try:
        report = client.get_report({"FieldNames": ["Date", "CampaignId", "Impressions"], "ReportName": "inline"})
        assert report.rows == [{"Date": "2026-01-10", "CampaignId": "1", "Impressions": "42"}]
        assert sleeps == []
    finally:
        client.close()


def test_direct_client_report_retries_limit_error_and_respects_timeout():
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        if len(calls) == 1:
            return httpx.Response(
                200, json={"error": {"error_code": 52, "error_string": "Not enough units", "error_detail": "wait"}}
            )
        return httpx.Response(200, text="Date\tImpressions\n2026-01-10\t5\n")

    client, sleeps = make_client(handler, max_retries=1, backoff_seconds=0.2)
    try:
        report = client.get_report({"FieldNames": ["Date", "Impressions"], "ReportName": "limit-retry"})
        assert report.rows == [{"Date": "2026-01-10", "Impressions": "5"}]
        assert sleeps == [0.2]
    finally:
        client.close()

    def always_pending(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"retry_in": 5})

    client2, _ = make_client(always_pending)
    try:
        with pytest.raises(DirectApiError, match="не сформирован за отведённое время"):
            client2.get_report({"FieldNames": ["Date"], "ReportName": "slow"}, max_wait_seconds=0.05)
    finally:
        client2.close()


def test_parse_report_handles_summary_empty_and_whitespace():
    text = (
        "Criterion\tDate\tImpressions\tCost\n"
        "  \n"
        "Ключ\t2026-01-10\t10\t5.5\n"
        "Итого\t\t\t\n"
        "Total rows: 1\n"
    )
    report = parse_report(text)
    assert report.columns == ["Criterion", "Date", "Impressions", "Cost"]
    assert report.rows == [{"Criterion": "Ключ", "Date": "2026-01-10", "Impressions": "10", "Cost": "5.5"}]

    empty = parse_report("")
    assert empty.columns == [] and empty.rows == []
    only_summary = parse_report("Total rows: 0\n")
    assert only_summary.rows == []
    assert DirectApiClient.parse_report("A\tB\n1\t2\n").rows == [{"A": "1", "B": "2"}]


# ===========================================================================
# DirectConnector (на фикстурах)
# ===========================================================================


class FixtureDirectClient:
    """Фейковый клиент Директа: отдаёт фикстуры по виду отчёта и уровню."""

    def __init__(self) -> None:
        self.campaigns_data: list[dict] = []
        self.groups_data: list[dict] = []
        self.ads_data: list[dict] = []
        self.report_fixtures: dict[tuple[str, str], list[dict]] = {}
        self.report_calls: list[dict] = []
        self.raise_on_prefixes: tuple[str, ...] = ()

    def get_campaigns(self):
        return [dict(item) for item in self.campaigns_data]

    def get_ad_groups(self):
        return [dict(item) for item in self.groups_data]

    def get_ads(self):
        return [dict(item) for item in self.ads_data]

    def get_report(self, definition):
        fields = list(definition["FieldNames"])
        self.report_calls.append(definition)
        for prefix in self.raise_on_prefixes:
            if any(field.startswith(prefix) for field in fields):
                raise DirectApiError(
                    f"Неизвестное поле {prefix}", code=8000, error_string="Unknown field"
                )
        kind = _classify_report(fields)
        level = "ad" if "AdId" in fields else ("group" if "AdGroupId" in fields else "campaign")
        rows = self.report_fixtures.get((kind, level), [])
        aligned = [{field: ("" if row.get(field) is None else str(row.get(field, ""))) for field in fields} for row in rows]
        return ReportResult(columns=fields, rows=aligned, raw_text="")


def _classify_report(fields: list[str]) -> str:
    if any(field.startswith("Conversions_") for field in fields):
        if "Gender" in fields:
            return "goals_demographics"
        if "IncomeGrade" in fields:
            return "goals_income"
        if "Device" in fields:
            return "goals_device"
        if "LocationOfPresenceName" in fields:
            return "goals_geo"
        return "goals"
    if "Gender" in fields:
        return "demographics"
    if "IncomeGrade" in fields:
        return "income"
    if "Device" in fields:
        return "device"
    if "LocationOfPresenceName" in fields:
        return "geo"
    return "base"


def build_fake_client() -> FixtureDirectClient:
    fake = FixtureDirectClient()
    fake.campaigns_data = [
        {"Id": 1, "Name": "Весенняя кампания", "Type": "TEXT_CAMPAIGN", "State": "ON", "Status": "ACCEPTED", "StartDate": "2026-01-01"},
        {"Id": 2, "Name": "Летняя кампания", "Type": "UNIFIED_CAMPAIGN", "State": "SUSPENDED", "Status": "MODERATION", "StartDate": "2026-02-01"},
    ]
    fake.groups_data = [
        {"Id": 11, "CampaignId": 1, "Name": "Группа 1", "State": "ON", "Status": "ACCEPTED"},
        {"Id": 12, "CampaignId": 2, "Name": "Группа 2", "State": "OFF", "Status": "DRAFT"},
    ]
    fake.ads_data = [
        {"Id": 111, "CampaignId": 1, "AdGroupId": 11, "State": "ON", "Status": "ACCEPTED", "Type": "TEXT_AD", "TextAd": {"Title": "Заголовок 1", "Title2": "Заголовок 2"}},
        {"Id": 112, "CampaignId": 1, "AdGroupId": 11, "State": "OFF", "Status": "REJECTED", "Type": "TEXT_AD", "TextAd": {"Title": "Только заголовок"}},
        {"Id": 113, "CampaignId": 2, "AdGroupId": 12, "State": "ON", "Status": "ACCEPTED", "Type": "MOBILE_APP_AD", "MobileAppAd": {"Title": "Приложение"}},
    ]
    fake.report_fixtures = {
        ("base", "campaign"): [
            {"Date": "2026-01-10", "CampaignId": 1, "CampaignName": "Весенняя кампания", "Impressions": 1000, "Clicks": 50, "Cost": "1234.50"},
            {"Date": "2026-01-10", "CampaignId": 2, "CampaignName": "Летняя кампания", "Impressions": 200, "Clicks": 10, "Cost": "300"},
            {"Date": "2026-01-11", "CampaignId": 1, "CampaignName": "Весенняя кампания", "Impressions": 500, "Clicks": 25, "Cost": "600,25"},
            {"Date": "2026-01-11", "CampaignId": 2, "CampaignName": "Летняя кампания", "Impressions": 0, "Clicks": 0, "Cost": "--"},
        ],
        ("base", "group"): [
            {"Date": "2026-01-10", "CampaignId": 1, "CampaignName": "Весенняя", "AdGroupId": 11, "AdGroupName": "Группа 1", "Impressions": 800, "Clicks": 40, "Cost": "1000.10"},
            {"Date": "2026-01-11", "CampaignId": 1, "CampaignName": "Весенняя", "AdGroupId": 11, "Impressions": 300, "Clicks": 20, "Cost": "400"},
        ],
        ("base", "ad"): [
            {"Date": "2026-01-10", "CampaignId": 1, "CampaignName": "Весенняя", "AdGroupId": 11, "AdGroupName": "Группа 1", "AdId": 111, "Impressions": 600, "Clicks": 30, "Cost": "800"},
            {"Date": "2026-01-11", "CampaignId": 1, "AdGroupId": 11, "AdId": 112, "Impressions": 50, "Clicks": 2, "Cost": "30.50"},
        ],
        ("demographics", "campaign"): [
            {"Date": "2026-01-10", "CampaignId": 1, "CampaignName": "Весенняя", "Gender": "male", "Age": "25-34", "Impressions": 400, "Clicks": 20, "Cost": "500"},
            {"Date": "2026-01-10", "CampaignId": 1, "CampaignName": "Весенняя", "Gender": "GENDER_FEMALE", "Age": "AGE_55_INF", "Impressions": 300, "Clicks": 15, "Cost": "350"},
            {"Date": "2026-01-10", "CampaignId": 1, "CampaignName": "Весенняя", "Gender": "unknown", "Age": "unknown", "Impressions": 100, "Clicks": 5, "Cost": "100"},
            {"Date": "2026-01-10", "CampaignId": 1, "CampaignName": "Весенняя", "Gender": "male", "Age": "25-34", "Impressions": 50, "Clicks": 2, "Cost": "60"},
        ],
        ("demographics", "ad"): [
            {"Date": "2026-01-10", "CampaignId": 1, "CampaignName": "Весенняя", "AdGroupId": 11, "AdGroupName": "Группа 1", "AdId": 111, "Gender": "female", "Age": "18-24", "Impressions": 150, "Clicks": 9, "Cost": "160.5"},
        ],
        ("income", "campaign"): [
            {"Date": "2026-01-10", "CampaignId": 1, "CampaignName": "Весенняя", "IncomeGrade": "TOP_1_PERCENT", "Impressions": 100, "Clicks": 8, "Cost": "200"},
            {"Date": "2026-01-10", "CampaignId": 1, "CampaignName": "Весенняя", "IncomeGrade": "TOP_2_5_PERCENT", "Impressions": 150, "Clicks": 7, "Cost": "180"},
            {"Date": "2026-01-10", "CampaignId": 1, "CampaignName": "Весенняя", "IncomeGrade": "TOP_6_10", "Impressions": 120, "Clicks": 4, "Cost": "120"},
            {"Date": "2026-01-10", "CampaignId": 1, "CampaignName": "Весенняя", "IncomeGrade": "OTHER", "Impressions": 330, "Clicks": 11, "Cost": "300"},
        ],
        ("device", "campaign"): [
            {"Date": "2026-01-10", "CampaignId": 1, "CampaignName": "Весенняя", "Device": "DESKTOP", "MobilePlatform": "", "Impressions": 500, "Clicks": 25, "Cost": "600"},
            {"Date": "2026-01-10", "CampaignId": 1, "CampaignName": "Весенняя", "Device": "MOBILE", "MobilePlatform": "android", "Impressions": 300, "Clicks": 15, "Cost": "300"},
            {"Date": "2026-01-10", "CampaignId": 1, "CampaignName": "Весенняя", "Device": "MOBILE", "MobilePlatform": "ios", "Impressions": 200, "Clicks": 10, "Cost": "250"},
            {"Date": "2026-01-10", "CampaignId": 1, "CampaignName": "Весенняя", "Device": "TABLET", "MobilePlatform": "ios", "Impressions": 100, "Clicks": 5, "Cost": "100"},
        ],
        ("device", "group"): [
            {"Date": "2026-01-10", "CampaignId": 1, "AdGroupId": 11, "AdGroupName": "Группа 1", "Device": "smartphone", "MobilePlatform": "android", "Impressions": 90, "Clicks": 6, "Cost": "99"},
        ],
        ("geo", "campaign"): [
            {"Date": "2026-01-10", "CampaignId": 1, "CampaignName": "Весенняя", "LocationOfPresenceName": "Москва", "Impressions": 600, "Clicks": 30, "Cost": "700"},
            {"Date": "2026-01-10", "CampaignId": 1, "CampaignName": "Весенняя", "LocationOfPresenceName": "Санкт-Петербург", "Impressions": 400, "Clicks": 20, "Cost": "500"},
        ],
        ("goals", "campaign"): [
            {
                "Date": "2026-01-10", "CampaignId": 1, "CampaignName": "Весенняя кампания",
                "Conversions_111_last": 5, "ConversionRate_111_last": "10.5", "CostPerConversion_111_last": "246.9",
                "Revenue_111_last": 15000, "GoalsRoi_111_last": "1215.0",
                "Conversions_111_cross_device_last_significant": 4, "ConversionRate_111_cross_device_last_significant": 8,
                "CostPerConversion_111_cross_device_last_significant": 300, "Revenue_111_cross_device_last_significant": 12000,
                "GoalsRoi_111_cross_device_last_significant": 970,
                "Conversions_111_cross_device_first": 3, "ConversionRate_111_cross_device_first": "--",
                "Revenue_111_cross_device_first": 9000, "GoalsRoi_111_cross_device_first": 700,
                "Conversions_111_automatic": 6, "ConversionRate_111_automatic": 12, "CostPerConversion_111_automatic": 200,
                "Revenue_111_automatic": 18000, "GoalsRoi_111_automatic": 1450,
                "Conversions_222_last": 2, "ConversionRate_222_last": 4, "CostPerConversion_222_last": 600,
                "Revenue_222_last": "--", "GoalsRoi_222_last": "--",
                "Conversions_222_cross_device_last_significant": 2, "ConversionRate_222_cross_device_last_significant": 4,
                "Revenue_222_cross_device_last_significant": "--",
                "Conversions_222_automatic": 1, "ConversionRate_222_automatic": 2, "Revenue_222_automatic": "--",
            },
            {
                "Date": "2026-01-11", "CampaignId": 2, "CampaignName": "Летняя кампания",
                "Conversions_111_cross_device_first": 2, "ConversionRate_111_cross_device_first": "5.5",
                "Revenue_111_cross_device_first": 5000,
                "Conversions_111_cross_device_last_significant": 1, "Revenue_111_cross_device_last_significant": 2500,
                "Conversions_111_automatic": 1, "Revenue_111_automatic": 3000,
                "Conversions_222_last": 3, "CostPerConversion_222_last": "100.5",
                "Conversions_222_automatic": 2,
                "Conversions_111_last": 0, "Revenue_111_last": "--",
            },
            {
                "Date": "2026-01-11", "CampaignId": 1, "CampaignName": "Весенняя кампания",
                "Conversions_111_last": "--", "Revenue_111_last": "--", "GoalsRoi_111_last": "--",
            },
        ],
        ("goals_demographics", "campaign"): [
            {
                "Date": "2026-01-10", "CampaignId": 1, "Gender": "male", "Age": "25-34",
                "Conversions_111_last": 3, "ConversionRate_111_last": "7.5", "Revenue_111_last": 9000,
                "Conversions_222_last": 1,
            },
            {
                "Date": "2026-01-10", "CampaignId": 1, "Gender": "female", "Age": "age_35_44",
                "Conversions_111_cross_device_first": 2, "Revenue_111_cross_device_first": 4000,
            },
            {
                "Date": "2026-01-10", "CampaignId": 1, "Gender": "male", "Age": "25-34",
                "Conversions_111_last": "--",
            },
        ],
        ("goals_device", "campaign"): [
            {
                "Date": "2026-01-10", "CampaignId": 1, "Device": "smartphone", "MobilePlatform": "ios",
                "Conversions_111_last": 1, "Revenue_111_last": 1000,
            },
        ],
    }
    return fake


@pytest.fixture()
def account(db_session):
    connection = make_connection(db_session)
    return make_ad_account(db_session, connection)


# --- структура -------------------------------------------------------------


def test_sync_structure_loads_hierarchy_and_is_idempotent(db_session, account):
    fake = build_fake_client()
    connector = DirectConnector(fake)

    result = connector.sync_structure(db_session, account)
    assert (result.campaigns, result.groups, result.ads) == (2, 2, 3)

    campaigns = db_session.execute(select(Campaign).order_by(Campaign.external_id)).scalars().all()
    assert [(c.external_id, c.name, c.campaign_type, c.state, c.status) for c in campaigns] == [
        ("1", "Весенняя кампания", "TEXT_CAMPAIGN", "ON", "ACCEPTED"),
        ("2", "Летняя кампания", "UNIFIED_CAMPAIGN", "SUSPENDED", "MODERATION"),
    ]
    assert campaigns[0].start_date == date(2026, 1, 1)

    groups = db_session.execute(select(AdGroup).order_by(AdGroup.external_id)).scalars().all()
    assert [(g.external_id, g.name, g.campaign.external_id) for g in groups] == [
        ("11", "Группа 1", "1"),
        ("12", "Группа 2", "2"),
    ]
    ads = db_session.execute(select(Ad).order_by(Ad.external_id)).scalars().all()
    assert [(a.external_id, a.name, a.group.external_id) for a in ads] == [
        ("111", "Заголовок 1 — Заголовок 2", "11"),
        ("112", "Только заголовок", "11"),
        ("113", "Приложение", "12"),
    ]

    # Повторная загрузка не создаёт дублей и обновляет изменившиеся поля.
    fake.campaigns_data[0]["Name"] = "Весенняя кампания (переименована)"
    fake.campaigns_data[0]["Status"] = "REJECTED"
    fake.ads_data = fake.ads_data[:2]
    result2 = connector.sync_structure(db_session, account)
    assert (result2.campaigns, result2.groups, result2.ads) == (2, 2, 2)
    assert db_session.execute(select(func.count(Campaign.id))).scalar_one() == 2
    assert db_session.execute(select(func.count(AdGroup.id))).scalar_one() == 2
    db_session.expire_all()
    campaign1 = db_session.execute(select(Campaign).where(Campaign.external_id == "1")).scalar_one()
    assert campaign1.name == "Весенняя кампания (переименована)"
    assert campaign1.status == "REJECTED"


# --- статистика по дням ----------------------------------------------------


def test_sync_daily_stats_all_levels_and_slices(db_session, account):
    fake = build_fake_client()
    connector = DirectConnector(fake)
    connector.sync_structure(db_session, account)

    written = connector.sync_daily_stats(db_session, account, "2026-01-10", "2026-01-11")
    # 15 отчётов: 3 уровня × (база + 4 среза).
    assert len(fake.report_calls) == 15
    assert all(call["SelectionCriteria"]["DateFrom"] == "2026-01-10" for call in fake.report_calls)
    assert all(call["SelectionCriteria"]["DateTo"] == "2026-01-11" for call in fake.report_calls)

    rows = db_session.execute(select(DirectStatDaily)).scalars().all()
    assert written == len(rows) > 0
    by_key = {
        (r.level, r.campaign_ext, r.group_ext, r.ad_ext, r.stat_date, r.gender, r.age, r.income_grade,
         r.device_type, r.mobile_platform, r.geo_region): r
        for r in rows
    }

    # База: кампании (нулевая строка 11.01 по кампании 2 отброшена).
    camp = by_key[("campaign", "1", "", "", date(2026, 1, 10), "", "", "", "", "", "")]
    assert (camp.impressions, camp.clicks, camp.cost) == (1000, 50, 1234.5)
    assert camp.campaign_name == "Весенняя кампания"
    assert by_key[("campaign", "1", "", "", date(2026, 1, 11), "", "", "", "", "", "")].cost == 600.25
    assert ("campaign", "2", "", "", date(2026, 1, 11), "", "", "", "", "", "") not in by_key

    # Группы.
    group = by_key[("group", "1", "11", "", date(2026, 1, 10), "", "", "", "", "", "")]
    assert (group.campaign_name, group.group_name, group.impressions) == ("Весенняя", "Группа 1", 800)
    group2 = by_key[("group", "1", "11", "", date(2026, 1, 11), "", "", "", "", "", "")]
    assert group2.group_name == "Группа 1"  # имя подтянуто из структуры

    # Объявления (имя из структуры).
    ad = by_key[("ad", "1", "11", "111", date(2026, 1, 10), "", "", "", "", "", "")]
    assert (ad.ad_name, ad.impressions, ad.clicks, ad.cost) == ("Заголовок 1 — Заголовок 2", 600, 30, 800)
    ad112 = by_key[("ad", "1", "11", "112", date(2026, 1, 11), "", "", "", "", "", "")]
    assert ad112.ad_name == "Только заголовок"

    # Соцдем: срез + схлопывание дублей (две строки male/25-34 просуммированы).
    demo = by_key[("campaign", "1", "", "", date(2026, 1, 10), "Мужчины", "25–34", "", "", "", "")]
    assert (demo.impressions, demo.clicks, demo.cost) == (450, 22, 560)
    female = by_key[("campaign", "1", "", "", date(2026, 1, 10), "Женщины", "55+", "", "", "", "")]
    assert female.impressions == 300
    unknown = by_key[("campaign", "1", "", "", date(2026, 1, 10), "Не определено", "Не определено", "", "", "", "")]
    assert unknown.impressions == 100

    # Платёжеспособность.
    for label, expected in [("Топ 1%", 100), ("2–5%", 150), ("6–10%", 120), ("Остальные", 330)]:
        row = by_key[("campaign", "1", "", "", date(2026, 1, 10), "", "", label, "", "", "")]
        assert row.impressions == expected

    # Устройства.
    desktop = by_key[("campaign", "1", "", "", date(2026, 1, 10), "", "", "", "Компьютеры", "", "")]
    assert desktop.impressions == 500
    mobile_android = by_key[("campaign", "1", "", "", date(2026, 1, 10), "", "", "", "Смартфоны", "Android", "")]
    assert (mobile_android.impressions, mobile_android.cost) == (300, 300)
    mobile_ios = by_key[("campaign", "1", "", "", date(2026, 1, 10), "", "", "", "Смартфоны", "iOS", "")]
    assert mobile_ios.impressions == 200
    tablet = by_key[("campaign", "1", "", "", date(2026, 1, 10), "", "", "", "Планшеты", "iOS", "")]
    assert tablet.impressions == 100

    # Гео.
    moscow = by_key[("campaign", "1", "", "", date(2026, 1, 10), "", "", "", "", "", "Москва")]
    assert (moscow.impressions, moscow.cost) == (600, 700)
    assert by_key[("campaign", "1", "", "", date(2026, 1, 10), "", "", "", "", "", "Санкт-Петербург")].impressions == 400

    # Срезы на уровне объявления и группы.
    ad_demo = by_key[("ad", "1", "11", "111", date(2026, 1, 10), "Женщины", "18–24", "", "", "", "")]
    assert (ad_demo.impressions, ad_demo.ad_name) == (150, "Заголовок 1 — Заголовок 2")
    group_device = by_key[("group", "1", "11", "", date(2026, 1, 10), "", "", "", "Смартфоны", "Android", "")]
    assert group_device.impressions == 90

    # Повторный запуск идемпотентен.
    rows_before = len(rows)
    written_again = connector.sync_daily_stats(db_session, account, "2026-01-10", "2026-01-11")
    assert written_again == written
    assert db_session.execute(select(func.count(DirectStatDaily.id))).scalar_one() == rows_before


def test_sync_daily_stats_replace_on_retrospective_changes(db_session, account):
    fake = build_fake_client()
    connector = DirectConnector(fake)
    connector.sync_structure(db_session, account)
    connector.sync_daily_stats(db_session, account, "2026-01-10", "2026-01-11")
    total_before = db_session.execute(select(func.count(DirectStatDaily.id))).scalar_one()

    # Ретроспектива: расход вырос, одна строка исчезла из отчёта.
    fake.report_fixtures[("base", "campaign")] = [
        {"Date": "2026-01-10", "CampaignId": 1, "CampaignName": "Весенняя кампания", "Impressions": 1100, "Clicks": 55, "Cost": "2000"},
    ]
    connector.sync_daily_stats(db_session, account, "2026-01-10", "2026-01-11")
    db_session.expire_all()
    base_rows = db_session.execute(
        select(DirectStatDaily).where(
            DirectStatDaily.level == "campaign",
            DirectStatDaily.stat_date == date(2026, 1, 10),
            DirectStatDaily.gender == "",
            DirectStatDaily.age == "",
            DirectStatDaily.income_grade == "",
            DirectStatDaily.device_type == "",
            DirectStatDaily.geo_region == "",
        )
    ).scalars().all()
    # Осталась только обновлённая кампания 1 (кампания 2 и 11.01 удалены).
    assert len(base_rows) == 1
    assert (base_rows[0].campaign_ext, base_rows[0].impressions, base_rows[0].clicks, base_rows[0].cost) == ("1", 1100, 55, 2000.0)
    total_after = db_session.execute(select(func.count(DirectStatDaily.id))).scalar_one()
    assert total_after < total_before

    # Повторный upsert без замены (replace=False) обновляет строку, но не плодит дубли.
    written = connector.sync_daily_stats(
        db_session, account, "2026-01-10", "2026-01-10", levels=["campaign"],
        include_slices=False, replace=False,
    )
    assert written == 1
    base_scope_count = db_session.execute(
        select(func.count(DirectStatDaily.id)).where(
            DirectStatDaily.account_id == account.id,
            DirectStatDaily.level == "campaign",
            DirectStatDaily.stat_date == date(2026, 1, 10),
            DirectStatDaily.gender == "", DirectStatDaily.age == "", DirectStatDaily.income_grade == "",
            DirectStatDaily.device_type == "", DirectStatDaily.mobile_platform == "",
            DirectStatDaily.geo_region == "",
        )
    ).scalar_one()
    assert base_scope_count == 1


def test_sync_daily_stats_invalid_period_and_levels(db_session, account):
    connector = DirectConnector(build_fake_client())
    with pytest.raises(ValueError, match="больше даты окончания"):
        connector.sync_daily_stats(db_session, account, "2026-01-11", "2026-01-10")
    with pytest.raises(ValueError, match="допустимые уровни"):
        connector.sync_daily_stats(db_session, account, "2026-01-10", "2026-01-11", levels=["bad"])


# --- конверсии по целям и моделям -------------------------------------------


GOALS = {"111": "Заявка", "222": "Покупка"}


def test_goal_metric_field_parsing_and_model_normalization():
    assert parse_goal_metric_field("Conversions_111_last") == ("Conversions", "111", "last")
    assert parse_goal_metric_field("Revenue_goal-42_cross_device_last_significant") == (
        "Revenue", "goal-42", "cross_device_last_significant"
    )
    assert parse_goal_metric_field("GoalsRoi_222_automatic") == ("GoalsRoi", "222", "automatic")
    assert parse_goal_metric_field("CostPerConversion_111_cross_device_first") == (
        "CostPerConversion", "111", "cross_device_first"
    )
    # Старые названия моделей приводятся к актуальным аналогам.
    assert parse_goal_metric_field("Conversions_111_first") == ("Conversions", "111", "cross_device_first")
    assert parse_goal_metric_field("Conversions_111_lastsign") == (
        "Conversions", "111", "cross_device_last_significant"
    )
    assert parse_goal_metric_field("Conversions_111_lastclick") == ("Conversions", "111", "last")
    assert parse_goal_metric_field("Impressions_111_last") is None
    assert parse_goal_metric_field("Conversions_111_unknownmodel") is None

    assert normalize_attribution_model("last") == "last"
    assert normalize_attribution_model("First") == "cross_device_first"
    assert normalize_attribution_model("lastsign") == "cross_device_last_significant"
    assert normalize_attribution_model("auto") == "automatic"
    assert normalize_attribution_model("???") is None


def test_sync_goal_stats_all_models_and_slices(db_session, account):
    fake = build_fake_client()
    connector = DirectConnector(fake, goal_names=GOALS)
    connector.sync_structure(db_session, account)

    written = connector.sync_goal_stats(db_session, account, "2026-01-10", "2026-01-11", GOALS)
    rows = db_session.execute(select(DirectGoalStat)).scalars().all()
    assert written == len(rows) == 16

    # Каждая модель атрибуции запрошена в отчётах.
    goal_fields: set[str] = set()
    for call in fake.report_calls:
        goal_fields.update(call["FieldNames"])
    for model in ATTRIBUTION_MODELS:
        assert f"Conversions_111_{model}" in goal_fields
    for prefix in ("Conversions", "ConversionRate", "CostPerConversion", "Revenue", "GoalsRoi"):
        assert f"{prefix}_111_last" in goal_fields

    def find(campaign_ext, stat_date, goal_key, model, *, gender="", age="", device=""):
        return next(
            r for r in rows
            if r.campaign_ext == campaign_ext and r.stat_date == stat_date
            and r.goal_key == goal_key and r.attribution_model == model
            and r.gender == gender and r.age == age and r.device_type == device
        )

    # База: цель 111, модель last.
    last = find("1", date(2026, 1, 10), "111", "last")
    assert (last.campaign_name, last.goal_name) == ("Весенняя кампания", "Заявка")
    assert (last.conversions, last.conversion_rate, last.cost_per_conversion) == (5.0, 10.5, 246.9)
    assert (last.revenue, last.roi) == (15000.0, 1215.0)
    assert all(getattr(last, col) == "" for col in ("gender", "age", "income_grade", "device_type", "geo_region"))

    # Остальные модели/цели.
    cdls = find("1", date(2026, 1, 10), "111", "cross_device_last_significant")
    assert (cdls.conversions, cdls.revenue, cdls.roi) == (4.0, 12000.0, 970.0)
    cdf = find("1", date(2026, 1, 10), "111", "cross_device_first")
    assert cdf.conversions == 3.0 and cdf.conversion_rate is None  # "--" → None
    auto = find("1", date(2026, 1, 10), "111", "automatic")
    assert (auto.conversions, auto.revenue) == (6.0, 18000.0)

    # Неценная цель: revenue/roi = "--" → 0.0 / None.
    goal222 = find("1", date(2026, 1, 10), "222", "last")
    assert (goal222.goal_name, goal222.conversions, goal222.conversion_rate) == ("Покупка", 2.0, 4.0)
    assert (goal222.revenue, goal222.roi, goal222.cost_per_conversion) == (0.0, None, 600.0)
    # Цель 222 / cross_device_first — все значения "--" → строка не создана.
    assert not any(r.goal_key == "222" and r.attribution_model == "cross_device_first" for r in rows)

    # Вторая кампания/дата.
    c2_cdf = find("2", date(2026, 1, 11), "111", "cross_device_first")
    assert (c2_cdf.campaign_name, c2_cdf.conversions, c2_cdf.revenue, c2_cdf.conversion_rate) == ("Летняя кампания", 2.0, 5000.0, 5.5)
    c2_last = find("2", date(2026, 1, 11), "222", "last")
    assert (c2_last.conversions, c2_last.cost_per_conversion) == (3.0, 100.5)
    # Строка с нулевыми конверсиями и выручкой "--" отброшена.
    assert not any(r.stat_date == date(2026, 1, 11) and r.campaign_ext == "1" for r in rows)

    # Срезы: соцдем.
    demo_male = find("1", date(2026, 1, 10), "111", "last", gender="Мужчины", age="25–34")
    assert (demo_male.conversions, demo_male.conversion_rate, demo_male.revenue) == (3.0, 7.5, 9000.0)
    demo_female = find("1", date(2026, 1, 10), "111", "cross_device_first", gender="Женщины", age="35–44")
    assert demo_female.conversions == 2.0 and demo_female.revenue == 4000.0
    # Срезы: устройства.
    device_row = find("1", date(2026, 1, 10), "111", "last", device="Смартфоны")
    assert (device_row.conversions, device_row.revenue) == (1.0, 1000.0)
    assert device_row.mobile_platform == "iOS"

    # Повторный запуск не создаёт дублей и даёт тот же результат.
    written_again = connector.sync_goal_stats(db_session, account, "2026-01-10", "2026-01-11", GOALS)
    assert written_again == 16
    assert db_session.execute(select(func.count(DirectGoalStat.id))).scalar_one() == 16


def test_sync_goal_stats_replaces_period_and_respects_models_filter(db_session, account):
    fake = build_fake_client()
    connector = DirectConnector(fake, goal_names=GOALS)
    connector.sync_structure(db_session, account)
    connector.sync_goal_stats(db_session, account, "2026-01-10", "2026-01-11", GOALS)
    assert db_session.execute(select(func.count(DirectGoalStat.id))).scalar_one() == 16

    # Изменяем только last-метрики в фикстуре и пересинхронизируем только модель last.
    base_rows = fake.report_fixtures[("goals", "campaign")]
    base_rows[0]["Conversions_111_last"] = 7
    base_rows[0]["Revenue_111_last"] = 21000
    written = connector.sync_goal_stats(
        db_session, account, "2026-01-10", "2026-01-11", GOALS, models=["last"],
    )
    db_session.expire_all()
    rows = db_session.execute(select(DirectGoalStat)).scalars().all()
    # Строки других моделей не тронуты, last-строки заменены.
    last_rows = [r for r in rows if r.attribution_model == "last"]
    other_rows = [r for r in rows if r.attribution_model != "last"]
    assert written == len(last_rows) == 6  # 111 last (база, соцдем, устройство) + 222 last (база, соцдем) + 222 last кампания 2
    assert len(other_rows) == 10
    updated = next(
        r for r in last_rows
        if r.campaign_ext == "1" and r.stat_date == date(2026, 1, 10) and r.goal_key == "111"
        and r.gender == "" and r.device_type == ""
    )
    assert (updated.conversions, updated.revenue) == (7.0, 21000.0)
    # Старая last-строка кампании 2 (дата 11.01) удалена, т.к. в новой фикстуре её нет.
    base_rows.pop()
    fake.report_fixtures[("goals", "campaign")] = [base_rows[0]]
    connector.sync_goal_stats(db_session, account, "2026-01-10", "2026-01-11", GOALS, models=["last"])
    db_session.expire_all()
    remaining_last = db_session.execute(
        select(DirectGoalStat).where(DirectGoalStat.attribution_model == "last")
    ).scalars().all()
    assert all(r.campaign_ext == "1" and r.stat_date == date(2026, 1, 10) for r in remaining_last)
    # Остальные модели остались нетронутыми.
    assert db_session.execute(
        select(func.count(DirectGoalStat.id)).where(DirectGoalStat.attribution_model != "last")
    ).scalar_one() == 10


def test_sync_goal_stats_falls_back_when_revenue_fields_rejected(db_session, account):
    fake = build_fake_client()
    fake.raise_on_prefixes = ("Revenue_", "GoalsRoi_")
    connector = DirectConnector(fake, goal_names=GOALS)
    connector.sync_structure(db_session, account)
    written = connector.sync_goal_stats(db_session, account, "2026-01-10", "2026-01-11", GOALS)
    assert written == 16
    rows = db_session.execute(select(DirectGoalStat)).scalars().all()
    assert all(r.revenue == 0.0 for r in rows)
    assert all(r.roi is None for r in rows)
    last = next(
        r for r in rows
        if r.campaign_ext == "1" and r.goal_key == "111" and r.attribution_model == "last"
        and r.gender == "" and r.device_type == ""
    )
    assert last.conversions == 5.0
    # В отчётах без Revenue/GoalsRoi нет.
    reduced_calls = [
        call for call in fake.report_calls
        if not any(f.startswith(("Revenue_", "GoalsRoi_")) for f in call["FieldNames"])
    ]
    assert reduced_calls, "должен был уйти повторный запрос без полей выручки"
    # Успешные вызовы также есть.
    assert all("Revenue_" not in " ".join(call["FieldNames"]) for call in reduced_calls)


def test_sync_period_and_sync_account_end_to_end(db_session, account):
    fake = build_fake_client()
    connector = DirectConnector(fake, goal_names=GOALS)

    summary = connector.sync_account(
        db_session, account, "2026-01-10", "2026-01-11", goals=GOALS, models=None,
    )
    assert (summary.period_start, summary.period_end) == (date(2026, 1, 10), date(2026, 1, 11))
    assert (summary.campaigns, summary.groups, summary.ads) == (2, 2, 3)
    assert summary.daily_rows == db_session.execute(select(func.count(DirectStatDaily.id))).scalar_one()
    assert summary.goal_rows == db_session.execute(select(func.count(DirectGoalStat.id))).scalar_one() == 16
    assert summary.goals == 2
    assert account.last_synced_at is not None

    counts = (
        db_session.execute(select(func.count(Campaign.id))).scalar_one(),
        db_session.execute(select(func.count(AdGroup.id))).scalar_one(),
        db_session.execute(select(func.count(Ad.id))).scalar_one(),
        db_session.execute(select(func.count(DirectStatDaily.id))).scalar_one(),
        db_session.execute(select(func.count(DirectGoalStat.id))).scalar_one(),
    )
    # Повторный полный прогон не меняет количество строк.
    connector.sync_account(db_session, account, "2026-01-10", "2026-01-11", goals=GOALS)
    db_session.expire_all()
    counts_after = (
        db_session.execute(select(func.count(Campaign.id))).scalar_one(),
        db_session.execute(select(func.count(AdGroup.id))).scalar_one(),
        db_session.execute(select(func.count(Ad.id))).scalar_one(),
        db_session.execute(select(func.count(DirectStatDaily.id))).scalar_one(),
        db_session.execute(select(func.count(DirectGoalStat.id)).where(DirectGoalStat.attribution_model.in_(list(ATTRIBUTION_MODELS)))).scalar_one(),
    )
    assert counts == counts_after

    # sync_period без целей не трогает конверсии.
    fake.report_calls.clear()
    summary2 = connector.sync_period(db_session, account, "2026-01-10", "2026-01-10", include_slices=False)
    assert summary2.goals == 0 and summary2.goal_rows == 0
    assert all("Conversions_" not in " ".join(call["FieldNames"]) for call in fake.report_calls)


def test_direct_connector_auto_client_and_auto_goals(db_session):
    """Режим без явного клиента: токен из Connection, цели — из привязанного счётчика."""
    from datetime import timedelta

    from conftest_connectors import make_counter

    from app.config import Settings
    from app.models import MetricaGoal
    from app.services.token_crypto import encrypt_token
    from app.timeutil import naive_utcnow

    connection = make_connection(db_session, provider="direct", yandex_login="auto-login")
    connection.access_token_enc = encrypt_token("auto-direct-token")
    connection.expires_at = naive_utcnow() + timedelta(hours=1)
    db_session.commit()
    auto_account = make_ad_account(db_session, connection)

    metrica_connection = make_connection(db_session, provider="metrica", yandex_login="auto-metrica")
    counter = make_counter(db_session, metrica_connection, external_id="42", linked_ad_account_id=auto_account.id)
    db_session.add_all(
        [
            MetricaGoal(counter_id=counter.id, account_id=auto_account.id, external_id="111", name="Заявка", is_target=True, is_revenue=False),
            MetricaGoal(counter_id=counter.id, account_id=auto_account.id, external_id="222", name="Ретаргетинг", is_target=False, is_revenue=False),
            MetricaGoal(counter_id=counter.id, account_id=auto_account.id, external_id="333", name="Удалённая", is_target=True, is_revenue=False, status="deleted"),
        ]
    )
    db_session.commit()

    seen_auth: list[str | None] = []
    requested_conversion_fields: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_auth.append(request.headers.get("Authorization"))
        if request.url.host != "api.direct.yandex.com":
            return httpx.Response(404, json={"message": "not found"})
        path = request.url.path
        if path.endswith("/campaigns"):
            return httpx.Response(
                200,
                json={"result": {"Campaigns": [{"Id": 1, "Name": "Кампания", "Type": "TEXT_CAMPAIGN", "State": "ON", "Status": "ACCEPTED"}]}},
            )
        if path.endswith("/adgroups"):
            return httpx.Response(200, json={"result": {"AdGroups": [{"Id": 11, "CampaignId": 1, "Name": "Группа"}]}})
        if path.endswith("/ads"):
            return httpx.Response(
                200,
                json={"result": {"Ads": [{"Id": 111, "CampaignId": 1, "AdGroupId": 11, "TextAd": {"Title": "Объявление"}}]}},
            )
        if path.endswith("/reports"):
            body = json.loads(request.content.decode())
            fields = list(body["params"]["FieldNames"])
            requested_conversion_fields.extend(f for f in fields if f.startswith("Conversions_"))
            values: list[str] = []
            for field in fields:
                if field == "Date":
                    values.append("2026-01-10")
                elif field == "CampaignId":
                    values.append("1")
                elif field == "CampaignName":
                    values.append("Кампания")
                elif field == "AdGroupId":
                    values.append("11")
                elif field == "AdGroupName":
                    values.append("Группа")
                elif field == "AdId":
                    values.append("111")
                elif field == "Impressions":
                    values.append("100")
                elif field == "Clicks":
                    values.append("5")
                elif field == "Cost":
                    values.append("50.5")
                elif field.startswith("Conversions_"):
                    values.append("2")
                elif field.startswith("ConversionRate_"):
                    values.append("4")
                elif field.startswith("CostPerConversion_"):
                    values.append("25.25")
                elif field.startswith("Revenue_"):
                    values.append("1000")
                elif field.startswith("GoalsRoi_"):
                    values.append("1980")
                elif field == "Gender":
                    values.append("male")
                elif field == "Age":
                    values.append("25-34")
                elif field == "IncomeGrade":
                    values.append("TOP_1_PERCENT")
                elif field == "Device":
                    values.append("smartphone")
                elif field == "MobilePlatform":
                    values.append("android")
                elif field == "LocationOfPresenceName":
                    values.append("Москва")
                else:
                    values.append("")
            return httpx.Response(200, text="\t".join(fields) + "\n" + "\t".join(values) + "\n")
        return httpx.Response(404, json={"message": "not found"})

    connector = DirectConnector(
        transport=httpx.MockTransport(handler),
        settings=Settings(yandex_api_max_retries=0, yandex_api_backoff_seconds=0),
        sleep=lambda _: None,
    )
    summary = connector.sync_account(db_session, auto_account, "2026-01-10", "2026-01-10")
    assert (summary.campaigns, summary.groups, summary.ads) == (1, 1, 1)
    # Только активная целевая цель 111 (ретаргетинг 222 и удалённая 333 не берутся).
    assert summary.goals == 1
    assert summary.goal_rows == 20  # 4 модели × 5 областей (база + 3 среза + кампании) × 1 цель
    assert summary.daily_rows > 0
    assert seen_auth and all(value == "Bearer auto-direct-token" for value in seen_auth)

    db_session.expire_all()
    goal_rows = db_session.execute(select(DirectGoalStat)).scalars().all()
    assert len(goal_rows) == 20
    assert {r.goal_key for r in goal_rows} == {"111"}
    assert {r.goal_name for r in goal_rows} == {"Заявка"}
    assert {r.attribution_model for r in goal_rows} == set(ATTRIBUTION_MODELS)
    # В отчётах запрашивалась только цель 111 (ретаргетинг 222 и удалённая 333 — нет).
    assert requested_conversion_fields
    assert all("_111_" in field for field in requested_conversion_fields)
    assert any(field == "Conversions_111_last" for field in requested_conversion_fields)


def test_build_report_definition_and_empty_goals(db_session, account):
    definition = build_report_definition(
        report_name="r" * 300,
        start=date(2026, 1, 10),
        end=date(2026, 1, 11),
        field_names=["Date", "Impressions"],
    )
    assert len(definition["ReportName"]) == 255
    assert definition["SelectionCriteria"] == {"DateFrom": "2026-01-10", "DateTo": "2026-01-11"}
    assert definition["DateRangeType"] == "CUSTOM_DATE"
    assert definition["Format"] == "TSV"

    connector = DirectConnector(build_fake_client())
    assert connector.sync_goal_stats(db_session, account, "2026-01-10", "2026-01-11", []) == 0
    with pytest.raises(ValueError, match="Неизвестная модель атрибуции"):
        connector.sync_goal_stats(db_session, account, "2026-01-10", "2026-01-11", GOALS, models=["bad"])
