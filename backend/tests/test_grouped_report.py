"""Grouped report tests: multiple groupings, nesting order, search, sorting, CSV and public API."""

from __future__ import annotations

import csv
import io
import uuid
from datetime import timedelta

from app.services.grouped_report import (
    DIRECT_METRIC_KEYS,
    MAX_GROUPED_NODES,
    GroupingError,
    parse_groupings,
)
from app.timeutil import today_msk

DIRECT_KEYS = ("impressions", "clicks", "ctr", "cpc", "cost")


def _parse_csv(content: bytes) -> list[list[str]]:
    text = content.decode("utf-8-sig")
    return list(csv.reader(io.StringIO(text), delimiter=";"))


def _flatten(nodes: list[dict], depth: int = 1) -> list[tuple[int, dict]]:
    out: list[tuple[int, dict]] = []
    for node in nodes:
        out.append((depth, node))
        out.extend(_flatten(node.get("children", []), depth + 1))
    return out


def test_parse_groupings_validation():
    assert parse_groupings(None) == ["campaign"]
    assert parse_groupings("campaign,group,ad") == ["campaign", "group", "ad"]
    assert parse_groupings(" Group , campaign ") == ["group", "campaign"]
    assert parse_groupings(["ad", "campaign"]) == ["ad", "campaign"]
    for bad, fragment in [
        ("", "хотя бы одну"),
        ("unknown", "Неизвестная группировка"),
        ("campaign,campaign", "указана дважды"),
        ("campaign,group,ad,campaign", "дважды"),
    ]:
        try:
            parse_groupings(bad)
        except GroupingError as exc:
            assert fragment in str(exc)
        else:  # pragma: no cover
            raise AssertionError(f"expected GroupingError for {bad!r}")


def test_meta_lists_report_groupings(client, user_headers):
    meta = client.get("/api/meta", headers=user_headers).json()
    assert [g["key"] for g in meta["report_groupings"]] == ["campaign", "group", "ad"]
    assert meta["max_groupings"] == 3
    scope = {g["key"]: g["scope"] for g in meta["report_groupings"]}
    assert scope == {"campaign": "full", "group": "direct", "ad": "direct"}


def test_single_campaign_grouping_matches_campaign_report(client, user_headers):
    base = client.get("/api/reports/campaigns?page_size=10", headers=user_headers).json()
    grouped = client.get("/api/reports/grouped?group_by=campaign&page_size=10", headers=user_headers).json()

    assert grouped["metric_scope"] == "full"
    assert grouped["note"] is None
    assert grouped["grouping_keys"] == ["campaign"]
    assert [g["key"] for g in grouped["groupings"]] == ["campaign"]
    assert grouped["sort"] == "cost" and grouped["order"] == "desc"
    assert grouped["pagination"]["total"] == base["pagination"]["total"] == 4
    assert grouped["metric_keys"] == base["metric_keys"]
    assert grouped["metrics_meta"] == base["metrics_meta"]

    grouped_by_name = {node["label"]: node for node in grouped["rows"]}
    for row in base["rows"]:
        node = grouped_by_name[row["campaign_name"]]
        assert node["grouping"] == "campaign"
        assert node["level"] == 1
        assert node["value"] == row["campaign_ext"]
        assert node["children"] == [] and node["has_children"] is False
        for key in base["metric_keys"]:
            expected = row["values"][key]
            actual = node["values"][key]
            if expected is None:
                assert actual is None
            else:
                assert abs(actual - expected) <= 1e-6
        for base_expected, base_actual in zip(row["bases"], node["bases"], strict=False):
            assert base_actual["key"] == base_expected["key"]
            assert base_actual["start"] == base_expected["start"]
            assert base_actual["days"] == base_expected["days"]
            for key in ("cost", "clicks", "goal_visits"):
                expected = base_expected["deltas"][key]["change_pct"]
                actual = base_actual["deltas"][key]["change_pct"]
                if expected is None:
                    assert actual is None
                else:
                    assert abs(actual - expected) < 1e-6

    # Same order by default (cost desc).
    assert [n["value"] for n in grouped["rows"]] == [r["campaign_ext"] for r in base["rows"]]

    # Attribution model switch changes only conversion metrics.
    auto = client.get("/api/reports/grouped?group_by=campaign&model=automatic", headers=user_headers).json()
    auto_by = {n["value"]: n for n in auto["rows"]}
    changed = False
    for node in grouped["rows"]:
        other = auto_by[node["value"]]
        for key in ("cost", "impressions", "clicks", "ctr", "cpc"):
            assert node["values"][key] == other["values"][key]
        if node["values"]["goal_visits"] != other["values"]["goal_visits"]:
            changed = True
    assert changed


