"""Performance sanity checks on the two-year demo history (T-023)."""

from __future__ import annotations

import time
from datetime import timedelta

from sqlalchemy import func, select

from app.db import get_session_factory
from app.models import AdAccount, DirectStatDaily, MartCampaignDaily
from app.timeutil import today_msk


def test_two_year_history_is_loaded(database):
    session = get_session_factory()()
    try:
        account = session.scalars(select(AdAccount)).first()
        min_date = session.scalar(select(func.min(MartCampaignDaily.stat_date)).where(MartCampaignDaily.account_id == account.id))
        max_date = session.scalar(select(func.max(MartCampaignDaily.stat_date)).where(MartCampaignDaily.account_id == account.id))
        assert (max_date - min_date).days + 1 >= 700
        assert max_date == today_msk() - timedelta(days=1)
        raw_rows = session.scalar(select(func.count()).select_from(DirectStatDaily))
        assert raw_rows > 10000
    finally:
        session.close()


def test_heavy_queries_are_fast_enough(client, user_headers):
    today = today_msk()
    start = (today - timedelta(days=730)).isoformat()
    end = (today - timedelta(days=1)).isoformat()

    t0 = time.perf_counter()
    dash = client.get("/api/dashboard", headers=user_headers)
    t_dash = time.perf_counter() - t0
    assert dash.status_code == 200

    t0 = time.perf_counter()
    campaign = client.get(
        f"/api/reports/campaigns?period=custom&date_from={start}&date_to={end}&base=previous_equal&page_size=10",
        headers=user_headers,
    )
    t_campaign = time.perf_counter() - t0
    assert campaign.status_code == 200 and campaign.json()["pagination"]["total"] == 4

    t0 = time.perf_counter()
    slices = client.get(
        f"/api/reports/slices?slices=social,device,geo&period=custom&date_from={(today - timedelta(days=90)).isoformat()}&date_to={end}",
        headers=user_headers,
    )
    t_slices = time.perf_counter() - t0
    assert slices.status_code == 200

    print(f"\n[dashboard={t_dash:.3f}s, campaigns_730d={t_campaign:.3f}s, slices_90d_3dims={t_slices:.3f}s]")
    assert t_dash < 2.0
    assert t_campaign < 2.0
    assert t_slices < 3.0
