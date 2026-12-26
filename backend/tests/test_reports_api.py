"""Reports API tests: dashboard (T-012), campaigns (T-013), slices (T-014)."""

from __future__ import annotations

import csv
import io
from datetime import timedelta

from sqlalchemy import select

from app.db import get_session_factory
from app.models import AdAccount, MartCampaignDaily, MartSliceDaily
from app.timeutil import today_msk

BASE_METRICS = ("impressions", "clicks", "ctr", "cpc", "cost", "visits", "bounce_rate", "depth", "avg_visit_duration")
CONVERSION_METRICS = ("goal_visitors", "goal_visits", "cr", "cpa", "revenue", "roas")


def test_dashboard_default_period_bases_and_kpis(client, user_headers):
    response = client.get("/api/dashboard", headers=user_headers)
    assert response.status_code == 200
    data = response.json()
    today = today_msk()
    assert data["period"]["preset"] == "week"
    assert [b["key"] for b in data["bases"]] == ["previous_week", "previous_month_avg"]
    assert len(data["kpis"]) == 8
    assert len(data["charts"]) == 6
    for kpi in data["kpis"]:
        assert kpi["current"] is not None
        assert len(kpi["bases"]) == 2
        for base in kpi["bases"]:
            assert {"key", "base_value", "change_abs", "change_pct", "direction", "significant"} <= set(base)
    for chart in data["charts"]:
        assert len(chart["series"]) == data["period"]["days"]
        assert len(chart["base_series"]) == data["period"]["days"]
    # Conversion metrics are computed for the default attribution model.
    assert data["model"] == "last"
    # Default period excludes today.
    assert data["period"]["end"] < today.isoformat()

    # Values match the mart directly.
    session = get_session_factory()()
    try:
        account = session.scalars(select(AdAccount)).first()
        from datetime import date

        expected_cost = sum(
            float(r.cost)
            for r in session.scalars(
                select(MartCampaignDaily).where(
                    MartCampaignDaily.account_id == account.id,
                    MartCampaignDaily.stat_date >= date.fromisoformat(data["period"]["start"]),
                    MartCampaignDaily.stat_date <= date.fromisoformat(data["period"]["end"]),
                    MartCampaignDaily.attribution_model == "last",
                )
            )
        )
        cost_kpi = next(k for k in data["kpis"] if k["key"] == "cost")
        assert abs(cost_kpi["current"] - expected_cost) < 0.01
    finally:
        session.close()


def test_dashboard_filters_and_validation(client, user_headers):
    today = today_msk()
    end = today - timedelta(days=1)
    start = today - timedelta(days=20)
    response = client.get(
        f"/api/dashboard?period=custom&date_from={start.isoformat()}&date_to={end.isoformat()}&base=previous_week&model=automatic",
        headers=user_headers,
    )
    assert response.status_code == 200
    data = response.json()
    assert data["period"]["start"] == start.isoformat()
    assert data["period"]["end"] == end.isoformat()
    assert data["period"]["days"] == 20
    assert [b["key"] for b in data["bases"]] == ["previous_week"]
    assert data["model"] == "automatic"
    assert len(data["charts"][0]["series"]) == 20
    # Automatic model changes conversions vs last.
    last = client.get(
        f"/api/dashboard?period=custom&date_from={start.isoformat()}&date_to={end.isoformat()}&base=previous_week&model=last",
        headers=user_headers,
    ).json()
    last_goal = next(k for k in last["kpis"] if k["key"] == "goal_visitors")["current"]
    auto_goal = next(k for k in data["kpis"] if k["key"] == "goal_visitors")["current"]
    assert auto_goal > last_goal
    last_cost = next(k for k in last["kpis"] if k["key"] == "cost")["current"]
    auto_cost = next(k for k in data["kpis"] if k["key"] == "cost")["current"]
    assert abs(last_cost - auto_cost) < 1e-6

    # Custom base.
    base_start = today - timedelta(days=50)
    base_end = today - timedelta(days=31)
    custom_base = client.get(
        f"/api/dashboard?period=custom&date_from={start.isoformat()}&date_to={end.isoformat()}"
        f"&base=custom&base_from={base_start.isoformat()}&base_to={base_end.isoformat()}",
        headers=user_headers,
    )
    assert custom_base.status_code == 200
    assert custom_base.json()["bases"][0]["key"] == "custom"

    # Errors.
    assert client.get("/api/dashboard?model=unknown", headers=user_headers).status_code == 422
    assert client.get(f"/api/dashboard?period=custom&date_from={start.isoformat()}&date_to={today.isoformat()}", headers=user_headers).status_code == 422
    assert client.get("/api/dashboard?account_id=99999", headers=user_headers).status_code == 404


def _parse_csv(content: bytes) -> list[list[str]]:
    text = content.decode("utf-8-sig")
    return list(csv.reader(io.StringIO(text), delimiter=";"))