def test_campaign_group_ad_tree_direct_scope_and_sum_consistency(client, user_headers):
    data = client.get("/api/reports/grouped?group_by=campaign,group,ad&page_size=10", headers=user_headers).json()
    assert data["metric_scope"] == "direct"
    assert data["grouping_keys"] == ["campaign", "group", "ad"]
    assert list(data["metric_keys"]) == list(DIRECT_METRIC_KEYS)
    assert "Директа" in data["note"] and "Метрики" in data["note"]
    assert [g["label"] for g in data["groupings"]] == ["Кампания", "Группа объявлений", "Объявление"]
    assert set(data["metrics_meta"]) == set(DIRECT_METRIC_KEYS)
    assert data["total_nodes"] == 4 + 8 + 16

    # Root pagination counts top-level nodes only.
    assert data["pagination"]["total"] == 4
    assert len(data["rows"]) == 4
    flat = _flatten(data["rows"])
    assert len(flat) == 28
    assert all(len(node["bases"]) == 2 for _, node in flat)

    for root in data["rows"]:
        assert root["grouping"] == "campaign" and root["level"] == 1 and root["has_children"] is True
        assert len(root["children"]) == 2
        groups_cost = 0.0
        group_imp = 0.0
        group_clicks = 0.0
        for group in root["children"]:
            assert group["grouping"] == "group" and group["level"] == 2 and group["has_children"] is True
            assert group["path"][:1] == root["path"]
            assert len(group["children"]) == 2
            ads_cost = sum(ad["values"]["cost"] for ad in group["children"])
            assert abs(ads_cost - group["values"]["cost"]) < 0.05
            for ad in group["children"]:
                assert ad["grouping"] == "ad" and ad["level"] == 3 and ad["children"] == []
                assert ad["path"][:2] == group["path"]
                assert ad["values"]["ctr"] == (
                    ad["values"]["clicks"] / ad["values"]["impressions"] * 100.0
                    if ad["values"]["impressions"]
                    else None
                )
            groups_cost += group["values"]["cost"]
            group_imp += group["values"]["impressions"]
            group_clicks += group["values"]["clicks"]
        assert abs(root["values"]["cost"] - groups_cost) < 0.05
        assert abs(root["values"]["impressions"] - group_imp) < 1e-6
        assert abs(root["values"]["clicks"] - group_clicks) < 1e-6

    # Campaign-level Direct metrics in the grouped report match the campaign report.
    campaign_report = client.get("/api/reports/campaigns?page_size=10", headers=user_headers).json()
    camp_by_ext = {row["campaign_ext"]: row for row in campaign_report["rows"]}
    for root in data["rows"]:
        expected = camp_by_ext[root["value"]]
        rel = abs(root["values"]["cost"] - expected["values"]["cost"]) / max(expected["values"]["cost"], 1)
        assert rel < 0.001
        assert root["values"]["clicks"] == expected["values"]["clicks"]


