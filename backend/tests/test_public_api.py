"""API tokens management (T-020) and public API v1 contract tests (T-021)."""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import timedelta

from sqlalchemy import select

from app.config import get_settings
from app.db import get_session_factory
from app.models import ApiToken, ApiTokenUsage
from app.services.ratelimit import limiter
from app.timeutil import today_msk


def _create_token(client, admin_headers, name: str) -> tuple[str, dict]:
    response = client.post("/api/api-tokens", json={"name": name}, headers=admin_headers)
    assert response.status_code == 201, response.text
    body = response.json()
    return body["token"], body["item"]


def test_admin_creates_lists_and_revokes_tokens(client, admin_headers, user_headers):
    name = f"BI-выгрузка {uuid.uuid4().hex[:6]}"
    response = client.post("/api/api-tokens", json={"name": name}, headers=admin_headers)
    assert response.status_code == 201
    body = response.json()
    plain = body["token"]
    assert plain.startswith("drc_") and len(plain) > 30
    stored_item = body["item"]
    assert stored_item["status"] == "active"
    assert stored_item["token_prefix"].endswith("…")
    assert plain not in json.dumps(stored_item)

    # DB stores only the hash, never the plaintext token.
    session = get_session_factory()()
    try:
        token_row = session.get(ApiToken, stored_item["id"])
        assert token_row.token_hash == hashlib.sha256(plain.encode()).hexdigest()
        assert token_row.token_hash != plain
        assert plain not in token_row.token_hash
        assert session.scalars(select(ApiToken).where(ApiToken.token_hash == plain)).first() is None
    finally:
        session.close()

    # Listing shows metadata without secrets.
    listed = client.get("/api/api-tokens", headers=admin_headers)
    assert listed.status_code == 200
    data = listed.json()
    assert any(t["id"] == stored_item["id"] and t["name"] == name for t in data["tokens"])
    assert all("token_hash" not in t and "token" not in t for t in data["tokens"])
    assert "rate_limit_per_minute" in data

    # Token works.
    headers = {"Authorization": f"Bearer {plain}"}
    ok = client.get("/v1/accounts", headers=headers)
    assert ok.status_code == 200
    assert ok.json()["data"]

    # Revoke.
    revoke = client.delete(f"/api/api-tokens/{stored_item['id']}", headers=admin_headers)
    assert revoke.status_code == 200
    assert client.delete(f"/api/api-tokens/{stored_item['id']}", headers=admin_headers).status_code == 200  # idempotent
    revoked = client.get("/v1/accounts", headers=headers)
    assert revoked.status_code == 401
    assert revoked.json()["error"]["code"] in ("token_revoked", "unauthorized")
    assert client.delete("/api/api-tokens/999999", headers=admin_headers).status_code == 404

    # Non-admin cannot manage tokens.
    assert client.get("/api/api-tokens", headers=user_headers).status_code == 403
    assert client.post("/api/api-tokens", json={"name": "x"}, headers=user_headers).status_code == 403
    assert client.delete(f"/api/api-tokens/{stored_item['id']}", headers=user_headers).status_code == 403

    # Validation.
    assert client.post("/api/api-tokens", json={"name": "x"}, headers=admin_headers).status_code == 422


def test_public_api_requires_bearer_and_unified_errors(client):
    missing = client.get("/v1/accounts")
    assert missing.status_code == 401
    assert missing.json()["error"]["code"] == "unauthorized"
    assert missing.headers.get("www-authenticate") == "Bearer"

    garbage = client.get("/v1/reports/campaigns", headers={"Authorization": "Bearer drc_invalid"})
    assert garbage.status_code == 401
    assert "error" in garbage.json() and "message" in garbage.json()["error"]

    not_found = client.get("/v1/does-not-exist")
    assert not_found.status_code == 404
    assert not_found.json()["error"]["code"] == "not_found"


