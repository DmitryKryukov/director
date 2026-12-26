"""Authentication, roles and user management tests (T-004)."""

from __future__ import annotations

import uuid

from sqlalchemy import select

from app.db import get_session_factory
from app.models import User
from app.security import verify_password


def _new_email(prefix: str = "test") -> str:
    return f"{prefix}-{uuid.uuid4().hex[:8]}@director.local"


def test_unauthorized_requests_return_401(client):
    for path in ("/api/meta", "/api/dashboard", "/api/reports/campaigns", "/api/users", "/api/insights", "/api/api-tokens"):
        response = client.get(path)
        assert response.status_code == 401, path
        assert response.headers.get("www-authenticate") == "Bearer"
    bad = client.get("/api/meta", headers={"Authorization": "Bearer not-a-token"})
    assert bad.status_code == 401


def test_login_errors_are_clear(client):
    wrong = client.post("/api/auth/login", json={"email": "admin@director.local", "password": "wrong-password"})
    assert wrong.status_code == 401
    assert "Неверный логин или пароль" in wrong.json()["detail"]
    unknown = client.post("/api/auth/login", json={"email": "nobody@director.local", "password": "whatever123"})
    assert unknown.status_code == 401
    missing = client.post("/api/auth/login", json={"email": "admin@director.local"})
    assert missing.status_code == 422


def test_me_and_logout(client, admin_headers, admin_user):
    me = client.get("/api/auth/me", headers=admin_headers)
    assert me.status_code == 200
    assert me.json()["user"]["email"] == "admin@director.local"
    assert me.json()["user"]["role"] == "admin"
    assert "password_hash" not in me.json()["user"]
    out = client.post("/api/auth/logout", headers=admin_headers)
    assert out.status_code == 200 and out.json()["ok"] is True


def test_password_hash_is_never_plaintext(database):
    session = get_session_factory()()
    try:
        admin = session.scalars(select(User).where(User.email == "admin@director.local")).first()
        assert admin.password_hash != "Admin12345!"
        assert admin.password_hash.startswith("pbkdf2_sha256$")
        assert verify_password("Admin12345!", admin.password_hash) is True
        assert verify_password("wrong", admin.password_hash) is False
    finally:
        session.close()


def test_admin_manages_users_and_roles(client, admin_headers, admin_user):
    email = _new_email("managed")
    # Validation errors.
    short = client.post("/api/users", json={"email": _new_email(), "password": "short", "role": "user"}, headers=admin_headers)
    assert short.status_code == 422
    bad_email = client.post("/api/users", json={"email": "not-an-email", "password": "StrongPass1", "role": "user"}, headers=admin_headers)
    assert bad_email.status_code == 422
    bad_role = client.post("/api/users", json={"email": _new_email(), "password": "StrongPass1", "role": "superuser"}, headers=admin_headers)
    assert bad_role.status_code == 422

    created = client.post(
        "/api/users",
        json={"email": email, "full_name": "Новый сотрудник", "password": "StrongPass1", "role": "user"},
        headers=admin_headers,
    )
    assert created.status_code == 201, created.text
    user = created.json()["user"]
    user_id = user["id"]
    assert user["role"] == "user" and user["is_active"] is True

    # Duplicate email (case-insensitive) → 409.
    duplicate = client.post(
        "/api/users",
        json={"email": email.upper(), "password": "StrongPass1", "role": "user"},
        headers=admin_headers,
    )
    assert duplicate.status_code == 409

    # New user can log in and only view.
    login = client.post("/api/auth/login", json={"email": email, "password": "StrongPass1"})
    assert login.status_code == 200
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
    assert client.get("/api/dashboard", headers=headers).status_code == 200
    assert client.get("/api/reports/campaigns", headers=headers).status_code == 200
    # Administrative endpoints are forbidden (403).
    assert client.get("/api/users", headers=headers).status_code == 403
    assert client.post("/api/users", json={"email": _new_email(), "password": "StrongPass1"}, headers=headers).status_code == 403
    assert client.patch(f"/api/users/{user_id}", json={"role": "admin"}, headers=headers).status_code == 403
    assert client.post("/api/sync/manual", json={}, headers=headers).status_code == 403
    assert client.post("/api/sync/full", json={"confirm": True}, headers=headers).status_code == 403
    assert client.get("/api/api-tokens", headers=headers).status_code == 403
    assert client.post("/api/api-tokens", json={"name": "x"}, headers=headers).status_code == 403
    assert client.delete("/api/accounts/1", headers=headers).status_code == 403
    assert client.get("/api/oauth/direct/start", headers=headers).status_code == 403
    assert client.post("/api/insights/recompute", headers=headers).status_code == 403

    # Change role to admin.
    promoted = client.patch(f"/api/users/{user_id}", json={"role": "admin"}, headers=admin_headers)
    assert promoted.status_code == 200 and promoted.json()["user"]["role"] == "admin"
    me_after = client.get("/api/auth/me", headers=headers).json()["user"]
    assert me_after["role"] == "admin"
    # Token payload still has old role, but authorization reads the DB user role.
    assert client.get("/api/users", headers=headers).status_code == 200
    # Demote back.
    assert client.patch(f"/api/users/{user_id}", json={"role": "user"}, headers=admin_headers).json()["user"]["role"] == "user"
    assert client.get("/api/users", headers=headers).status_code == 403

    # Reset password by admin.
    reset = client.post(f"/api/users/{user_id}/reset-password", json={"new_password": "NewStrongPass2"}, headers=admin_headers)
    assert reset.status_code == 200
    assert client.post("/api/auth/login", json={"email": email, "password": "StrongPass1"}).status_code == 401
    relogin = client.post("/api/auth/login", json={"email": email, "password": "NewStrongPass2"})
    assert relogin.status_code == 200
    new_headers = {"Authorization": f"Bearer {relogin.json()['access_token']}"}

    # Deactivate: existing token stops working and login is forbidden.
    deactivated = client.patch(f"/api/users/{user_id}", json={"is_active": False}, headers=admin_headers)
    assert deactivated.status_code == 200 and deactivated.json()["user"]["is_active"] is False
    assert client.get("/api/dashboard", headers=new_headers).status_code == 401
    forbidden_login = client.post("/api/auth/login", json={"email": email, "password": "NewStrongPass2"})
    assert forbidden_login.status_code == 403

    # Reactivate works again.
    assert client.patch(f"/api/users/{user_id}", json={"is_active": True}, headers=admin_headers).status_code == 200
    assert client.post("/api/auth/login", json={"email": email, "password": "NewStrongPass2"}).status_code == 200

    # Unknown user → 404.
    assert client.patch("/api/users/999999", json={"role": "user"}, headers=admin_headers).status_code == 404
    assert client.post("/api/users/999999/reset-password", json={"new_password": "StrongPass3"}, headers=admin_headers).status_code == 404

    # Admin cannot deactivate themselves.
    self_deactivate = client.patch(
        f"/api/users/{admin_user['id']}", json={"is_active": False}, headers=admin_headers
    )
    assert self_deactivate.status_code == 400


def test_user_list_hides_password_hashes(client, admin_headers, user_headers):
    assert client.get("/api/users", headers=user_headers).status_code == 403
    response = client.get("/api/users", headers=admin_headers)
    assert response.status_code == 200
    users = response.json()["users"]
    assert any(u["email"] == "admin@director.local" and u["role"] == "admin" for u in users)
    assert any(u["email"] == "user@director.local" and u["role"] == "user" for u in users)
    assert all("password_hash" not in u and "password" not in u for u in users)
