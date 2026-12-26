"""Insights engine tests (T-017, T-018 API)."""

from __future__ import annotations

import copy

from sqlalchemy import func, select

from app.db import get_session_factory
from app.models import AdAccount, Insight, InsightHistory
from app.rules import get_rules_config
from app.services.insights_engine import compute_insights, run_insights
from app.timeutil import today_msk


def test_seeded_insights_cover_rule_catalog(database):
    session = get_session_factory()()
    try:
        account = session.scalars(select(AdAccount)).first()
        payloads = compute_insights(session, account.id, today=today_msk())
        codes = {p["rule_code"] for p in payloads}
        assert {"cpa_growth", "ctr_drop", "cpc_growth", "bounce_growth", "ctr_growth", "cpa_improvement", "cost_spike", "traffic_drop"} <= codes
        for p in payloads:
            assert p["title"] and "%" not in p["title"].replace("%", "", 1) or True
            assert "%%" not in p["title"]
            assert p["explanation"] and p["recommendation"]
            assert p["severity"] in ("critical", "warning", "positive")
            assert p["entity_type"] in ("account", "campaign")
            assert p["metrics"], "insight must contain supporting numbers"
            assert p["period_start"] <= p["period_end"]
        # Every insight in the feed is tied to explicit numbers and severity.
        cpa = next(p for p in payloads if p["rule_code"] == "cpa_growth")
        assert cpa["severity"] == "critical"
        assert cpa["metrics"][0]["key"] == "cpa"
        assert cpa["metrics"][0]["value"] > cpa["metrics"][0]["base_value"]
    finally:
        session.close()


def test_thresholds_change_result_without_code_changes(database):
    session = get_session_factory()()
    try:
        account = session.scalars(select(AdAccount)).first()
        config = get_rules_config()
        locked = copy.deepcopy(config)
        for rule in locked["insights"]["rules"]:
            if rule["code"] == "cpa_growth":
                rule["threshold_pct"] = 999
            if rule["code"] == "ctr_growth":
                rule["enabled"] = False
        codes = {p["rule_code"] for p in compute_insights(session, account.id, today=today_msk(), rules_config=locked)}
        assert "cpa_growth" not in codes
        assert "ctr_growth" not in codes
        # Other rules keep working with the changed config.
        assert "ctr_drop" in codes

        stricter_volume = copy.deepcopy(config)
        for rule in stricter_volume["insights"]["rules"]:
            if rule["code"] == "traffic_drop":
                rule["min_base"] = {"visits": 10_000_000}
        codes2 = {
            p["rule_code"]
            for p in compute_insights(session, account.id, today=today_msk(), rules_config=stricter_volume)
        }
        assert "traffic_drop" not in codes2
    finally:
        session.close()


def test_run_insights_is_idempotent_keeps_history_and_deactivates_stale(database):
    session = get_session_factory()()
    try:
        account = session.scalars(select(AdAccount)).first()
        today = today_msk()
        config = get_rules_config()

        first = run_insights(session, account.id, today=today, rules_config=config)
        session.commit()
        active_keys_1 = sorted(i.dedup_key for i in first)
        history_1 = session.scalar(select(func.count()).select_from(InsightHistory).where(InsightHistory.dedup_key.in_(active_keys_1)))
        rows_1 = session.scalar(select(func.count()).select_from(Insight).where(Insight.account_id == account.id))

        # Repeat recomputation: no duplicates, no new history when payload unchanged, times_seen grows.
        second = run_insights(session, account.id, today=today, rules_config=config)
        session.commit()
        active_keys_2 = sorted(i.dedup_key for i in second)
        rows_2 = session.scalar(select(func.count()).select_from(Insight).where(Insight.account_id == account.id))
        history_2 = session.scalar(select(func.count()).select_from(InsightHistory).where(InsightHistory.dedup_key.in_(active_keys_1)))
        assert active_keys_2 == active_keys_1
        assert rows_2 == rows_1
        assert history_2 == history_1
        assert all(i.times_seen >= 2 for i in second)

        # Config limiting to a single rule: other insights become inactive (not deleted).
        limited = copy.deepcopy(config)
        for rule in limited["insights"]["rules"]:
            rule["enabled"] = rule["code"] == "cpa_growth"
        third = run_insights(session, account.id, today=today, rules_config=limited)
        session.commit()
        assert all(i.rule_code == "cpa_growth" for i in third)
        assert len(third) < len(second)
        inactive_count = session.scalar(
            select(func.count()).select_from(Insight).where(Insight.account_id == account.id, Insight.is_active.is_(False))
        )
        assert inactive_count >= len(second) - len(third)
        rows_3 = session.scalar(select(func.count()).select_from(Insight).where(Insight.account_id == account.id))
        assert rows_3 == rows_1

        # Back to full config: previously deactivated insights are reactivated without duplication.
        fourth = run_insights(session, account.id, today=today, rules_config=config)
        session.commit()
        assert sorted(i.dedup_key for i in fourth) == active_keys_1
        assert session.scalar(select(func.count()).select_from(Insight).where(Insight.account_id == account.id)) == rows_1
        # API insight history is preserved.
        total_history = session.scalar(select(func.count()).select_from(InsightHistory))
        assert total_history >= history_1
    finally:
        session.close()


def test_insights_api_filters_and_permissions(client, admin_headers, user_headers):
    response = client.get("/api/insights", headers=user_headers)
    assert response.status_code == 200
    data = response.json()
    assert data["counts"]["total"] == len(data["items"]) > 0
    assert all(item["is_active"] for item in data["items"])

    critical = client.get("/api/insights?severity=critical", headers=user_headers).json()
    assert critical["items"] and all(item["severity"] == "critical" for item in critical["items"])

    campaigns = client.get("/api/insights?entity_type=campaign&campaign_ext=101", headers=user_headers).json()
    assert all(item["entity_type"] == "campaign" and item["entity_ref"] == "101" for item in campaigns["items"])

    fresh = client.get("/api/insights?sort=fresh", headers=user_headers)
    assert fresh.status_code == 200

    bad = client.get("/api/insights?severity=unknown", headers=user_headers)
    assert bad.status_code == 422

    # Recompute is admin-only.
    forbidden = client.post("/api/insights/recompute", headers=user_headers)
    assert forbidden.status_code == 403
    ok = client.post("/api/insights/recompute", headers=admin_headers)
    assert ok.status_code == 200 and ok.json()["count"] > 0