def test_public_api_reports_match_ui(client, admin_headers, user_headers):
    plain, _ = _create_token(client, admin_headers, "contract-test")
    v1 = {"Authorization": f"Bearer {plain}"}
    today = today_msk()
    start = today - timedelta(days=14)
    end = today - timedelta(days=1)
    query = f"period=custom&date_from={start.isoformat()}&date_to={end.isoformat()}&base=previous_equal&model=last"

    # Accounts & meta.
    accounts = client.get("/v1/accounts", headers=v1).json()
    assert accounts["data"][0]["id"] == 1
    metrics_meta = client.get("/v1/meta/metrics", headers=v1).json()
    assert any(m["key"] == "cpa" for m in metrics_meta["data"])
    models = client.get("/v1/meta/attribution-models", headers=v1).json()
    assert [m["key"] for m in models["data"]] == ["last", "cross_device_last_significant", "cross_device_first", "automatic"]
    assert client.get("/v1/meta/slices", headers=v1).json()["data"]

    # Campaign report matches the UI endpoint values.
    ui = client.get(f"/api/reports/campaigns?{query}&page_size=10", headers=user_headers).json()
    pub = client.get(f"/v1/reports/campaigns?{query}&page_size=10", headers=v1).json()
    assert pub["pagination"]["total"] == ui["pagination"]["total"]
    pub_by = {r["campaign_ext"]: r for r in pub["data"]}
    for row in ui["rows"]:
        p_row = pub_by[row["campaign_ext"]]
        for key, value in row["values"].items():
            assert p_row["values"][key] == value
        assert p_row["bases"][0]["deltas"]["cost"]["change_pct"] == row["bases"][0]["deltas"]["cost"]["change_pct"]
    assert pub["meta"]["period"]["start"] == start.isoformat()
    assert pub["meta"]["bases"][0]["key"] == "previous_equal"
    assert pub["meta"]["metrics"]["ctr"]["label"] == "CTR"

    # Campaign items (detail).
    items = client.get(f"/v1/reports/campaigns/101/items?{query}", headers=v1).json()
    assert items["data"]["campaign_ext"] == "101"
    assert len(items["data"]["groups"]) == 2
    assert items["data"]["groups"][0]["ads"]

    # Slices match UI.
    ui_slices = client.get(f"/api/reports/slices?slices=social&{query}", headers=user_headers).json()
    pub_slices = client.get(f"/v1/reports/slices?slices=social&{query}", headers=v1).json()
    assert len(pub_slices["data"]) == len(ui_slices["rows"])
    assert pub_slices["meta"]["metric_scope"] == "full"
    income_pub = client.get(f"/v1/reports/slices?slices=income&{query}", headers=v1).json()
    assert income_pub["meta"]["metric_scope"] == "direct"
    assert "только в данных Директа" in income_pub["meta"]["note"]
    bad_slices = client.get(f"/v1/reports/slices?slices=social,device,income,geo&{query}", headers=v1)
    assert bad_slices.status_code == 422
    assert bad_slices.json()["error"]["code"] == "validation_error"

    # Associated conversions.
    assoc = client.get(f"/v1/reports/associated?{query}", headers=v1).json()
    assert assoc["totals"]["associated_conversions"] > 0
    assert assoc["data"] and "share_pct" in assoc["data"][0]
    assert assoc["meta"]["methodology"]

    # Insights match UI active insights.
    ui_insights = client.get("/api/insights", headers=user_headers).json()
    pub_insights = client.get("/v1/insights", headers=v1).json()
    assert [i["dedup_key"] if "dedup_key" in i else i["title"] for i in pub_insights["data"]][:1] == [ui_insights["items"][0]["title"]]
    assert len(pub_insights["data"]) == ui_insights["counts"]["total"]
    filtered = client.get("/v1/insights?severity=critical", headers=v1).json()
    assert filtered["data"] and all(i["severity"] == "critical" for i in filtered["data"])

    # Weekly summary matches UI and has structured deviations.
    ui_week = client.get("/api/weekly-summary", headers=user_headers).json()
    pub_week = client.get("/v1/weekly-summary", headers=v1).json()
    assert pub_week["data"]["text"] == ui_week["text"]
    assert pub_week["data"]["attention"] == ui_week["attention"]
    dev = pub_week["data"]["deviations"][0]
    assert {"metric", "base_value", "current_value", "change_pct", "severity"} <= set(dev)

    # Validation errors in unified format.
    bad_model = client.get("/v1/reports/campaigns?model=bad", headers=v1)
    assert bad_model.status_code == 422 and bad_model.json()["error"]["code"] == "validation_error"
    bad_account = client.get("/v1/reports/campaigns?account_id=999999", headers=v1)
    assert bad_account.status_code == 404 and bad_account.json()["error"]["code"] == "account_not_found"
    bad_period = client.get(f"/v1/reports/campaigns?period=custom&date_from={start.isoformat()}&date_to={today.isoformat()}", headers=v1)
    assert bad_period.status_code == 422 and bad_period.json()["error"]["code"] == "validation_error"

    # Usage audit log records requests and last_used_at is updated.
    session = get_session_factory()()
    try:
        token_row = session.scalars(select(ApiToken).where(ApiToken.name == "contract-test")).first()
        assert token_row.last_used_at is not None
        usages = list(session.scalars(select(ApiTokenUsage).where(ApiTokenUsage.token_id == token_row.id)))
        assert len(usages) >= 5
        assert any(u.path == "/v1/reports/campaigns" and u.status_code == 200 for u in usages)
    finally:
        session.close()
    usage_api = client.get("/api/api-tokens/usage", headers=admin_headers)
    assert usage_api.status_code == 200
    assert usage_api.json()["usage"]


