from __future__ import annotations

import json
from datetime import timedelta
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from conftest_connectors import (  # noqa: F401
    db_session,
    make_ad_account,
    make_connection,
    make_counter,
    make_user,
)
from sqlalchemy import func, select

from app.config import Settings
from app.models import (
    AdAccount,
    Campaign,
    Connection,
    MetricaCounter,
    MetricaGoal,
    OAuthState,
)
from app.services.token_crypto import decrypt_token, encrypt_token
from app.services.yandex_oauth import (
    OAuthError,
    TokenPayload,
    YandexOAuthService,
    build_authorize_url,
    connection_to_dict,
    generate_state,
)
from app.timeutil import naive_utcnow


def make_settings(**overrides) -> Settings:
    defaults = dict(
        yandex_client_id="client-id",
        yandex_client_secret="client-secret",
        yandex_redirect_uri="http://localhost:8000/api/oauth/callback",
        yandex_oauth_authorize_url="https://oauth.yandex.ru/authorize",
        yandex_oauth_token_url="https://oauth.yandex.ru/token",
        yandex_api_max_retries=2,
        yandex_api_backoff_seconds=0.5,
        yandex_api_timeout_seconds=5.0,
    )
    defaults.update(overrides)
    return Settings(**defaults)


class FakeYandex:
    """Мок HTTP-сервера Яндекса для MockTransport."""

    def __init__(self) -> None:
        self.token_queue: list[str] = []
        self.refresh_fail = False
        self.agency_mode = "agency"  # agency | client | client_fail
        self.extra_counter = False
        self.calls: list[tuple[str, str]] = []
        self.token_requests: list[dict[str, str]] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.calls.append((request.method, str(request.url)))
        host = request.url.host
        path = request.url.path

        if host == "oauth.yandex.ru" and path == "/token":
            if self.token_queue:
                item = self.token_queue.pop(0)
                if item == "500":
                    return httpx.Response(500, json={"error": "server_error"})
                if item == "429":
                    return httpx.Response(429, headers={"Retry-After": "1.5"}, json={"error": "rate_limit"})
                if item == "network":
                    raise httpx.ConnectError("connection reset", request=request)
            form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
            self.token_requests.append(form)
            assert form.get("client_id") == "client-id"
            assert form.get("client_secret") == "client-secret"
            if form.get("grant_type") == "authorization_code":
                code = form.get("code", "")
                if code.startswith("good"):
                    return httpx.Response(
                        200,
                        json={
                            "access_token": f"access-{code}",
                            "refresh_token": f"refresh-{code}",
                            "expires_in": 3600,
                            "scope": "direct:readonly metrika:read",
                            "token_type": "bearer",
                        },
                    )
                return httpx.Response(
                    400, json={"error": "invalid_grant", "error_description": "Code expired"}
                )
            if form.get("grant_type") == "refresh_token":
                rt = form.get("refresh_token", "")
                if rt.startswith("refresh-") and not self.refresh_fail:
                    suffix = rt[len("refresh-"):]
                    return httpx.Response(
                        200,
                        json={
                            "access_token": f"access-refreshed-{suffix}",
                            "refresh_token": f"refresh-2-{suffix}",
                            "expires_in": 7200,
                        },
                    )
                return httpx.Response(
                    400, json={"error": "invalid_grant", "error_description": "Refresh token expired"}
                )
            return httpx.Response(400, json={"error": "unsupported_grant_type"})

        if host == "login.yandex.ru":
            token = request.headers.get("Authorization", "").replace("OAuth ", "")
            login = "second-login" if "second" in token else "agency-login"
            return httpx.Response(200, json={"login": login, "id": "12345"})

        if host == "api.direct.yandex.com":
            service = path.rsplit("/", 1)[-1]
            if service == "agencyclients":
                if self.agency_mode == "agency":
                    return httpx.Response(
                        200,
                        json={
                            "result": {
                                "Clients": [
                                    {
                                        "Login": "client-a",
                                        "ClientId": 101,
                                        "ClientInfo": {"Name": "ООО Ромашка"},
                                        "Currency": "RUB",
                                        "Type": "CLIENT",
                                    },
                                    {
                                        "Login": "client-b",
                                        "ClientId": 102,
                                        "ClientInfo": {"Name": "ИП Иванов"},
                                        "Currency": "USD",
                                    },
                                ]
                            }
                        },
                    )
                if self.agency_mode == "client":
                    return httpx.Response(
                        200, json={"error": {"error_code": 58, "error_string": "No rights"}}
                    )
                return httpx.Response(
                    200, json={"error": {"error_code": 52, "error_string": "Not enough units"}}
                )
            if service == "clients":
                return httpx.Response(
                    200,
                    json={
                        "result": {
                            "Clients": [
                                {"Login": "direct-login", "ClientId": 555, "Currency": "RUB"}
                            ]
                        }
                    },
                )

        if host == "api-metrika.yandex.net" and path == "/management/v1/counters":
            counters = [
                {"id": 42, "name": "Основной сайт", "site": "example.ru", "status": "Active"},
                {"id": 43, "name": "Лендинг", "site2": {"site": "land.example.ru"}, "status": "Active"},
            ]
            if self.extra_counter:
                counters.append({"id": 44, "name": "Новый", "site": "new.example.ru", "status": "Active"})
            return httpx.Response(200, json={"counters": counters, "rows": len(counters)})

        return httpx.Response(404, json={"message": "not found"})