def test_group_by_order_changes_nesting(client, user_headers):
    # group -> campaign: groups on top, campaign rows nested inside.
    group_campaign = client.get(
        "/api/reports/grouped?group_by=group,campaign&page_size=50", headers=user_headers
    ).json()
    assert group_campaign["metric_scope"] == "direct"
    assert group_campaign["pagination"]["total"] == 8
    assert len(group_campaign["rows"]) == 8
    for root in group_campaign["rows"]:
        assert root["grouping"] == "group" and root["level"] == 1
        assert len(root["children"]) == 1
        child = root["children"][0]
        assert child["grouping"] == "campaign" and child["level"] == 2
        assert child["children"] == []
        assert abs(child["values"]["cost"] - root["values"]["cost"]) < 1e-6
        assert child["path"][0] == root["path"][0]

    # Detail endpoint values for campaign 101 match the group rows.
    detail = client.get("/api/reports/campaigns/101/detail", headers=user_headers).json()
    groups_101 = {
        n["value"]: n
        for n in group_campaign["rows"]
        if n["children"] and n["children"][0]["value"] == "101"
    }
    assert len(groups_101) == 2
    for item in detail["groups"]:
        node = groups_101[item["ext"]]
        assert node["label"] == item["name"]
        assert abs(node["values"]["cost"] - item["values"]["cost"]) < 0.05
        assert node["values"]["clicks"] == item["values"]["clicks"]
        base = node["bases"][0]
        assert set(base["deltas"]) == set(DIRECT_KEYS)

    # group -> ad: groups are roots, ads are leaves.
    group_ad = client.get("/api/reports/grouped?group_by=group,ad&page_size=50", headers=user_headers).json()
    assert group_ad["pagination"]["total"] == 8
    assert all(len(root["children"]) == 2 for root in group_ad["rows"])
    assert all(child["grouping"] == "ad" and child["level"] == 2 for root in group_ad["rows"] for child in root["children"])

    # campaign -> ad (group level skipped): 4 campaign roots, each with 4 ads.
    camp_ad = client.get("/api/reports/grouped?group_by=campaign,ad&page_size=50", headers=user_headers).json()
    assert camp_ad["pagination"]["total"] == 4
    assert all(len(root["children"]) == 4 for root in camp_ad["rows"])
    ad_exts = {child["value"] for root in camp_ad["rows"] for child in root["children"]}
    assert len(ad_exts) == 16

    # ad alone: flat list of 16 ads.
    ad_only = client.get("/api/reports/grouped?group_by=ad&page_size=50", headers=user_headers).json()
    assert ad_only["pagination"]["total"] == 16
    assert all(node["grouping"] == "ad" and node["children"] == [] for node in ad_only["rows"])

    # Unknown grouping in order is rejected.
    bad = client.get("/api/reports/grouped?group_by=campaign,region", headers=user_headers)
    assert bad.status_code == 422
    assert "Неизвестная группировка" in bad.json()["detail"]
    assert client.get("/api/reports/grouped?group_by=", headers=user_headers).status_code == 422
    assert client.get("/api/reports/grouped?group_by=campaign,campaign", headers=user_headers).status_code == 422


def test_grouped_pagination_sorting_and_search(client, user_headers):
    page1 = client.get("/api/reports/grouped?group_by=campaign,group&page_size=2&page=1", headers=user_headers).json()
    page2 = client.get("/api/reports/grouped?group_by=campaign,group&page_size=2&page=2", headers=user_headers).json()
    assert page1["pagination"] == {"page": 1, "page_size": 2, "total": 4, "total_pages": 2}
    assert page2["pagination"]["page"] == 2
    ids1 = {n["value"] for n in page1["rows"]}
    ids2 = {n["value"] for n in page2["rows"]}
    assert ids1.isdisjoint(ids2) and len(ids1) == len(ids2) == 2
    # Every root keeps its whole subtree on the page.
    assert all(len(n["children"]) == 2 and n["has_children"] for n in page1["rows"] + page2["rows"])
    # Page beyond the last returns the last page.
    beyond = client.get("/api/reports/grouped?group_by=campaign,group&page_size=2&page=99", headers=user_headers).json()
    assert beyond["pagination"]["page"] == 2
    assert {n["value"] for n in beyond["rows"]} == ids2

    # Sort by label ascending: roots and children are alphabetically ordered.
    by_label = client.get(
        "/api/reports/grouped?group_by=campaign,group&sort=label&order=asc&page_size=10", headers=user_headers
    ).json()
    assert by_label["sort"] == "label" and by_label["order"] == "asc"
    labels = [n["label"].casefold() for n in by_label["rows"]]
    assert labels == sorted(labels)
    for root in by_label["rows"]:
        child_labels = [c["label"].casefold() for c in root["children"]]
        assert child_labels == sorted(child_labels)

    # Sort by metric ascending (clicks) — roots ordered by clicks asc, children too.
    by_clicks = client.get(
        "/api/reports/grouped?group_by=campaign,group&sort=clicks&order=asc&page_size=10", headers=user_headers
    ).json()
    root_clicks = [n["values"]["clicks"] for n in by_clicks["rows"]]
    assert root_clicks == sorted(root_clicks)
    for root in by_clicks["rows"]:
        child_clicks = [c["values"]["clicks"] for c in root["children"]]
        assert child_clicks == sorted(child_clicks)

    # Unknown sort silently falls back to cost desc.
    fallback = client.get("/api/reports/grouped?group_by=campaign&sort=nonsense", headers=user_headers).json()
    assert fallback["sort"] == "cost" and fallback["order"] == "desc"

    # Search by group name: only matching group rows remain, parent totals reflect the filtered subset.
    search = client.get(
        "/api/reports/grouped?group_by=campaign,group&search=Корзина&page_size=10", headers=user_headers
    ).json()
    assert search["pagination"]["total"] == 1
    root = search["rows"][0]
    assert root["value"] == "103" and len(root["children"]) == 1
    child = root["children"][0]
    assert child["label"] == "Корзина"
    assert abs(root["values"]["cost"] - child["values"]["cost"]) < 1e-6
    assert abs(root["values"]["impressions"] - child["values"]["impressions"]) < 1e-6

    # Search by campaign ID keeps all of its groups.
    by_id = client.get("/api/reports/grouped?group_by=campaign,group&search=101", headers=user_headers).json()
    assert [n["value"] for n in by_id["rows"]] == ["101"]
    assert len(by_id["rows"][0]["children"]) == 2

    # Search by ad ID requires the ad level in groupings.
    no_match = client.get(
        "/api/reports/grouped?group_by=campaign,group&search=101-g1-a1", headers=user_headers
    ).json()
    assert no_match["pagination"]["total"] == 0
    with_ad = client.get(
        "/api/reports/grouped?group_by=campaign,group,ad&search=101-g1-a1", headers=user_headers
    ).json()
    assert with_ad["pagination"]["total"] == 1
    assert [a["value"] for a in with_ad["rows"][0]["children"][0]["children"]] == ["101-g1-a1"]


