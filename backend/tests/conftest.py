from __future__ import annotations

import os
import pathlib
import sys
import tempfile

import pytest

BACKEND_ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

_TMP_DIR = pathlib.Path(tempfile.mkdtemp(prefix="director_tests_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(_TMP_DIR / 'test_director.db').as_posix()}"
os.environ["SECRET_KEY"] = "test-secret-key-director"
os.environ["TOKEN_ENCRYPTION_KEY"] = "test-encryption-key-director"
os.environ["DEMO_MODE"] = "true"
os.environ["SEED_DEMO_ON_STARTUP"] = "false"
os.environ["SYNC_SCHEDULER_ENABLED"] = "false"
os.environ["SYNC_DEMO_DELAY"] = "0"
os.environ["SYNC_RETRY_BACKOFF_SECONDS"] = "0"
os.environ["AUTO_MIGRATE"] = "false"
os.environ["API_RATE_LIMIT_PER_MINUTE"] = "120"
os.environ["ADMIN_EMAIL"] = "admin@director.local"
os.environ["ADMIN_PASSWORD"] = "Admin12345!"
os.environ["ADMIN_NAME"] = "Администратор"
os.environ["DEMO_USER_EMAIL"] = "user@director.local"
os.environ["DEMO_USER_PASSWORD"] = "User12345!"
os.environ["DEMO_USER_NAME"] = "Аналитик"


@pytest.fixture(scope="session")
def database():
    from app.config import reset_settings_cache
    from app.db import get_session_factory, reset_db_state
    from app.demo_data import seed_demo
    from app.main import run_migrations
    from app.rules import reset_rules_cache
    from app.timeutil import today_msk

    reset_settings_cache()
    reset_db_state()
    reset_rules_cache()
    run_migrations()
    session = get_session_factory()()
    try:
        info = seed_demo(session, today=today_msk())
    finally:
        session.close()
    return info


@pytest.fixture(scope="session")
def client(database):
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as test_client:
        yield test_client


def _login(client, email: str, password: str) -> dict:
    response = client.post("/api/auth/login", json={"email": email, "password": password})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


@pytest.fixture(scope="session")
def admin_headers(client) -> dict:
    return _login(client, "admin@director.local", "Admin12345!")


@pytest.fixture(scope="session")
def user_headers(client) -> dict:
    return _login(client, "user@director.local", "User12345!")


@pytest.fixture(scope="session")
def admin_user(client, admin_headers) -> dict:
    return client.get("/api/auth/me", headers=admin_headers).json()["user"]


@pytest.fixture(scope="session")
def regular_user(client, user_headers) -> dict:
    return client.get("/api/auth/me", headers=user_headers).json()["user"]


def pytest_configure(config):
    config.addinivalue_line("markers", "slow: slow performance tests")
