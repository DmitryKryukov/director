"""Synchronization service, lock, scheduler and API tests (T-008, T-009 API)."""

from __future__ import annotations

import time
from datetime import UTC, date, datetime, timedelta

from app.config import get_settings
from app.db import get_session_factory
from app.models import SyncRun
from app.services import sync_service
from app.services.scheduler import is_due, next_daily_run
from app.services.sync_service import (
    SyncValidationError,
    create_run,
    validate_manual_period,
)
from app.timeutil import msk_tz, today_msk

UTC = UTC


def test_next_daily_run_moscow_midnight():
    # 2026-12-26 20:00 UTC = 23:00 MSK → next run at 00:00 MSK on Dec 27 = 21:00 UTC Dec 26.
    now = datetime(2026, 12, 26, 20, 0, tzinfo=UTC)
    nxt = next_daily_run(now)
    assert nxt.astimezone(UTC) == datetime(2026, 12, 26, 21, 0, tzinfo=UTC)
    assert nxt.hour == 0 and nxt.minute == 0 and nxt.tzinfo == msk_tz()
    # Exactly at 00:00 MSK the next run is the following day.
    now_at = datetime(2026, 12, 26, 21, 0, tzinfo=UTC)
    assert next_daily_run(now_at).astimezone(UTC) == datetime(2026, 12, 27, 21, 0, tzinfo=UTC)
    # 00:01 MSK the next run is the next midnight.
    now_after = datetime(2026, 12, 26, 21, 1, tzinfo=UTC)
    assert next_daily_run(now_after).astimezone(UTC) == datetime(2026, 12, 27, 21, 0, tzinfo=UTC)


def test_is_due_respects_moscow_midnight_and_last_trigger():
    before = datetime(2026, 12, 26, 20, 59, tzinfo=UTC)  # 23:59 MSK
    at = datetime(2026, 12, 26, 21, 0, tzinfo=UTC)  # 00:00 MSK Dec 27
    assert is_due(before, None) is False
    assert is_due(at, None) is True
    assert is_due(at + timedelta(minutes=5), at) is False
    assert is_due(datetime(2026, 12, 27, 21, 0, tzinfo=UTC), at) is True
    # Summer time does not exist in MSK, check another date.
    assert is_due(datetime(2026, 7, 1, 21, 0, tzinfo=UTC), None) is True


def test_manual_period_validation():
    today = date(2026, 12, 26)
    assert validate_manual_period(date(2026, 12, 12), date(2026, 12, 25), today) == (
        date(2026, 12, 12),
        date(2026, 12, 25),
    )
    import pytest

    with pytest.raises(SyncValidationError):
        validate_manual_period(date(2026, 12, 20), date(2026, 12, 26), today)  # today not allowed
    with pytest.raises(SyncValidationError):
        validate_manual_period(date(2026, 12, 20), date(2026, 12, 19), today)
    with pytest.raises(SyncValidationError):
        validate_manual_period(date(2024, 1, 1), date(2026, 12, 25), today)
    with pytest.raises(SyncValidationError):
        validate_manual_period(today - timedelta(days=731), today - timedelta(days=1), today)