def test_grouped_custom_period_bases_and_access(client, user_headers, admin_headers):
    today = today_msk()
    q = (
        f"period=custom&date_from={(today - timedelta(days=14)).isoformat()}"
        f"&date_to={(today - timedelta(days=1)).isoformat()}&base=previous_month_avg"
    )
    custom = client.get(f"/api/reports/grouped?group_by=campaign,group&{q}", headers=user_headers)
    assert custom.status_code == 200
    data = custom.json()
    assert data["period"]["days"] == 14
    assert [b["key"] for b in data["bases"]] == ["previous_month_avg"]
    root = data["rows"][0]
    assert root["bases"][0]["key"] == "previous_month_avg"
    assert root["bases"][0]["deltas"]["cost"]["change_pct"] is not None

    # Auth: anonymous is rejected, regular user is allowed (read-only report).
    assert client.get("/api/reports/grouped", headers={}).status_code == 401
    assert client.get("/api/reports/grouped?model=bad", headers=user_headers).status_code == 422
    assert client.get("/api/reports/grouped?account_id=99999", headers=user_headers).status_code == 404
    assert client.get("/api/reports/grouped?page=0", headers=user_headers).status_code == 422
    assert client.get("/api/reports/grouped?group_by=group", headers=admin_headers).status_code == 200