@pytest.fixture()
def fake() -> FakeYandex:
    return FakeYandex()


@pytest.fixture()
def service(fake: FakeYandex):
    sleeps: list[float] = []
    svc = YandexOAuthService(
        settings=make_settings(),
        transport=httpx.MockTransport(fake.handler),
        sleep=sleeps.append,
    )
    svc.sleeps = sleeps  # type: ignore[attr-defined]
    yield svc
    svc.close()


# ---------------------------------------------------------------------------
# URL и state
# ---------------------------------------------------------------------------


def test_build_authorize_url_direct_and_metrica():
    settings = make_settings()
    url = build_authorize_url("direct", "state-123", settings=settings)
    parts = urlsplit(url)
    query = parse_qs(parts.query)
    assert parts.scheme == "https" and parts.netloc == "oauth.yandex.ru" and parts.path == "/authorize"
    assert query["response_type"] == ["code"]
    assert query["client_id"] == ["client-id"]
    assert query["redirect_uri"] == ["http://localhost:8000/api/oauth/callback"]
    assert query["scope"] == ["direct:readonly"]
    assert query["state"] == ["state-123"]

    metrica_url = build_authorize_url("metrica", settings=settings)
    metrica_query = parse_qs(urlsplit(metrica_url).query)
    assert metrica_query["scope"] == ["metrika:read"]
    assert len(metrica_query["state"][0]) >= 16

    custom = build_authorize_url("direct", "s", settings=settings, scopes={"direct": "direct:api"})
    assert parse_qs(urlsplit(custom).query)["scope"] == ["direct:api"]


def test_build_authorize_url_errors():
    with pytest.raises(OAuthError, match="Неизвестный сервис"):
        build_authorize_url("unknown", "s", settings=make_settings())
    with pytest.raises(OAuthError, match="YANDEX_CLIENT_ID"):
        build_authorize_url("direct", "s", settings=make_settings(yandex_client_id=""))


def test_generate_state_is_unique_and_short():
    first, second = generate_state(), generate_state()
    assert first != second
    assert 20 <= len(first) <= 64