def test_public_api_does_not_expose_raw_data(client, admin_headers):
    schema = client.get("/openapi.json").json()
    v1_paths = [p for p in schema["paths"] if p.startswith("/v1")]
    assert len(v1_paths) >= 10
    forbidden_words = ("raw", "visits", "visit-chains", "direct_stats", "metrica_stats", "sync")
    for path in v1_paths:
        assert not any(word in path for word in forbidden_words), path
    # Docs advertise bearer auth.
    assert "HTTPBearer" in json.dumps(schema["components"]["securitySchemes"])

    plain, _ = _create_token(client, admin_headers, "raw-check")
    v1 = {"Authorization": f"Bearer {plain}"}
    for path in ("/v1/raw", "/v1/raw/visits", "/v1/sync/runs", "/v1/users"):
        response = client.get(path, headers=v1)
        assert response.status_code == 404
        assert response.json()["error"]["code"] == "not_found"

    # OpenAPI file in repository should be generated separately; docs placeholder exists.
    from pathlib import Path

    repo_root = Path(__file__).resolve().parents[2]
    assert (repo_root / "docs" / "api.md").exists()


def test_public_api_rate_limit(client, admin_headers):
    settings = get_settings()
    old_limit = settings.api_rate_limit_per_minute
    limiter.reset()
    try:
        settings.api_rate_limit_per_minute = 3
        plain, _ = _create_token(client, admin_headers, "rate-limit-test")
        headers = {"Authorization": f"Bearer {plain}"}
        statuses = [client.get("/v1/accounts", headers=headers) for _ in range(4)]
        assert [r.status_code for r in statuses[:3]] == [200, 200, 200]
        limited = statuses[3]
        assert limited.status_code == 429
        assert limited.json()["error"]["code"] == "rate_limited"
        assert "Retry-After" in limited.headers
        assert limited.headers["X-RateLimit-Limit"] == "3"
        assert statuses[0].headers["X-RateLimit-Remaining"] == "2"
    finally:
        settings.api_rate_limit_per_minute = old_limit
        limiter.reset()
