"""Metric formulas and data mart tests (T-010)."""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import func, select

from app.db import get_session_factory
from app.models import (
    AdAccount,
    DirectStatDaily,
    MartCampaignDaily,
    MartSliceDaily,
    MetricaStatDaily,
)
from app.services.mart import rebuild_marts
from app.services.metrics import add_raw, derive, empty_totals
from app.services.sync_service import apply_retention
from app.timeutil import today_msk


def test_derived_metric_formulas():
    totals = empty_totals()
    add_raw(
        totals,
        {
            "impressions": 10000,
            "clicks": 100,
            "cost": 1000,
            "visits": 200,
            "visitors": 150,
            "pageviews": 500,
            "bounce_rate": 0.25,
            "avg_visit_duration": 120,
            "goal_visits": 10,
            "goal_visitors": 8,
            "revenue": 3000,
        },
    )
    m = derive(totals)
    assert m["ctr"] == pytest.approx(1.0)
    assert m["cpc"] == pytest.approx(10.0)
    assert m["depth"] == pytest.approx(2.5)
    assert m["bounce_rate"] == pytest.approx(25.0)
    assert m["avg_visit_duration"] == pytest.approx(120.0)
    assert m["cr"] == pytest.approx(5.0)
    assert m["cpa"] == pytest.approx(100.0)
    assert m["cpo"] == pytest.approx(125.0)
    assert m["roas"] == pytest.approx(300.0)
    assert m["romi"] == pytest.approx(200.0)


def test_weighted_behavior_metrics():
    totals = empty_totals()
    add_raw(totals, {"visits": 100, "bounce_rate": 0.2, "avg_visit_duration": 100})
    add_raw(totals, {"visits": 300, "bounce_rate": 0.4, "avg_visit_duration": 160})
    m = derive(totals)
    # Weighted by visits: (100*0.2 + 300*0.4) / 400 = 0.35 → 35%
    assert m["bounce_rate"] == pytest.approx(35.0)
    # (100*100 + 300*160) / 400 = 145 sec
    assert m["avg_visit_duration"] == pytest.approx(145.0)


def test_zero_denominators_return_none():
    m = derive(empty_totals())
    assert m["ctr"] is None
    assert m["cpc"] is None
    assert m["depth"] is None
    assert m["cr"] is None
    assert m["cpa"] is None
    assert m["cpo"] is None
    assert m["roas"] is None
    assert m["romi"] is None
    assert m["bounce_rate"] == 0.0

    totals = empty_totals()
    add_raw(totals, {"impressions": 500, "clicks": 0, "cost": 0})
    m2 = derive(totals)
    assert m2["ctr"] == 0.0
    assert m2["cpc"] is None


def test_roas_and_romi_only_with_revenue():
    totals = empty_totals()
    add_raw(totals, {"cost": 1000, "clicks": 10, "impressions": 100})
    m = derive(totals)
    assert m["roas"] is None and m["romi"] is None
    forced = derive(totals, has_revenue=True)
    assert forced["roas"] == 0.0
    assert forced["romi"] == pytest.approx(-100.0)


def _counts(session) -> tuple[int, int]:
    return (
        session.scalar(select(func.count()).select_from(MartCampaignDaily)),
        session.scalar(select(func.count()).select_from(MartSliceDaily)),
    )


def test_mart_rebuild_is_idempotent_and_matches_raw(database):
    session = get_session_factory()()
    try:
        before = _counts(session)
        assert before[0] > 0 and before[1] > 0
        rebuild_marts(session, full=True)
        session.commit()
        after_full = _counts(session)
        assert after_full == before

        rebuild_marts(session, full=True)
        session.commit()
        assert _counts(session) == before

        account = session.scalars(select(AdAccount)).first()
        today = today_msk()
        day = today - timedelta(days=10)
        rebuild_marts(session, account_id=account.id, date_from=day - timedelta(days=2), date_to=day + timedelta(days=2))
        session.commit()
        assert _counts(session) == before

        # Verify a mart row equals raw sums for the same date/campaign/model.
        sample = session.scalars(
            select(MartCampaignDaily).where(
                MartCampaignDaily.account_id == account.id,
                MartCampaignDaily.stat_date == day,
                MartCampaignDaily.attribution_model == "last",
                MartCampaignDaily.campaign_ext == "101",
            )
        ).first()
        assert sample is not None
        raw_direct = session.execute(
            select(
                func.coalesce(func.sum(DirectStatDaily.impressions), 0),
                func.coalesce(func.sum(DirectStatDaily.clicks), 0),
                func.coalesce(func.sum(DirectStatDaily.cost), 0),
            ).where(
                DirectStatDaily.account_id == account.id,
                DirectStatDaily.level == "campaign",
                DirectStatDaily.campaign_ext == "101",
                DirectStatDaily.stat_date == day,
            )
        ).one()
        assert sample.impressions == pytest.approx(float(raw_direct[0]))
        assert sample.clicks == pytest.approx(float(raw_direct[1]))
        assert sample.cost == pytest.approx(float(raw_direct[2]))

        raw_visits = session.scalar(
            select(func.coalesce(func.sum(MetricaStatDaily.visits), 0)).where(
                MetricaStatDaily.account_id == account.id,
                MetricaStatDaily.campaign_ext == "101",
                MetricaStatDaily.stat_date == day,
            )
        )
        assert sample.visits == pytest.approx(float(raw_visits))
        assert sample.goal_visits > 0
    finally:
        session.close()


def test_attribution_models_duplicate_mart_with_different_conversions(database):
    session = get_session_factory()()
    try:
        today = today_msk()
        day = today - timedelta(days=5)
        rows = list(
            session.scalars(
                select(MartCampaignDaily).where(
                    MartCampaignDaily.stat_date == day,
                    MartCampaignDaily.campaign_ext == "101",
                )
            )
        )
        assert len(rows) == 4
        by_model = {r.attribution_model: r for r in rows}
        # Base metrics are identical across models, conversion metrics are not.
        assert len({r.clicks for r in rows}) == 1
        assert len({round(r.goal_visits, 2) for r in rows}) > 1
        assert by_model["automatic"].goal_visits > by_model["last"].goal_visits > by_model["cross_device_last_significant"].goal_visits
    finally:
        session.close()


def test_retention_policy_removes_data_older_than_two_years(database):
    session = get_session_factory()()
    try:
        today = today_msk()
        old_date = today - timedelta(days=731)
        account = session.scalars(select(AdAccount)).first()
        session.add(
            DirectStatDaily(
                account_id=account.id,
                level="campaign",
                campaign_ext="expired-campaign",
                campaign_name="Старые данные",
                stat_date=old_date,
                impressions=1,
                clicks=1,
                cost=1.0,
            )
        )
        session.add(
            MartCampaignDaily(
                account_id=account.id,
                stat_date=old_date,
                campaign_ext="expired-campaign",
                campaign_name="Старые данные",
                attribution_model="last",
                impressions=1,
            )
        )
        session.commit()
        removed = apply_retention(session, today=today)
        session.commit()
        assert removed["direct_stats_daily"] >= 1
        assert removed["mart_campaign_daily"] >= 1
        left_old = session.scalars(
            select(DirectStatDaily).where(DirectStatDaily.campaign_ext == "expired-campaign")
        ).all()
        assert left_old == []
        # Data within 2 years remains.
        assert session.scalars(
            select(MartCampaignDaily).where(MartCampaignDaily.stat_date == today - timedelta(days=10))
        ).first() is not None
    finally:
        session.close()