def test_state_creation_validation_expiry_and_one_time_use(db_session):
    user = make_user(db_session)
    current = [naive_utcnow()]

    def fake_now():
        return current[0]

    svc = YandexOAuthService(settings=make_settings(), now=fake_now)
    try:
        url = svc.start_authorization(db_session, "direct", user.id, "/settings/accounts")
        state_value = parse_qs(urlsplit(url).query)["state"][0]
        record = db_session.execute(select(OAuthState).where(OAuthState.state == state_value)).scalar_one()
        assert record.provider == "direct"
        assert record.user_id == user.id
        assert record.redirect_after == "/settings/accounts"
        assert record.used is False
        assert record.expires_at > current[0]

        # Проверка без погашения не помечает state использованным.
        checked = svc.validate_state(db_session, state_value, "direct", consume=False)
        assert checked.state == state_value

        # Чужой провайдер отклоняется.
        with pytest.raises(OAuthError, match="другому сервису"):
            svc.validate_state(db_session, state_value, "metrica")

        checked = svc.validate_state(db_session, state_value, "direct")
        assert checked.used is True
        with pytest.raises(OAuthError, match="уже использована"):
            svc.validate_state(db_session, state_value, "direct")

        with pytest.raises(OAuthError, match="Не передан параметр state"):
            svc.validate_state(db_session, "", "direct")
        with pytest.raises(OAuthError, match="Некорректная ссылка"):
            svc.validate_state(db_session, "no-such-state", "direct")

        # Просроченный state.
        expired_state = svc.create_state(db_session, "metrica", user.id, ttl_minutes=15)
        current[0] = current[0] + timedelta(minutes=16)
        with pytest.raises(OAuthError, match="истёк"):
            svc.validate_state(db_session, expired_state, "metrica")

        with pytest.raises(OAuthError, match="Неизвестный сервис"):
            svc.create_state(db_session, "unknown", user.id)
    finally:
        svc.close()


# ---------------------------------------------------------------------------
# Обмен кода и refresh
# ---------------------------------------------------------------------------


def test_exchange_code_success_and_errors(service, fake):
    tokens = service.exchange_code("direct", "good-code-1")
    assert isinstance(tokens, TokenPayload)
    assert tokens.access_token == "access-good-code-1"
    assert tokens.refresh_token == "refresh-good-code-1"
    assert tokens.expires_in == 3600
    assert "direct:readonly" in tokens.scope
    assert fake.token_requests[-1]["grant_type"] == "authorization_code"

    with pytest.raises(OAuthError, match="Код подтверждения или refresh-токен недействителен") as exc_info:
        service.exchange_code("direct", "bad-code")
    assert exc_info.value.code == "invalid_grant"
    assert exc_info.value.status_code == 400

    with pytest.raises(OAuthError, match="Не передан код подтверждения"):
        service.exchange_code("direct", "")
    with pytest.raises(OAuthError, match="Неизвестный сервис"):
        service.exchange_code("other", "good-code")
    assert service.sleeps == []


def test_exchange_code_requires_client_credentials():
    svc = YandexOAuthService(settings=make_settings(yandex_client_secret=""))
    try:
        with pytest.raises(OAuthError, match="YANDEX_CLIENT_ID"):
            svc.exchange_code("direct", "good-code")
    finally:
        svc.close()


def test_token_request_retries_with_backoff(service, fake):
    fake.token_queue = ["500", "429"]
    tokens = service.exchange_code("direct", "good-code-2")
    assert tokens.access_token == "access-good-code-2"
    # 500 -> 0.5 c, 429 c Retry-After 1.5 -> 1.5 c.
    assert service.sleeps == [0.5, 1.5]

    service.sleeps.clear()
    fake.token_queue = ["network"]
    tokens = service.exchange_code("direct", "good-code-3")
    assert tokens.access_token == "access-good-code-3"
    assert service.sleeps == [0.5]


def test_token_request_exhausts_retries(service, fake):
    fake.token_queue = ["500", "500", "500"]
    with pytest.raises(OAuthError, match="временно недоступен"):
        service.exchange_code("direct", "good-code")
    assert service.sleeps == [0.5, 1.0]


def test_refresh_token_endpoint(service, fake):
    tokens = service.refresh_token("refresh-good-code")
    assert tokens.access_token == "access-refreshed-good-code"
    assert tokens.refresh_token == "refresh-2-good-code"
    assert tokens.expires_in == 7200

    with pytest.raises(OAuthError, match="Нет refresh-токена"):
        service.refresh_token("")
    fake.refresh_fail = True
    with pytest.raises(OAuthError, match="недействителен"):
        service.refresh_token("refresh-good-code")