def test_campaign_report_sort_pagination_search_and_csv(client, user_headers):
    data = client.get("/api/reports/campaigns?page_size=10", headers=user_headers).json()
    assert data["pagination"]["total"] == 4
    assert data["pagination"]["page_size"] == 10
    costs = [row["values"]["cost"] for row in data["rows"]]
    assert costs == sorted(costs, reverse=True)
    assert all(len(row["bases"]) == 2 for row in data["rows"])
    first = data["rows"][0]

    # Pagination.
    page1 = client.get("/api/reports/campaigns?page_size=2&page=1", headers=user_headers).json()
    page2 = client.get("/api/reports/campaigns?page_size=2&page=2", headers=user_headers).json()
    assert page1["pagination"]["total_pages"] == 2
    assert len(page1["rows"]) == 2 and len(page2["rows"]) == 2
    ids1 = {r["campaign_ext"] for r in page1["rows"]}
    ids2 = {r["campaign_ext"] for r in page2["rows"]}
    assert ids1.isdisjoint(ids2)

    # Sorting ascending by name.
    by_name = client.get("/api/reports/campaigns?sort=campaign_name&order=asc", headers=user_headers).json()
    names = [r["campaign_name"] for r in by_name["rows"]]
    assert names == sorted(names)

    # Search.
    search = client.get("/api/reports/campaigns?search=РСЯ", headers=user_headers).json()
    assert search["pagination"]["total"] == 1
    assert "РСЯ" in search["rows"][0]["campaign_name"]

    # CSV corresponds to the on-screen values.
    csv_response = client.get("/api/reports/campaigns/export.csv", headers=user_headers)
    assert csv_response.status_code == 200
    assert csv_response.headers["content-type"].startswith("text/csv")
    rows = _parse_csv(csv_response.content)
    header = rows[0]
    assert header[:5] == ["Уровень", "Кампания", "Группа объявлений", "Объявление", "Модель атрибуции"]
    levels = [r[0] for r in rows[1:]]
    assert levels.count("Кампания") == 4
    assert levels.count("Группа") == 8
    assert levels.count("Объявление") == 16
    cost_idx = header.index("Расход")
    csv_campaign_row = next(r for r in rows[1:] if r[0] == "Кампания" and r[1] == first["campaign_name"])
    assert abs(float(csv_campaign_row[cost_idx].replace(",", ".")) - first["values"]["cost"]) <= 1.0

    # Detail endpoint: groups and ads.
    detail = client.get("/api/reports/campaigns/101/detail", headers=user_headers)
    assert detail.status_code == 200
    detail_data = detail.json()
    assert len(detail_data["groups"]) == 2
    assert all(len(g["ads"]) == 2 for g in detail_data["groups"])
    assert detail_data["groups"][0]["values"]["cost"] > 0
    assert detail_data["groups"][0]["ads"][0]["values"]["clicks"] > 0
    assert "Директа" in detail_data["note"]
    assert client.get("/api/reports/campaigns/unknown/detail", headers=user_headers).status_code == 404

    # Custom period + base for report.
    today = today_msk()
    custom = client.get(
        f"/api/reports/campaigns?period=custom&date_from={(today - timedelta(days=30)).isoformat()}"
        f"&date_to={(today - timedelta(days=1)).isoformat()}&base=previous_equal",
        headers=user_headers,
    ).json()
    assert custom["period"]["days"] == 30
    assert [b["key"] for b in custom["bases"]] == ["previous_equal"]


def test_attribution_model_switch_changes_only_conversion_metrics(client, user_headers):
    last = client.get("/api/reports/campaigns?model=last&page_size=10", headers=user_headers).json()
    auto = client.get("/api/reports/campaigns?model=automatic&page_size=10", headers=user_headers).json()
    auto2 = client.get("/api/reports/campaigns?model=cross_device_last_significant&page_size=10", headers=user_headers).json()
    last_by = {r["campaign_ext"]: r for r in last["rows"]}
    auto_by = {r["campaign_ext"]: r for r in auto["rows"]}
    auto2_by = {r["campaign_ext"]: r for r in auto2["rows"]}
    changed = False
    for camp, row in last_by.items():
        for key in BASE_METRICS:
            assert row["values"][key] == auto_by[camp]["values"][key]
            assert row["values"][key] == auto2_by[camp]["values"][key]
        if row["values"]["goal_visits"] != auto_by[camp]["values"]["goal_visits"]:
            changed = True
        # Base deltas for non-conversion metrics are identical across models.
        for b_last, b_auto in zip(row["bases"], auto_by[camp]["bases"], strict=False):
            for key in BASE_METRICS:
                assert b_last["deltas"][key]["change_pct"] == b_auto["deltas"][key]["change_pct"]
    assert changed, "conversion metrics must depend on the attribution model"
    assert last["model_label"] == "Последний переход"
    assert auto["model_label"] == "Автоматическая атрибуция"
    assert client.get("/api/reports/campaigns?model=bad", headers=user_headers).status_code == 422


