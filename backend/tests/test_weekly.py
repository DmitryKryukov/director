"""Weekly summary «Динамика за неделю» tests (T-019): logic + snapshot."""

from __future__ import annotations

import copy
import json
import os
from datetime import date, timedelta
from pathlib import Path

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.db import Base
from app.models import AdAccount, Connection, MetricaCounter, WeeklySummary
from app.rules import get_rules_config
from app.services.mart import rebuild_marts
from app.services.token_crypto import encrypt_token
from app.services.weekly import (
    compute_weekly_summary,
    generate_weekly_summary,
    get_or_generate_weekly_summary,
)

SNAPSHOT_PATH = Path(__file__).parent / "snapshots" / "weekly_summary_2026-03-11.json"
FIXED_TODAY = date(2026, 3, 11)


@pytest.fixture(scope="module")
def weekly_db(tmp_path_factory):
    from app.demo_data import (
        DEMO_ACCOUNT_EXTERNAL,
        ensure_demo_structure,
        generate_demo_raw,
    )

    db_path = tmp_path_factory.mktemp("weekly") / "weekly.db"
    engine = create_engine(f"sqlite:///{db_path.as_posix()}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, autocommit=False, autoflush=False, expire_on_commit=False)
    session = Session()
    conn_d = Connection(
        provider="direct",
        yandex_login="weekly-demo",
        access_token_enc=encrypt_token("x") or "",
        status="active",
    )
    session.add(conn_d)
    session.flush()
    account = AdAccount(
        connection_id=conn_d.id,
        external_id=DEMO_ACCOUNT_EXTERNAL,
        login="weekly-demo",
        name="Демо-аккаунт для недельной сводки",
    )
    session.add(account)
    session.flush()
    conn_m = Connection(
        provider="metrica",
        yandex_login="weekly-demo",
        access_token_enc=encrypt_token("y") or "",
        status="active",
    )
    session.add(conn_m)
    session.flush()
    counter = MetricaCounter(
        connection_id=conn_m.id,
        external_id="999001",
        name="Демо-счётчик",
        site="https://example.test",
        linked_ad_account_id=account.id,
    )
    session.add(counter)
    session.flush()
    ensure_demo_structure(session, account, counter)
    session.commit()

    start = date(2025, 10, 1)
    end = FIXED_TODAY - timedelta(days=1)
    generate_demo_raw(session, account, counter, start, end, today=FIXED_TODAY)
    session.commit()
    rebuild_marts(session, account_id=account.id, full=True)
    session.commit()
    yield session, account.id
    session.close()
    engine.dispose()


def _normalize_payload(value):
    """Round floats so snapshot comparisons are immune to summation-order jitter (hash randomization)."""
    if isinstance(value, dict):
        return {key: _normalize_payload(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_normalize_payload(item) for item in value]
    if isinstance(value, float):
        return round(value, 6)
    return value


def test_weekly_summary_snapshot(weekly_db):
    session, account_id = weekly_db
    payload = compute_weekly_summary(session, account_id, today=FIXED_TODAY, model="last")
    normalized = _normalize_payload(json.loads(json.dumps(payload, ensure_ascii=False, sort_keys=True)))
    if os.environ.get("UPDATE_SNAPSHOTS") == "1" or not SNAPSHOT_PATH.exists():
        SNAPSHOT_PATH.parent.mkdir(parents=True, exist_ok=True)
        SNAPSHOT_PATH.write_text(json.dumps(normalized, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    expected = json.loads(SNAPSHOT_PATH.read_text(encoding="utf-8"))
    assert normalized == expected


def test_weekly_summary_contains_both_bases_and_attention(weekly_db):
    session, account_id = weekly_db
    payload = compute_weekly_summary(session, account_id, today=FIXED_TODAY, model="last")
    meta = payload["meta"]
    assert meta["period"]["start"] == "2026-03-09"
    assert meta["period"]["end"] == "2026-03-10"
    assert meta["period"]["days"] == 2
    assert [b["key"] for b in meta["bases"]] == ["previous_week", "previous_month_avg"]
    assert "пересчёт на 2 дн." in meta["bases"][1]["label"]

    text = payload["text"]
    assert text.startswith("Требует внимания:")
    assert "к прошлой неделе" in text
    assert "к среднему за февраль 2026" in text

    assert payload["attention"], "expected significant deviations in demo data"
    assert len(payload["attention"]) <= 10
    for item in payload["attention"]:
        assert {"id", "severity", "metric", "label", "summary", "base_key", "base_value", "current_value"} <= set(item)
        assert item["severity"] in ("critical", "warning", "positive")

    assert payload["deviations"]
    required = {"metric", "label", "base_key", "base_value", "current_value", "change_abs", "change_pct", "direction", "severity"}
    for dev in payload["deviations"]:
        assert required <= set(dev)
        assert dev["change_pct"] is not None

    # Paragraphs are structured segments; some deviations are visually highlighted.
    emphasized = {
        seg["emphasis"]
        for p in payload["paragraphs"]
        for seg in p["segments"]
        if seg["emphasis"] not in (None, "strong")
    }
    assert emphasized & {"critical", "warning", "positive"}
    assert any(p["kind"] if "kind" in p else True for p in payload["paragraphs"])
    # Both bases are mentioned for overview metrics in paragraphs.
    all_text = " ".join(seg["text"] for p in payload["paragraphs"] for seg in p["segments"])
    assert "к прошлой неделе" in all_text and "к среднему за" in all_text
    assert "значимых отклонений" not in all_text


def test_weekly_summary_significance_is_config_driven(weekly_db):
    session, account_id = weekly_db
    config = copy.deepcopy(get_rules_config())
    for metric_cfg in config["significance"]["metrics"].values():
        metric_cfg["threshold_pct"] = 9999
    payload = compute_weekly_summary(session, account_id, today=FIXED_TODAY, model="last", rules_config=config)
    assert payload["attention"] == []
    assert payload["deviations"] == []
    assert payload["campaigns"] == []
    assert not payload["text"].startswith("Требует внимания")
    all_text = " ".join(seg["text"] for p in payload["paragraphs"] for seg in p["segments"])
    assert "значимых отклонений не выявлено" in all_text


def test_weekly_summary_lower_threshold_adds_more_deviations(weekly_db):
    session, account_id = weekly_db
    base_payload = compute_weekly_summary(session, account_id, today=FIXED_TODAY, model="last")
    config = copy.deepcopy(get_rules_config())
    for metric_cfg in config["significance"]["metrics"].values():
        metric_cfg["threshold_pct"] = 5
    loose_payload = compute_weekly_summary(session, account_id, today=FIXED_TODAY, model="last", rules_config=config)
    assert len(loose_payload["deviations"]) > len(base_payload["deviations"])


def test_weekly_summary_monday_uses_last_completed_week(weekly_db):
    session, account_id = weekly_db
    monday = date(2026, 3, 9)
    payload = compute_weekly_summary(session, account_id, today=monday, model="last")
    meta = payload["meta"]
    assert meta["period"]["is_last_completed_week"] is True
    assert meta["period"]["start"] == "2026-03-02"
    assert meta["period"]["end"] == "2026-03-08"
    assert meta["period"]["days"] == 7
    assert meta["bases"][0]["start"] == "2026-02-23"
    assert meta["bases"][0]["end"] == "2026-03-01"
    assert "Сегодня понедельник" in payload["text"]


def test_weekly_summary_persisted_and_current_flag(weekly_db):
    session, account_id = weekly_db
    first = generate_weekly_summary(session, account_id, today=date(2026, 3, 10), model="last")
    session.commit()
    second = generate_weekly_summary(session, account_id, today=FIXED_TODAY, model="last")
    session.commit()
    stored = list(session.scalars(select(WeeklySummary).where(WeeklySummary.account_id == account_id)))
    current = [s for s in stored if s.is_current]
    assert len(current) == 1
    assert current[0].summary_key == second.summary_key
    old = next(s for s in stored if s.summary_key == first.summary_key)
    assert old.is_current is False
    # get_or_generate returns the stored current summary without duplicating rows for the same period.
    again = get_or_generate_weekly_summary(session, account_id, today=FIXED_TODAY, model="last")
    assert again.summary_key == second.summary_key
    assert len(list(session.scalars(select(WeeklySummary).where(WeeklySummary.account_id == account_id)))) == len(stored)


def test_weekly_api_on_seeded_database(client, user_headers):
    response = client.get("/api/weekly-summary", headers=user_headers)
    assert response.status_code == 200
    data = response.json()
    assert data["attention"] and data["deviations"]
    assert data["period"]["start"] and data["period"]["end"]
    assert data["text"].startswith("Требует внимания:")
    assert len(data["paragraphs"]) >= 3
    # Model switch produces a separate summary key and recalculates conversion metrics.
    auto = client.get("/api/weekly-summary?model=automatic", headers=user_headers)
    assert auto.status_code == 200
    assert auto.json()["model"] == "automatic"
    bad = client.get("/api/weekly-summary?model=unknown", headers=user_headers)
    assert bad.status_code == 422