# ---------------------------------------------------------------------------
# handle_callback, сохранение подключений и аккаунтов
# ---------------------------------------------------------------------------


def test_handle_callback_direct_agency_creates_connection_and_accounts(db_session, service, fake):
    user = make_user(db_session)
    state = service.create_state(db_session, "direct", user.id)

    connection = service.handle_callback(db_session, provider="direct", code="good-code", state=state)

    assert connection.id is not None
    assert connection.provider == "direct"
    assert connection.yandex_login == "agency-login"
    assert connection.status == "active"
    assert connection.connected_by == user.id
    assert connection.last_error is None
    assert connection.expires_at is not None and connection.expires_at > naive_utcnow()

    # Токены хранятся только в зашифрованном виде.
    assert connection.access_token_enc != "access-good-code"
    assert "good-code" not in (connection.refresh_token_enc or "")
    assert decrypt_token(connection.access_token_enc) == "access-good-code"
    assert decrypt_token(connection.refresh_token_enc) == "refresh-good-code"
    assert "direct:readonly" in connection.scope

    accounts = db_session.execute(
        select(AdAccount).where(AdAccount.connection_id == connection.id).order_by(AdAccount.external_id)
    ).scalars().all()
    assert [(a.external_id, a.login, a.name, a.currency) for a in accounts] == [
        ("101", "client-a", "ООО Ромашка", "RUB"),
        ("102", "client-b", "ИП Иванов", "USD"),
    ]

    # Повторное использование state невозможно.
    with pytest.raises(OAuthError, match="уже использована"):
        service.handle_callback(db_session, provider="direct", code="good-code", state=state)
    assert db_session.execute(select(func.count(AdAccount.id))).scalar_one() == 2


def test_handle_callback_direct_non_agency_falls_back_to_clients(db_session, service, fake):
    fake.agency_mode = "client"
    user = make_user(db_session, email="admin2@director.local")
    state = service.create_state(db_session, "direct", user.id)
    connection = service.handle_callback(db_session, provider="direct", code="good-code", state=state)
    accounts = db_session.execute(select(AdAccount).where(AdAccount.connection_id == connection.id)).scalars().all()
    assert len(accounts) == 1
    assert accounts[0].external_id == "555"
    assert accounts[0].login == "direct-login"
    assert accounts[0].name == "direct-login"
    # Логин из userinfo сохранён в подключении.
    assert connection.yandex_login == "agency-login"