def _wait_finished(client, headers, timeout=15.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        data = client.get("/api/sync/status", headers=headers).json()
        if not data["active"]:
            return data
        time.sleep(0.1)
    raise AssertionError("sync did not finish in time")


def test_sync_status_and_permissions(client, admin_headers, user_headers):
    assert client.get("/api/sync/status", headers=user_headers).status_code == 200
    assert client.post("/api/sync/manual", json={}, headers=user_headers).status_code == 403
    assert client.post("/api/sync/full", json={"confirm": True}, headers=user_headers).status_code == 403
    assert client.get("/api/sync/runs", headers=admin_headers).status_code == 200


def test_manual_sync_default_last_14_days_and_lock(client, admin_headers):
    today = today_msk()
    response = client.post("/api/sync/manual", json={}, headers=admin_headers)
    assert response.status_code == 202, response.text
    run = response.json()["run"]
    assert run["job_type"] == "manual"
    assert run["period_start"] == (today - timedelta(days=14)).isoformat()
    assert run["period_end"] == (today - timedelta(days=1)).isoformat()

    status = _wait_finished(client, admin_headers)
    last = status["last_run"]
    assert last["id"] == run["id"]
    assert last["status"] == "success", last
    assert last["progress"] == 100
    assert last["error_message"] is None
    assert last["details"]["steps"], "progress steps should be persisted"
    assert status["accounts"] and status["accounts"][0]["last_synced_at"] is not None
    assert status["counters"] and status["counters"][0]["last_synced_at"] is not None

    # Data remains aligned with the mart after manual refresh (idempotent regeneration).
    dash = client.get("/api/dashboard", headers=admin_headers).json()
    assert dash["kpis"]

    # Parallel run protection: simulate an active run with the global lock.
    session = get_session_factory()()
    try:
        session.add(
            SyncRun(
                job_type="manual",
                status="running",
                progress=10,
                stage="Имитация активной синхронизации",
                lock_key="global",
                period_start=today - timedelta(days=3),
                period_end=today - timedelta(days=1),
            )
        )
        session.commit()
        conflict = client.post("/api/sync/manual", json={}, headers=admin_headers)
        assert conflict.status_code == 409
        assert "уже выполняется" in conflict.json()["detail"].lower()
        conflict2 = client.post("/api/sync/full", json={"confirm": True}, headers=admin_headers)
        assert conflict2.status_code == 409
    finally:
        session.query(SyncRun).filter(SyncRun.lock_key == "global").delete()
        session.commit()
        session.close()


def test_manual_sync_custom_period_and_validation(client, admin_headers):
    today = today_msk()
    start = today - timedelta(days=20)
    end = today - timedelta(days=15)
    response = client.post(
        "/api/sync/manual",
        json={"date_from": start.isoformat(), "date_to": end.isoformat()},
        headers=admin_headers,
    )
    assert response.status_code == 202
    assert response.json()["run"]["period_start"] == start.isoformat()
    assert _wait_finished(client, admin_headers)["last_run"]["status"] == "success"

    # Invalid: includes today.
    bad = client.post("/api/sync/manual", json={"date_to": today.isoformat()}, headers=admin_headers)
    assert bad.status_code == 422
    # Invalid: reversed.
    bad2 = client.post(
        "/api/sync/manual",
        json={"date_from": end.isoformat(), "date_to": start.isoformat()},
        headers=admin_headers,
    )
    assert bad2.status_code == 422
    # Invalid: older than 2 years.
    bad3 = client.post(
        "/api/sync/manual",
        json={"date_from": (today - timedelta(days=900)).isoformat(), "date_to": (today - timedelta(days=800)).isoformat()},
        headers=admin_headers,
    )
    assert bad3.status_code == 422


def test_full_reload_requires_explicit_confirmation(client, admin_headers):
    no_confirm = client.post("/api/sync/full", json={}, headers=admin_headers)
    assert no_confirm.status_code == 400
    assert "подтверждения" in no_confirm.json()["detail"].lower()

    ok = client.post("/api/sync/full", json={"confirm": True}, headers=admin_headers)
    assert ok.status_code == 202
    run = ok.json()["run"]
    assert run["job_type"] == "full_reload"
    assert (date.fromisoformat(run["period_end"]) - date.fromisoformat(run["period_start"])).days + 1 == 730
    status = _wait_finished(client, admin_headers)
    assert status["last_run"]["status"] == "success"
    # Still one account and data intact after full reload.
    assert len(client.get("/api/accounts", headers=admin_headers).json()["accounts"]) == 1
    assert client.get("/api/dashboard", headers=admin_headers).json()["kpis"]


def test_sync_retries_with_backoff_and_persists_failure(client, admin_headers, monkeypatch):
    session = get_session_factory()()
    settings = get_settings()
    today = today_msk()
    old_demo = settings.demo_mode
    old_retries = settings.sync_max_retries
    try:
        # Retry path: fails twice, succeeds on third attempt.
        attempts = {"n": 0}

        def flaky_real_sync(sync_session, run, accounts, today_arg):
            attempts["n"] += 1
            if attempts["n"] < 3:
                raise RuntimeError("временная ошибка API")
            run.progress = 100

        run = create_run(
            session,
            job_type="manual",
            period_start=today - timedelta(days=3),
            period_end=today - timedelta(days=1),
            details={"steps": []},
        )
        settings.demo_mode = False
        settings.sync_max_retries = 3
        monkeypatch.setattr(sync_service, "_real_sync", flaky_real_sync)
        sync_service.run_sync(get_session_factory(), run.id)
        session.expire_all()
        stored = session.get(SyncRun, run.id)
        assert stored.status == "success"
        assert stored.attempts == 3
        assert attempts["n"] == 3
        assert stored.lock_key is None
        assert stored.finished_at is not None

        # Failure path: exhausted retries, lock released, error persisted.
        def always_fail(sync_session, run_arg, accounts, today_arg):
            raise RuntimeError("постоянная ошибка")

        monkeypatch.setattr(sync_service, "_real_sync", always_fail)
        run2 = create_run(
            session,
            job_type="manual",
            period_start=today - timedelta(days=3),
            period_end=today - timedelta(days=1),
            details={"steps": []},
        )
        sync_service.run_sync(get_session_factory(), run2.id)
        session.expire_all()
        stored2 = session.get(SyncRun, run2.id)
        assert stored2.status == "failed"
        assert stored2.attempts == 3
        assert "постоянная ошибка" in (stored2.error_message or "")
        assert stored2.lock_key is None
        # After failure a new sync can be created.
        assert sync_service.get_active_run(session) is None
    finally:
        settings.demo_mode = old_demo
        settings.sync_max_retries = old_retries
        session.close()


def test_chunk_ranges_cover_period_without_gaps():
    chunks = sync_service._chunk_ranges(date(2025, 1, 1), date(2025, 3, 15))
    assert chunks[0][0] == date(2025, 1, 1)
    assert chunks[-1][1] == date(2025, 3, 15)
    assert all((end - start).days + 1 <= 31 for start, end in chunks)
    for (_, prev_end), (next_start, _) in zip(chunks, chunks[1:], strict=False):
        assert next_start == prev_end + timedelta(days=1)
    # Short manual period fits into a single chunk.
    assert sync_service._chunk_ranges(date(2026, 12, 12), date(2026, 12, 25)) == [
        (date(2026, 12, 12), date(2026, 12, 25))
    ]


def test_real_sync_orchestration_goals_first_chunks_and_logs(tmp_path, monkeypatch):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    import app.services.associated as associated_module
    import app.services.direct_connector as direct_connector_module
    import app.services.insights_engine as insights_module
    import app.services.metrica_connector as metrica_connector_module
    import app.services.visit_chains as visit_chains_module
    import app.services.weekly as weekly_module
    from app.db import Base
    from app.models import AdAccount, Connection, MetricaCounter

    engine = create_engine(f"sqlite:///{(tmp_path / 'real_sync.db').as_posix()}")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    session = Session()
    connection = Connection(provider="direct", yandex_login="sync-demo", access_token_enc="enc", status="active")
    session.add(connection)
    session.flush()
    account = AdAccount(connection_id=connection.id, external_id="acc-1", login="sync-demo", name="Sync Demo")
    session.add(account)
    session.flush()
    counter_connection = Connection(provider="metrica", yandex_login="sync-demo", access_token_enc="enc", status="active")
    session.add(counter_connection)
    session.flush()
    counter = MetricaCounter(
        connection_id=counter_connection.id,
        external_id="555",
        name="Counter",
        linked_ad_account_id=account.id,
    )
    session.add(counter)
    start = date(2025, 12, 1)
    end = date(2026, 1, 15)
    run = SyncRun(
        account_id=account.id,
        job_type="manual",
        status="running",
        progress=0,
        stage="",
        period_start=start,
        period_end=end,
        lock_key="test-lock",
        details={"steps": []},
    )
    session.add(run)
    session.commit()

    events: list[tuple] = []

    class FakeDirect:
        def sync_structure(self, session, acc):
            events.append(("direct.structure", acc.id))

        def sync_period(self, session, acc, chunk_start, chunk_end, **kwargs):
            events.append(("direct.period", chunk_start, chunk_end))

    class FakeMetrica:
        def sync_goals(self, session, cnt, account_id=None):
            events.append(("metrica.goals", cnt.id, account_id))

        def sync_counter(self, session, cnt, acc, chunk_start, chunk_end, **kwargs):
            events.append(("metrica.period", chunk_start, chunk_end, kwargs.get("sync_goals")))

    class FakeLogs:
        def load_period(self, session, cnt, logs_start, logs_end):
            events.append(("logs", logs_start, logs_end))

    monkeypatch.setattr(direct_connector_module, "DirectConnector", FakeDirect)
    monkeypatch.setattr(metrica_connector_module, "MetricaConnector", FakeMetrica)
    monkeypatch.setattr(visit_chains_module, "MetricaLogsClient", FakeLogs)
    monkeypatch.setattr(
        associated_module,
        "compute_associated_conversions",
        lambda session, account_id, a, b: events.append(("associated", a, b)),
    )
    monkeypatch.setattr(
        sync_service,
        "rebuild_marts",
        lambda session, account_id, date_from, date_to, full=False: events.append(
            ("marts", date_from, date_to, full)
        ),
    )
    monkeypatch.setattr(
        insights_module, "run_insights", lambda session, account_id, today=None: events.append(("insights",))
    )
    monkeypatch.setattr(
        weekly_module,
        "generate_weekly_summary",
        lambda session, account_id, today=None: events.append(("weekly",)),
    )
    monkeypatch.setattr(sync_service, "apply_retention", lambda session, today=None: events.append(("retention",)))

    today = date(2026, 1, 20)
    sync_service._real_sync(session, run, [account], today)

    # Structure and Metrica goals are loaded before the first Direct statistics request.
    kinds = [event[0] for event in events]
    assert kinds[:3] == ["direct.structure", "metrica.goals", "direct.period"]
    assert events[1] == ("metrica.goals", counter.id, account.id)

    direct_chunks = [event[1:] for event in events if event[0] == "direct.period"]
    metrica_chunks = [event[1:3] for event in events if event[0] == "metrica.period"]
    assert direct_chunks == [(date(2025, 12, 1), date(2025, 12, 31)), (date(2026, 1, 1), date(2026, 1, 15))]
    assert metrica_chunks == direct_chunks
    # Goals are not re-fetched for every chunk.
    assert all(event[3] is False for event in events if event[0] == "metrica.period")
    # Each chunk loads Direct then Metrica.
    for idx, event in enumerate(events):
        if event[0] == "direct.period":
            assert events[idx + 1][0] == "metrica.period"
            assert events[idx + 1][1:3] == event[1:3]

    # Routine run: marts rebuilt once, visit chains only for the last 14 days, then associated/insights.
    assert ("marts", start, end, False) in events
    expected_logs_start = today - timedelta(days=14)
    assert ("logs", expected_logs_start, end) in events
    assert ("associated", expected_logs_start, end) in events
    assert kinds.index("logs") < kinds.index("associated") < kinds.index("insights") < kinds.index("weekly")
    assert kinds[-1] == "retention"

    # Full reload: chains are loaded for the whole period and marts rebuilt in full mode.
    events.clear()
    run_full = SyncRun(
        account_id=account.id,
        job_type="full_reload",
        status="running",
        progress=0,
        stage="",
        period_start=start,
        period_end=end,
        lock_key="test-lock-full",
        details={"steps": []},
    )
    session.add(run_full)
    session.commit()
    sync_service._real_sync(session, run_full, [account], today)
    assert ("marts", start, end, True) in events
    assert ("logs", start, end) in events
    assert ("associated", start, end) in events
    session.close()
    engine.dispose()
