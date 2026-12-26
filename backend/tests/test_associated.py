"""Associated conversions tests (T-016)."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta

from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker

from app.db import Base
from app.models import (
    AdAccount,
    AssociatedConversionDaily,
    Campaign,
    Connection,
    MartCampaignDaily,
    MetricaCounter,
    VisitChain,
)
from app.services.associated import (
    associated_report,
    collapse_versions,
    compute_associated_conversions,
)
from app.services.comparison import ResolvedPeriod
from app.services.token_crypto import encrypt_token


def _make_db(tmp_path):
    engine = create_engine(f"sqlite:///{(tmp_path / 'assoc.db').as_posix()}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, autocommit=False, autoflush=False, expire_on_commit=False)
    session = Session()
    conn_d = Connection(provider="direct", access_token_enc=encrypt_token("a") or "", status="active")
    session.add(conn_d)
    session.flush()
    account = AdAccount(connection_id=conn_d.id, external_id="acc-1", login="acc", name="Тестовый аккаунт")
    session.add(account)
    session.flush()
    conn_m = Connection(provider="metrica", access_token_enc=encrypt_token("b") or "", status="active")
    session.add(conn_m)
    session.flush()
    counter = MetricaCounter(
        connection_id=conn_m.id, external_id="1", name="Счётчик", linked_ad_account_id=account.id
    )
    session.add(counter)
    session.flush()
    session.add(Campaign(account_id=account.id, external_id="101", name="Кампания 101"))
    session.add(Campaign(account_id=account.id, external_id="102", name="Кампания 102"))
    session.commit()
    return session, account, counter


def _visit(counter_id, visitor_id, visit_id, when, *, direct=False, campaign="", source="", goals=None, version=1, sign=1):
    return VisitChain(
        counter_id=counter_id,
        visitor_id=visitor_id,
        visit_id=visit_id,
        visit_time=when,
        source_name=source or ("Реклама в Яндекс Директе" if direct else "Переходы из поисковых систем"),
        campaign_ext=campaign,
        goals=goals or [],
        is_direct_visit=direct,
        version=version,
        sign=sign,
        loaded_at=datetime(2026, 1, 10, 0, 0),
    )


def test_collapse_versions_keeps_latest_positive_sign():
    rows = [
        {"visit_id": "v1", "version": 1, "sign": 1, "goals": ["goal_lead"]},
        {"visit_id": "v1", "version": 2, "sign": 1, "goals": []},
        {"visit_id": "v2", "version": 1, "sign": 1, "goals": ["goal_lead"]},
        {"visit_id": "v2", "version": 2, "sign": -1, "goals": ["goal_lead"]},
        {"visit_id": "v3", "version": 1, "sign": 1, "goals": []},
        {"visit_id": "v3", "version": 2, "sign": 1, "goals": ["goal_order"]},
    ]
    collapsed = {r["visit_id"]: r for r in collapse_versions(rows)}
    assert set(collapsed) == {"v1", "v3"}
    assert collapsed["v1"]["goals"] == []
    assert collapsed["v3"]["goals"] == ["goal_order"]


def test_association_pipeline_and_report(tmp_path):
    session, account, counter = _make_db(tmp_path)
    try:
        day = date(2026, 3, 10)
        next_day = date(2026, 3, 11)
        base_time = datetime.combine(day, time(10, 0))
        cid = counter.id
        visits = [
            # A: direct visit (101) then organic conversion → associated (goal_lead)
            _visit(cid, "A", "A-1", base_time, direct=True, campaign="101"),
            _visit(cid, "A", "A-2", base_time + timedelta(hours=1), source="Переходы из поисковых систем", goals=["goal_lead"]),
            # B: direct conversion → not associated
            _visit(cid, "B", "B-1", base_time, direct=True, campaign="101", goals=["goal_lead"]),
            # C: organic only → not associated
            _visit(cid, "C", "C-1", base_time, source="Социальные сети", goals=["goal_lead"]),
            # D: direct (102) then next-day direct-traffic conversion → associated for 102 (goal_order)
            _visit(cid, "D", "D-1", base_time, direct=True, campaign="102"),
            _visit(cid, "D", "D-2", datetime.combine(next_day, time(9, 0)), source="Прямые заходы", goals=["goal_order"]),
            # E: goal on v1 removed in v2 → not associated
            _visit(cid, "E", "E-1", base_time, direct=True, campaign="101"),
            _visit(cid, "E", "E-2", base_time + timedelta(minutes=30), source="Социальные сети", goals=["goal_lead"], version=1, sign=-1),
            _visit(cid, "E", "E-2", base_time + timedelta(minutes=31), source="Социальные сети", goals=[], version=2, sign=1),
            # F: deleted direct visit (v2 sign -1) → later organic conversion has no Direct in chain
            _visit(cid, "F", "F-1", base_time, direct=True, campaign="102", version=1, sign=-1),
            _visit(cid, "F", "F-1", base_time, direct=True, campaign="102", version=2, sign=-1),
            _visit(cid, "F", "F-2", base_time + timedelta(hours=2), source="Переходы из поисковых систем", goals=["goal_lead"]),
            # G: two goals in the same conversion visit → 2 associated conversions
            _visit(cid, "G", "G-1", base_time, direct=True, campaign="101"),
            _visit(cid, "G", "G-2", base_time + timedelta(hours=3), source="Переходы из поисковых систем", goals=["goal_lead", "goal_order"]),
            # H: Direct visited twice before conversion → credited to the last Direct visit (102)
            _visit(cid, "H", "H-1", base_time, direct=True, campaign="101"),
            _visit(cid, "H", "H-2", base_time + timedelta(hours=1), direct=True, campaign="102"),
            _visit(cid, "H", "H-3", base_time + timedelta(hours=2), source="Социальные сети", goals=["goal_lead"]),
        ]
        session.add_all(visits)
        session.commit()

        stats = compute_associated_conversions(session, account.id, day - timedelta(days=1), next_day)
        session.commit()
        # Conversions: A(1) + D(1) + G(2) + H(1) = 5
        assert stats["associated_conversions"] == 5
        rows = list(
            session.scalars(
                select(AssociatedConversionDaily).where(AssociatedConversionDaily.account_id == account.id)
            )
        )
        total = sum(r.associated_conversions for r in rows)
        assert total == 5

        by_campaign = {}
        for r in rows:
            by_campaign[r.campaign_ext] = by_campaign.get(r.campaign_ext, 0) + r.associated_conversions
        assert by_campaign["101"] == 3  # A, G×2 (H credited to 102)
        assert by_campaign["102"] == 2  # D, H

        # Idempotent recomputation does not duplicate rows.
        compute_associated_conversions(session, account.id, day - timedelta(days=1), next_day)
        session.commit()
        count_again = session.scalar(select(func.count()).select_from(AssociatedConversionDaily))
        assert count_again == len(rows)
        assert (
            sum(session.scalars(select(AssociatedConversionDaily)).all().__iter__().__length_hint__() if False else [r.associated_conversions for r in session.scalars(select(AssociatedConversionDaily))])
            == 5
        )

        # Add direct last-click conversions to the mart to check share calculation.
        for camp, value in (("101", 7.0), ("102", 8.0)):
            for model in ("last",):
                session.add(
                    MartCampaignDaily(
                        account_id=account.id,
                        stat_date=day,
                        campaign_ext=camp,
                        campaign_name=f"Кампания {camp}",
                        attribution_model=model,
                        goal_visits=value,
                    )
                )
        session.commit()

        report = associated_report(
            session,
            account.id,
            ResolvedPeriod(preset="custom", start=day, end=next_day, label="10–11 марта 2026"),
            model="last",
        )
        rows_by_camp = {r["campaign_ext"]: r for r in report["rows"]}
        c101 = rows_by_camp["101"]
        assert c101["associated_conversions"] == 3.0
        assert c101["direct_conversions"] == 7.0
        assert c101["share_pct"] == round(3 / 10 * 100, 2)
        assert any(s["source"] == "Переходы из поисковых систем" and s["conversions"] == 3.0 for s in c101["sources"])
        c102 = rows_by_camp["102"]
        assert c102["associated_conversions"] == 2.0
        assert c102["share_pct"] == round(2 / 10 * 100, 2)
        assert {s["source"] for s in c102["sources"]} == {"Прямые заходы", "Социальные сети"}
        assert report["totals"]["associated_conversions"] == 5.0
        assert report["totals"]["share_pct"] == round(5 / 20 * 100, 2)
    finally:
        session.close()


def test_associated_api_and_csv(client, user_headers):
    response = client.get("/api/reports/associated", headers=user_headers)
    assert response.status_code == 200
    data = response.json()
    assert data["rows"]
    for row in data["rows"]:
        assert {"campaign_name", "associated_conversions", "associated_visitors", "share_pct", "sources", "primary_source"} <= set(row)
        assert 0 <= row["share_pct"] <= 100
    assert data["totals"]["associated_conversions"] > 0

    csv_response = client.get("/api/reports/associated/export.csv", headers=user_headers)
    assert csv_response.status_code == 200
    assert csv_response.headers["content-type"].startswith("text/csv")
    text = csv_response.content.decode("utf-8-sig")
    assert "Ассоциированные конверсии" in text.splitlines()[0]
    assert "Поиск — брендовые запросы" in text