def test_grouped_csv_matches_tree(client, user_headers):
    response = client.get(
        "/api/reports/grouped/export.csv?group_by=campaign,group,ad", headers=user_headers
    )
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    assert "attachment" in response.headers["content-disposition"]
    rows = _parse_csv(response.content)
    header = rows[0]
    assert header[:7] == [
        "Уровень вложенности",
        "Группировка",
        "Путь",
        "Кампания",
        "Группа объявлений",
        "Объявление",
        "Модель атрибуции",
    ]
    assert "Расход" in header and "CTR" in header
    assert "Визиты" not in header  # direct scope CSV has Direct metrics only
    assert any("Изменение к базе" in col for col in header)
    data_rows = rows[1:]
    assert len(data_rows) == 4 + 8 + 16
    levels = [r[0] for r in data_rows]
    assert levels.count("1") == 4 and levels.count("2") == 8 and levels.count("3") == 16
    assert all(r[6] == "Директ" for r in data_rows)

    cost_idx = header.index("Расход")
    campaign_rows = [r for r in data_rows if r[0] == "1"]
    group_rows = [r for r in data_rows if r[0] == "2"]
    ad_rows = [r for r in data_rows if r[0] == "3"]
    # Hierarchical grouping columns: group rows inherit campaign, ad rows inherit campaign + group.
    assert all(r[3] and r[4] == "" and r[5] == "" for r in campaign_rows)
    assert all(r[3] and r[4] and r[5] == "" for r in group_rows)
    assert all(r[3] and r[4] and r[5] for r in ad_rows)
    assert all(" / " in r[2] for r in group_rows + ad_rows)

    api = client.get("/api/reports/grouped?group_by=campaign,group,ad&page_size=10", headers=user_headers).json()
    first_root = api["rows"][0]
    csv_root = next(r for r in campaign_rows if r[3] == first_root["label"])
    assert abs(float(csv_root[cost_idx].replace(",", ".").replace("\u00a0", "")) - first_root["values"]["cost"]) <= 1.0

    # Validation on export.
    assert client.get("/api/reports/grouped/export.csv?group_by=bad", headers=user_headers).status_code == 422

    # Single campaign grouping export uses the model label and full metrics.
    single = _parse_csv(
        client.get("/api/reports/grouped/export.csv?group_by=campaign&model=automatic", headers=user_headers).content
    )
    assert "Визиты" in single[0] and "ROAS" in single[0]
    assert single[0][single[0].index("Модель атрибуции")] == "Модель атрибуции"
    assert all(r[single[0].index("Модель атрибуции")] == "Автоматическая атрибуция" for r in single[1:])
    assert len(single) - 1 == 4


def test_public_api_grouped_report(client, admin_headers):
    created = client.post("/api/api-tokens", json={"name": f"grouped-{uuid.uuid4().hex[:6]}"}, headers=admin_headers)
    assert created.status_code == 201
    token = created.json()["token"]
    token_id = created.json()["item"]["id"]
    headers = {"Authorization": f"Bearer {token}"}
    try:
        response = client.get(
            "/v1/reports/grouped?group_by=campaign,group&page_size=2&page=1&sort=cost&order=desc",
            headers=headers,
        )
        assert response.status_code == 200
        body = response.json()
        assert body["pagination"]["total"] == 4 and body["pagination"]["total_pages"] == 2
        assert len(body["data"]) == 2
        root = body["data"][0]
        assert root["grouping"] == "campaign" and len(root["children"]) == 2
        meta = body["meta"]
        assert meta["metric_scope"] == "direct"
        assert meta["groupings"][0]["key"] == "campaign"
        assert meta["grouping_keys"] == ["campaign", "group"]
        assert meta["model_label"] == "Последний переход"
        assert "Директа" in meta["note"]
        assert "X-RateLimit-Limit" in response.headers

        # Public API does not expose token secrets or raw visit chains.
        assert token not in response.text
        assert "visit_chains" not in response.text

        # Single campaign grouping on the public API exposes full metrics.
        full = client.get("/v1/reports/grouped?group_by=campaign&page_size=50", headers=headers)
        assert full.status_code == 200
        assert full.json()["meta"]["metric_scope"] == "full"
        assert "visits" in full.json()["meta"]["metric_keys"]

        # Validation errors use the unified error envelope.
        bad = client.get("/v1/reports/grouped?group_by=campaign,unknown", headers=headers)
        assert bad.status_code == 422
        error = bad.json()["error"]
        assert error["code"] == "validation_error"
        assert "Неизвестная группировка" in error["message"]
        dup = client.get("/v1/reports/grouped?group_by=group,group", headers=headers)
        assert dup.status_code == 422 and dup.json()["error"]["code"] == "validation_error"

        # Auth required.
        assert client.get("/v1/reports/grouped").status_code == 401
        assert client.get("/v1/reports/grouped").json()["error"]["code"] == "unauthorized"
    finally:
        client.delete(f"/api/api-tokens/{token_id}", headers=admin_headers)
    assert client.get("/v1/reports/grouped", headers=headers).status_code == 401


def test_grouped_report_rejects_too_many_nodes(client, user_headers, monkeypatch):
    import app.services.grouped_report as grouped_module

    monkeypatch.setattr(grouped_module, "MAX_GROUPED_NODES", 5)
    response = client.get("/api/reports/grouped?group_by=campaign,group,ad", headers=user_headers)
    assert response.status_code == 422
    assert "Слишком много строк" in response.json()["detail"]
    assert MAX_GROUPED_NODES > 5