def test_handle_callback_direct_falls_back_to_login_when_discovery_fails(db_session, service, fake):
    fake.agency_mode = "client_fail"  # agencyclients -> 52, clients -> error? нет, clients вернёт данные
    # Чтобы оба метода упали, отключим clients-ответ через отдельный транспорт.
    def failing_direct(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.direct.yandex.com":
            return httpx.Response(200, json={"error": {"error_code": 52, "error_string": "Not enough units"}})
        return fake.handler(request)

    user = make_user(db_session, email="admin3@director.local")
    sleeps: list[float] = []
    svc = YandexOAuthService(
        settings=make_settings(yandex_api_max_retries=0),
        transport=httpx.MockTransport(failing_direct),
        sleep=sleeps.append,
    )
    try:
        state = svc.create_state(db_session, "direct", user.id)
        connection = svc.handle_callback(db_session, provider="direct", code="good-code", state=state)
        assert connection.yandex_login == "agency-login"
        # Аккаунт создан по логину из userinfo (fallback).
        accounts = db_session.execute(select(AdAccount).where(AdAccount.connection_id == connection.id)).scalars().all()
        assert [(a.external_id, a.login) for a in accounts] == [("agency-login", "agency-login")]
    finally:
        svc.close()


def test_handle_callback_metrica_creates_connection_and_counters(db_session, service, fake):
    user = make_user(db_session, email="admin-m@director.local")
    state = service.create_state(db_session, "metrica", user.id)
    connection = service.handle_callback(db_session, provider="metrica", code="good-code", state=state)
    assert connection.provider == "metrica"
    assert connection.yandex_login == "agency-login"
    counters = db_session.execute(
        select(MetricaCounter).where(MetricaCounter.connection_id == connection.id).order_by(MetricaCounter.external_id)
    ).scalars().all()
    assert [(c.external_id, c.name, c.site, c.status) for c in counters] == [
        ("42", "Основной сайт", "example.ru", "active"),
        ("43", "Лендинг", "land.example.ru", "active"),
    ]

    # Повторное подключение того же логина обновляет существующее подключение, а не плодит дубли.
    second_state = service.create_state(db_session, "metrica", user.id)
    connection2 = service.handle_callback(db_session, provider="metrica", code="good-code-2", state=second_state)
    assert connection2.id == connection.id
    assert db_session.execute(select(func.count(Connection.id))).scalar_one() == 1
    assert db_session.execute(select(func.count(MetricaCounter.id))).scalar_one() == 2
    db_session.refresh(connection)
    assert decrypt_token(connection.access_token_enc) == "access-good-code-2"


def test_multiple_yandex_accounts_supported(db_session, service, fake):
    user = make_user(db_session, email="admin-multi@director.local")
    state1 = service.create_state(db_session, "direct", user.id)
    conn1 = service.handle_callback(db_session, provider="direct", code="good-one", state=state1)
    state2 = service.create_state(db_session, "direct", user.id)
    conn2 = service.handle_callback(db_session, provider="direct", code="good-second", state=state2)
    assert conn1.id != conn2.id
    assert conn1.yandex_login == "agency-login"
    assert conn2.yandex_login == "second-login"
    connections = db_session.execute(select(Connection).order_by(Connection.id)).scalars().all()
    assert len(connections) == 2
    accounts = db_session.execute(select(AdAccount)).scalars().all()
    assert len(accounts) == 4
    assert {a.connection_id for a in accounts} == {conn1.id, conn2.id}


def test_save_connection_updates_and_preserves_refresh_token(db_session, service):
    conn = service.save_connection(
        db_session, "direct", TokenPayload("acc-1", "ref-1", 3600, "direct:readonly"), yandex_login="login-x"
    )
    assert decrypt_token(conn.access_token_enc) == "acc-1"
    assert decrypt_token(conn.refresh_token_enc) == "ref-1"

    conn2 = service.save_connection(
        db_session, "direct", TokenPayload("acc-2", None, 7200, ""), yandex_login="login-x"
    )
    assert conn2.id == conn.id
    assert decrypt_token(conn2.access_token_enc) == "acc-2"
    # Пустой refresh_token не затирает сохранённый.
    assert decrypt_token(conn2.refresh_token_enc) == "ref-1"
    assert conn2.scope == "direct:readonly"
    assert db_session.execute(select(func.count(Connection.id))).scalar_one() == 1


# ---------------------------------------------------------------------------
# Обновление токенов
# ---------------------------------------------------------------------------


def test_refresh_if_needed_skips_fresh_token_and_refreshes_expired(db_session, service, fake):
    user = make_user(db_session, email="admin-r@director.local")
    state = service.create_state(db_session, "direct", user.id)
    connection = service.handle_callback(db_session, provider="direct", code="good-code", state=state)
    calls_before = len(fake.calls)

    fresh = service.refresh_if_needed(db_session, connection)
    assert fresh.id == connection.id
    assert len(fake.calls) == calls_before  # токен свежий — HTTP-запросов нет

    # Истекающий токен (в пределах margin) обновляется автоматически.
    connection.expires_at = naive_utcnow() + timedelta(seconds=60)
    refreshed = service.refresh_if_needed(db_session, connection)
    assert refreshed.status == "active"
    assert refreshed.last_error is None
    assert refreshed.expires_at > naive_utcnow() + timedelta(minutes=30)
    assert decrypt_token(refreshed.access_token_enc) == "access-refreshed-good-code"
    assert decrypt_token(refreshed.refresh_token_enc) == "refresh-2-good-code"
    assert fake.token_requests[-1]["grant_type"] == "refresh_token"

    # Принудительное обновление.
    count_before_force = len(fake.token_requests)
    service.refresh_if_needed(db_session, refreshed, force=True)
    assert len(fake.token_requests) == count_before_force + 1


def test_refresh_if_needed_failure_marks_connection_error(db_session, service, fake):
    user = make_user(db_session, email="admin-rf@director.local")
    state = service.create_state(db_session, "direct", user.id)
    connection = service.handle_callback(db_session, provider="direct", code="good-code", state=state)
    connection.expires_at = naive_utcnow() - timedelta(minutes=5)
    connection.refresh_token_enc = encrypt_token("bad-refresh")
    db_session.commit()

    with pytest.raises(OAuthError, match="Не удалось обновить токен доступа"):
        service.refresh_if_needed(db_session, connection)
    db_session.refresh(connection)
    assert connection.status == "error"
    assert connection.last_error and "недействителен" in connection.last_error

    # Нет refresh-токена — тоже понятная ошибка.
    connection.refresh_token_enc = None
    db_session.commit()
    with pytest.raises(OAuthError, match="refresh-токен отсутствует"):
        service.refresh_if_needed(db_session, connection, force=True)
    db_session.refresh(connection)
    assert connection.status == "error"
    assert "refresh-токен отсутствует" in (connection.last_error or "")


def test_get_access_token_auto_refreshes(db_session, service, fake):
    user = make_user(db_session, email="admin-at@director.local")
    state = service.create_state(db_session, "direct", user.id)
    connection = service.handle_callback(db_session, provider="direct", code="good-code", state=state)
    assert service.get_access_token(db_session, connection) == "access-good-code"

    connection.expires_at = naive_utcnow() - timedelta(seconds=1)
    db_session.commit()
    assert service.get_access_token(db_session, connection) == "access-refreshed-good-code"
    db_session.refresh(connection)
    assert connection.status == "active"


# ---------------------------------------------------------------------------
# Привязка счётчика, синхронизация списков, отключение
# ---------------------------------------------------------------------------


def test_link_counter_to_ad_account_and_unlink(db_session, service, fake):
    user = make_user(db_session, email="admin-link@director.local")
    state_d = service.create_state(db_session, "direct", user.id)
    direct_conn = service.handle_callback(db_session, provider="direct", code="good-code", state=state_d)
    account = db_session.execute(select(AdAccount).where(AdAccount.connection_id == direct_conn.id)).scalars().first()

    state_m = service.create_state(db_session, "metrica", user.id)
    metrica_conn = service.handle_callback(db_session, provider="metrica", code="good-code", state=state_m)
    counter = db_session.execute(
        select(MetricaCounter).where(MetricaCounter.connection_id == metrica_conn.id).order_by(MetricaCounter.id)
    ).scalars().first()

    goal = MetricaGoal(
        counter_id=counter.id, account_id=None, external_id="111", name="Заявка", is_target=True, is_revenue=False
    )
    db_session.add(goal)
    db_session.commit()

    linked = service.link_counter(db_session, counter.id, account.id)
    assert linked.linked_ad_account_id == account.id
    db_session.refresh(goal)
    assert goal.account_id == account.id

    # Синоним и отвязка.
    unlinked = service.link_counter_to_account(db_session, counter.id, None)
    assert unlinked.linked_ad_account_id is None
    db_session.refresh(goal)
    assert goal.account_id is None

    with pytest.raises(ValueError, match="Счётчик Метрики не найден"):
        service.link_counter(db_session, 99999, account.id)
    with pytest.raises(ValueError, match="Рекламный аккаунт Директа не найден"):
        service.link_counter(db_session, counter.id, 99999)


def test_sync_accounts_adds_new_counters(db_session, service, fake):
    user = make_user(db_session, email="admin-sync@director.local")
    state = service.create_state(db_session, "metrica", user.id)
    connection = service.handle_callback(db_session, provider="metrica", code="good-code", state=state)
    fake.extra_counter = True
    accounts, counters = service.sync_accounts(db_session, connection)
    assert accounts == []
    assert {c.external_id for c in counters} == {"42", "43", "44"}
    total = db_session.execute(
        select(func.count(MetricaCounter.id)).where(MetricaCounter.connection_id == connection.id)
    ).scalar_one()
    assert total == 3

    # Для Директа sync_accounts обновляет список аккаунтов.
    state_d = service.create_state(db_session, "direct", user.id)
    direct_conn = service.handle_callback(db_session, provider="direct", code="good-code", state=state_d)
    accs, cnts = service.sync_accounts(db_session, direct_conn)
    assert {a.external_id for a in accs} == {"101", "102"}
    assert cnts == []


def test_disconnect_removes_connection_tokens_and_children(db_session, service, fake):
    user = make_user(db_session, email="admin-dis@director.local")
    state_d = service.create_state(db_session, "direct", user.id)
    direct_conn = service.handle_callback(db_session, provider="direct", code="good-code", state=state_d)
    account = db_session.execute(select(AdAccount).where(AdAccount.connection_id == direct_conn.id)).scalars().first()
    db_session.add(Campaign(account_id=account.id, external_id="1", name="Кампания"))
    state_m = service.create_state(db_session, "metrica", user.id)
    metrica_conn = service.handle_callback(db_session, provider="metrica", code="good-code", state=state_m)
    counter = db_session.execute(
        select(MetricaCounter).where(MetricaCounter.connection_id == metrica_conn.id)
    ).scalars().first()
    db_session.add(MetricaGoal(counter_id=counter.id, external_id="111", name="Цель"))
    db_session.commit()

    service.disconnect(db_session, direct_conn.id)
    assert db_session.get(Connection, direct_conn.id) is None
    assert db_session.execute(select(func.count(AdAccount.id))).scalar_one() == 0
    assert db_session.execute(select(func.count(Campaign.id))).scalar_one() == 0
    # Подключение Метрики не затронуто.
    assert db_session.get(Connection, metrica_conn.id) is not None

    service.disconnect(db_session, metrica_conn.id)
    assert db_session.execute(select(func.count(Connection.id))).scalar_one() == 0
    assert db_session.execute(select(func.count(MetricaCounter.id))).scalar_one() == 0
    assert db_session.execute(select(func.count(MetricaGoal.id))).scalar_one() == 0

    with pytest.raises(ValueError, match="Подключение не найдено"):
        service.disconnect(db_session, 123456)


# ---------------------------------------------------------------------------
# Безопасное представление
# ---------------------------------------------------------------------------


def test_public_connection_view_never_exposes_tokens(db_session, service, fake):
    user = make_user(db_session, email="admin-view@director.local")
    state = service.create_state(db_session, "direct", user.id)
    connection = service.handle_callback(db_session, provider="direct", code="good-code", state=state)
    view = service.public_view(connection)
    assert view == connection_to_dict(connection)
    forbidden = {"access_token", "refresh_token", "access_token_enc", "refresh_token_enc", "token"}
    assert forbidden.isdisjoint(view.keys())
    serialized = json.dumps(view, ensure_ascii=False)
    assert "access-good-code" not in serialized
    assert "refresh-good-code" not in serialized
    assert connection.access_token_enc not in serialized
    assert view["provider"] == "direct"
    assert view["provider_label"] == "Яндекс Директ"
    assert view["yandex_login"] == "agency-login"
    assert view["has_refresh_token"] is True
    assert view["status"] == "active"
    assert view["token_status"] == "active"

    connection.expires_at = naive_utcnow() - timedelta(hours=1)
    expired_view = connection_to_dict(connection)
    assert expired_view["is_expired"] is True
    assert expired_view["token_status"] == "expired"