def test_slice_reports_all_groups_income_and_limits(client, user_headers):
    today = today_msk()
    period_q = (
        f"period=custom&date_from={(today - timedelta(days=10)).isoformat()}"
        f"&date_to={(today - timedelta(days=1)).isoformat()}"
    )
    for slices in ("social", "device", "geo"):
        data = client.get(f"/api/reports/slices?slices={slices}&{period_q}", headers=user_headers).json()
        assert data["metric_scope"] == "full"
        assert data["rows"], slices
        assert data["note"] is None
        assert "visits" in data["metric_keys"] and "goal_visitors" in data["metric_keys"]
        # Slice totals should sum to the account total for additive metrics.
        total_cost = sum(r["values"]["cost"] for r in data["rows"])
        dash_cost = next(k for k in client.get(f"/api/dashboard?{period_q}", headers=user_headers).json()["kpis"] if k["key"] == "cost")["current"]
        assert abs(total_cost - dash_cost) / max(dash_cost, 1) < 0.01

    # Income grade: Direct-only metrics with explanation.
    income = client.get(f"/api/reports/slices?slices=income&{period_q}&model=automatic", headers=user_headers).json()
    assert income["metric_scope"] == "direct"
    assert income["metric_keys"] == ["impressions", "clicks", "ctr", "cpc", "cost", "goal_visits", "cpa"]
    assert income["metrics_meta"]["goal_visits"]["label"] == "Конверсии по Директу"
    assert "только в данных Директа" in income["note"]
    assert "Метрики" in income["note"]
    assert income["rows"]
    row = income["rows"][0]
    assert "visits" not in row["values"] and "goal_visitors" not in row["values"]
    assert any(r["dimensions"]["income_grade"] == "Топ 1%" for r in income["rows"])
    assert all(r["dimensions"]["income_grade"] for r in income["rows"])

    # Up to 3 slices at once + overload warning.
    three = client.get(f"/api/reports/slices?slices=social,device,geo&{period_q}", headers=user_headers).json()
    assert len(three["slices"]) == 3
    assert three["warnings"] and "3 среза" in three["warnings"][0]
    assert len(three["dimensions"]) == 8  # social (2) + device (3) + geo (3)
    combined = client.get(f"/api/reports/slices?slices=social,income&{period_q}", headers=user_headers).json()
    assert combined["metric_scope"] == "direct"
    assert len(combined["dimensions"]) == 3

    # 4 slices → 422; unknown → 422.
    assert client.get(f"/api/reports/slices?slices=social,device,income,geo&{period_q}", headers=user_headers).status_code == 422
    assert client.get(f"/api/reports/slices?slices=unknown&{period_q}", headers=user_headers).status_code == 422

    # Campaign filter.
    filtered = client.get(f"/api/reports/slices?slices=social&{period_q}&campaign_ext=101", headers=user_headers).json()
    unfiltered = client.get(f"/api/reports/slices?slices=social&{period_q}", headers=user_headers).json()
    assert sum(r["values"]["cost"] for r in filtered["rows"]) < sum(r["values"]["cost"] for r in unfiltered["rows"])

    # Model switch in slices changes conversion values only.
    social_last = client.get(f"/api/reports/slices?slices=social&{period_q}&model=last", headers=user_headers).json()
    social_auto = client.get(f"/api/reports/slices?slices=social&{period_q}&model=automatic", headers=user_headers).json()
    for r_last, r_auto in zip(sorted(social_last["rows"], key=lambda r: r["key"]), sorted(social_auto["rows"], key=lambda r: r["key"]), strict=False):
        assert r_last["values"]["cost"] == r_auto["values"]["cost"]
        assert r_last["values"]["visits"] == r_auto["values"]["visits"]
        assert r_last["values"]["goal_visits"] != r_auto["values"]["goal_visits"]

    # CSV corresponds to the table.
    csv_response = client.get(f"/api/reports/slices/export.csv?slices=social&{period_q}", headers=user_headers)
    assert csv_response.status_code == 200
    csv_rows = _parse_csv(csv_response.content)
    assert csv_rows[0][:2] == ["Пол", "Возраст"]
    assert len(csv_rows) - 1 == len(social_last["rows"])
    cost_idx = csv_rows[0].index("Расход")
    csv_costs = sorted(float(r[cost_idx].replace(",", ".")) for r in csv_rows[1:])
    cost_precision = social_last["metrics_meta"]["cost"]["precision"]
    ui_costs = sorted(round(r["values"]["cost"], cost_precision) for r in social_last["rows"])
    assert csv_costs == ui_costs


def test_slice_report_reads_from_mart(database):
    session = get_session_factory()()
    try:
        account = session.scalars(select(AdAccount)).first()
        row = session.scalars(select(MartSliceDaily).where(MartSliceDaily.account_id == account.id)).first()
        assert row is not None
        assert row.attribution_model in ("last", "cross_device_last_significant", "cross_device_first", "automatic")
        assert row.gender and row.age and row.geo_city
    finally:
        session.close()
