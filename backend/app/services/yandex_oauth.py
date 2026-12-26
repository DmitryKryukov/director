"""OAuth-подключение аккаунтов Яндекс Директа и Яндекс Метрики.

Поток:
1. ``start_authorization`` / ``create_state`` + ``build_authorize_url`` —
   формируем одноразовый ``state`` (таблица ``oauth_states``) и ссылку на
   страницу авторизации Яндекса.
2. ``handle_callback`` — проверяем ``state`` (одноразовость, срок действия),
   обмениваем ``code`` на токены, шифруем их (``token_crypto.encrypt_token``)
   и сохраняем ``Connection``; сразу получаем список логинов/клиентов Директа
   или счётчиков Метрики.
3. ``refresh_if_needed`` — автоматически обновляем access-токен по
   refresh-токену с запасом по времени.
4. ``link_counter`` — привязываем счётчик Метрики к рекламному аккаунту
   (``MetricaCounter.linked_ad_account_id``).
5. ``disconnect`` — удаляем подключение вместе с токенами и дочерними
   аккаунтами/счётчиками.

Токены никогда не покидают сервер: наружу отдаётся только результат
``connection_to_dict`` без зашифрованных/расшифрованных значений.
"""

from __future__ import annotations

import logging
import secrets
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import httpx
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from ..config import Settings, get_settings
from ..models import AdAccount, Connection, MetricaCounter, MetricaGoal, OAuthState
from ..timeutil import naive_utcnow
from .connector_common import bulk_upsert
from .direct_client import DirectApiClient, DirectApiError
from .metrica_client import MetricaApiClient, MetricaApiError
from .token_crypto import decrypt_token, encrypt_token

logger = logging.getLogger(__name__)

OAUTH_PROVIDERS: tuple[str, ...] = ("direct", "metrica")
PROVIDER_LABELS: dict[str, str] = {
    "direct": "Яндекс Директ",
    "metrica": "Яндекс Метрика",
}
DEFAULT_SCOPES: dict[str, str] = {
    "direct": "direct:readonly",
    "metrica": "metrika:read",
}

YANDEX_USERINFO_URL = "https://login.yandex.ru/info"
STATE_TTL_MINUTES = 15
REFRESH_MARGIN_SECONDS = 300


class OAuthError(Exception):
    """Ошибка OAuth-потока с понятным пользователю русским сообщением."""

    def __init__(self, message: str, *, code: str = "", status_code: int | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.status_code = status_code

    def __str__(self) -> str:  # pragma: no cover - тривиально
        return self.message


@dataclass
class TokenPayload:
    """Ответ токен-эндпоинта Яндекса (не сериализуется наружу)."""

    access_token: str
    refresh_token: str | None = None
    expires_in: int | None = None
    scope: str = ""
    token_type: str = "bearer"


@dataclass
class DirectAccountInfo:
    """Краткие сведения о клиенте/логине Директа для сохранения в AdAccount."""

    external_id: str
    login: str
    name: str = ""
    currency: str = "RUB"
    client_type: str = ""


def _validate_provider(provider: str) -> str:
    normalized = (provider or "").strip().lower()
    if normalized not in OAUTH_PROVIDERS:
        raise OAuthError(
            f"Неизвестный сервис для подключения: «{provider}». Доступны: Яндекс Директ и Яндекс Метрика."
        )
    return normalized


def generate_state() -> str:
    """Случайный одноразовый state (URL-safe, ≤ 64 символов)."""
    return secrets.token_urlsafe(32)


def build_authorize_url(
    provider: str,
    state: str | None = None,
    *,
    settings: Settings | None = None,
    scopes: Mapping[str, str] | None = None,
) -> str:
    """Собирает URL страницы авторизации Яндекса для провайдера ``direct``/``metrica``."""
    provider = _validate_provider(provider)
    settings = settings or get_settings()
    if not settings.yandex_client_id:
        raise OAuthError("Не настроен OAuth-клиент Яндекса: не задан YANDEX_CLIENT_ID.")
    scope_map = {**DEFAULT_SCOPES, **(dict(scopes) if scopes else {})}
    scope = scope_map.get(provider, DEFAULT_SCOPES[provider])
    params = {
        "response_type": "code",
        "client_id": settings.yandex_client_id,
        "redirect_uri": settings.yandex_redirect_uri,
        "scope": scope,
        "state": state or generate_state(),
    }
    base = settings.yandex_oauth_authorize_url
    parts = urlsplit(base)
    query = dict(parse_qsl(parts.query))
    query.update(params)
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))


class YandexOAuthService:
    """Сервис OAuth-потока Яндекса с инъекцией HTTP-клиента для тестов."""

    def __init__(
        self,
        *,
        settings: Settings | None = None,
        transport: httpx.BaseTransport | None = None,
        client: httpx.Client | None = None,
        sleep: Callable[[float], None] = time.sleep,
        now: Callable[[], datetime] = naive_utcnow,
        scopes: Mapping[str, str] | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self._sleep = sleep
        self._now = now
        self._scopes = {**DEFAULT_SCOPES, **(dict(scopes) if scopes else {})}
        self._transport = transport
        self._owns_client = client is None
        if client is not None:
            self._client = client
        else:
            self._client = httpx.Client(
                timeout=float(self.settings.yandex_api_timeout_seconds),
                transport=transport,
            )

    # ------------------------------------------------------------------ infra

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def __enter__(self) -> YandexOAuthService:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def _current_time(self) -> datetime:
        value = self._now()
        if value.tzinfo is not None:
            value = value.astimezone(UTC).replace(tzinfo=None)
        return value

    def _backoff_delay(self, attempt: int, response: httpx.Response | None = None) -> float:
        base = float(self.settings.yandex_api_backoff_seconds)
        delay = min(base * (2 ** attempt), 60.0)
        if response is not None:
            retry_after = response.headers.get("Retry-After")
            if retry_after:
                try:
                    delay = max(float(retry_after), 0.0)
                except ValueError:
                    pass
        return delay

    # -------------------------------------------------------------- authorize

    def authorize_url(self, provider: str, state: str | None = None) -> str:
        """URL авторизации Яндекса (с переданным или сгенерированным state)."""
        return build_authorize_url(provider, state, settings=self.settings, scopes=self._scopes)

    def create_state(
        self,
        session: Session,
        provider: str,
        user_id: int,
        redirect_after: str = "/settings",
        ttl_minutes: int = STATE_TTL_MINUTES,
    ) -> str:
        """Создаёт одноразовый state в таблице OAuthState и возвращает его значение."""
        provider = _validate_provider(provider)
        now = self._current_time()
        state_value = generate_state()
        record = OAuthState(
            state=state_value,
            provider=provider,
            user_id=user_id,
            redirect_after=redirect_after or "/settings",
            used=False,
            created_at=now,
            expires_at=now + timedelta(minutes=max(1, int(ttl_minutes))),
        )
        session.add(record)
        session.commit()
        return state_value

    def validate_state(
        self,
        session: Session,
        state: str | None,
        provider: str | None = None,
        *,
        consume: bool = True,
    ) -> OAuthState:
        """Проверяет state: существует, не использован, не истёк, тот же провайдер.

        При ``consume=True`` помечает state использованным (одноразовость).
        """
        if not state:
            raise OAuthError("Не передан параметр state. Начните подключение заново.")
        record = session.execute(select(OAuthState).where(OAuthState.state == state)).scalar_one_or_none()
        if record is None:
            raise OAuthError("Некорректная ссылка авторизации. Начните подключение заново.")
        if provider is not None and record.provider != _validate_provider(provider):
            raise OAuthError("Ссылка авторизации относится к другому сервису. Начните подключение заново.")
        if record.used:
            raise OAuthError("Ссылка авторизации уже использована. Начните подключение заново.")
        now = self._current_time()
        if record.expires_at is not None and record.expires_at <= now:
            raise OAuthError("Срок действия ссылки авторизации истёк. Начните подключение заново.")
        if consume:
            record.used = True
            session.commit()
        return record

    def start_authorization(
        self,
        session: Session,
        provider: str,
        user_id: int,
        redirect_after: str = "/settings",
        ttl_minutes: int = STATE_TTL_MINUTES,
    ) -> str:
        """Создаёт state и возвращает готовый URL авторизации Яндекса."""
        state = self.create_state(session, provider, user_id, redirect_after, ttl_minutes)
        return self.authorize_url(provider, state)

    # ------------------------------------------------------------ token HTTP

    @staticmethod
    def _parse_token_payload(data: Mapping[str, Any]) -> TokenPayload:
        access_token = data.get("access_token")
        if not access_token:
            raise OAuthError("Яндекс не вернул токен доступа. Попробуйте подключение ещё раз.")
        refresh_token = data.get("refresh_token")
        expires_in_raw = data.get("expires_in")
        try:
            expires_in = int(expires_in_raw) if expires_in_raw is not None else None
        except (TypeError, ValueError):
            expires_in = None
        scope_raw = data.get("scope")
        if isinstance(scope_raw, (list, tuple)):
            scope = " ".join(str(item) for item in scope_raw)
        else:
            scope = str(scope_raw or "")
        return TokenPayload(
            access_token=str(access_token),
            refresh_token=str(refresh_token) if refresh_token else None,
            expires_in=expires_in,
            scope=scope,
            token_type=str(data.get("token_type") or "bearer"),
        )

    @staticmethod
    def _map_token_error(error: str, description: str) -> OAuthError:
        error = (error or "").strip()
        description = (description or "").strip()
        mapping = {
            "invalid_grant": "Код подтверждения или refresh-токен недействителен либо истёк. Начните подключение заново.",
            "invalid_client": "Неверные данные OAuth-приложения Яндекса (client_id или client_secret).",
            "unauthorized_client": "OAuth-приложение Яндекса не имеет доступа к этому способу авторизации.",
            "redirect_uri_mismatch": "Redirect URI не совпадает с настроенным в OAuth-приложении Яндекса.",
            "expired_token": "Срок действия токена истёк. Переподключите аккаунт.",
            "insufficient_scope": "Приложению Яндекса не хватает прав доступа. Проверьте разрешения приложения.",
        }
        message = mapping.get(error)
        if message is None:
            message = "Яндекс отклонил запрос авторизации"
            if description:
                message += f": {description}"
            elif error:
                message += f" ({error})"
            message += "."
        elif description and error not in {"invalid_client", "redirect_uri_mismatch"}:
            message += f" ({description})"
        return OAuthError(message, code=error)

    def _post_token(self, data: Mapping[str, str]) -> TokenPayload:
        url = self.settings.yandex_oauth_token_url
        headers = {"Accept": "application/json", "Content-Type": "application/x-www-form-urlencoded"}
        attempts = max(0, int(self.settings.yandex_api_max_retries)) + 1
        last_error: OAuthError | None = None
        for attempt in range(attempts):
            try:
                response = self._client.post(url, data=dict(data), headers=headers)
            except httpx.HTTPError as exc:
                last_error = OAuthError(
                    f"Не удалось соединиться с сервером авторизации Яндекса: {exc}. Проверьте подключение к интернету."
                )
                if attempt + 1 < attempts:
                    delay = self._backoff_delay(attempt)
                    if delay > 0:
                        self._sleep(delay)
                    continue
                raise last_error from exc

            status = response.status_code
            if status == 429 or status >= 500:
                last_error = OAuthError(
                    "Сервер авторизации Яндекса временно недоступен. Повторите попытку позже.",
                    status_code=status,
                )
                if attempt + 1 < attempts:
                    delay = self._backoff_delay(attempt, response)
                    if delay > 0:
                        self._sleep(delay)
                    continue
                raise last_error

            try:
                payload = response.json()
            except ValueError:
                payload = None
            if isinstance(payload, Mapping) and payload.get("error"):
                err = self._map_token_error(
                    str(payload.get("error") or ""),
                    str(payload.get("error_description") or ""),
                )
                err.status_code = status
                raise err
            if status >= 400:
                raise OAuthError(
                    f"Яндекс отклонил запрос авторизации (HTTP {status}). Попробуйте ещё раз.",
                    status_code=status,
                )
            if not isinstance(payload, Mapping):
                last_error = OAuthError("Некорректный ответ сервиса авторизации Яндекса.")
                if attempt + 1 < attempts:
                    delay = self._backoff_delay(attempt, response)
                    if delay > 0:
                        self._sleep(delay)
                    continue
                raise last_error
            return self._parse_token_payload(payload)
        assert last_error is not None  # pragma: no cover
        raise last_error

    def _require_client_credentials(self) -> tuple[str, str]:
        client_id = self.settings.yandex_client_id
        client_secret = self.settings.yandex_client_secret
        if not client_id or not client_secret:
            raise OAuthError(
                "Не настроен OAuth-клиент Яндекса: проверьте YANDEX_CLIENT_ID и YANDEX_CLIENT_SECRET."
            )
        return client_id, client_secret

    def exchange_code(self, provider: str, code: str) -> TokenPayload:
        """Обменивает код подтверждения на access/refresh-токены."""
        _validate_provider(provider)
        if not code:
            raise OAuthError("Не передан код подтверждения Яндекса. Начните подключение заново.")
        client_id, client_secret = self._require_client_credentials()
        return self._post_token(
            {
                "grant_type": "authorization_code",
                "code": code,
                "client_id": client_id,
                "client_secret": client_secret,
            }
        )

    def refresh_token(self, refresh_token: str) -> TokenPayload:
        """Обновляет токены по refresh-токену."""
        if not refresh_token:
            raise OAuthError("Нет refresh-токена для обновления доступа. Переподключите аккаунт.")
        client_id, client_secret = self._require_client_credentials()
        return self._post_token(
            {
                "grant_type": "refresh_token",
                "refresh_token": refresh_token,
                "client_id": client_id,
                "client_secret": client_secret,
            }
        )

    # ------------------------------------------------------------- discovery

    def get_user_info(self, access_token: str) -> dict[str, Any]:
        """Данные пользователя Яндекса (логин) по access-токену."""
        headers = {"Authorization": f"OAuth {access_token}", "Accept": "application/json"}
        attempts = max(0, int(self.settings.yandex_api_max_retries)) + 1
        last_error: OAuthError | None = None
        for attempt in range(attempts):
            try:
                response = self._client.get(YANDEX_USERINFO_URL, params={"format": "json"}, headers=headers)
            except httpx.HTTPError as exc:
                last_error = OAuthError(f"Не удалось получить данные пользователя Яндекса: {exc}.")
                if attempt + 1 < attempts:
                    delay = self._backoff_delay(attempt)
                    if delay > 0:
                        self._sleep(delay)
                    continue
                raise last_error from exc
            if response.status_code == 429 or response.status_code >= 500:
                last_error = OAuthError(
                    "Сервис Яндекса временно недоступен при получении данных пользователя. Повторите попытку позже.",
                    status_code=response.status_code,
                )
                if attempt + 1 < attempts:
                    delay = self._backoff_delay(attempt, response)
                    if delay > 0:
                        self._sleep(delay)
                    continue
                raise last_error
            if response.status_code >= 400:
                raise OAuthError(
                    "Не удалось получить данные пользователя Яндекса. Проверьте права токена.",
                    status_code=response.status_code,
                )
            try:
                payload = response.json()
            except ValueError:
                raise OAuthError("Некорректный ответ сервиса Яндекса при получении данных пользователя.") from None
            return dict(payload) if isinstance(payload, Mapping) else {}
        assert last_error is not None  # pragma: no cover
        raise last_error

    def discover_direct_accounts(self, access_token: str, fallback_login: str = "") -> list[DirectAccountInfo]:
        """Список логинов/клиентов Директа, доступных токену.

        Сначала пробуем ``agencyclients.get`` (агентские аккаунты), затем
        ``clients.get`` (обычный аккаунт). Если оба метода недоступны, но
        известен логин пользователя — возвращаем один аккаунт по логину.
        """
        client = DirectApiClient(
            access_token,
            client=self._client,
            settings=self.settings,
            sleep=self._sleep,
            timeout=float(self.settings.yandex_api_timeout_seconds),
        )
        accounts: list[DirectAccountInfo] = []
        first_error: DirectApiError | None = None
        try:
            clients = client.get_agency_clients()
            for item in clients:
                login = str(item.get("Login") or "")
                client_id = item.get("ClientId")
                info = item.get("ClientInfo") if isinstance(item.get("ClientInfo"), Mapping) else {}
                name = str(info.get("Name") or item.get("Name") or login)
                external_id = str(client_id or login)
                if not external_id:
                    continue
                accounts.append(
                    DirectAccountInfo(
                        external_id=external_id,
                        login=login,
                        name=name,
                        currency=str(item.get("Currency") or "RUB"),
                        client_type=str(item.get("Type") or ""),
                    )
                )
        except DirectApiError as exc:
            first_error = exc
            logger.info("agencyclients.get недоступен, пробуем clients.get: %s", exc.message)

        if not accounts:
            try:
                info_item = client.get_client_info()
            except DirectApiError as exc:
                first_error = first_error or exc
                info_item = {}
            if info_item:
                login = str(info_item.get("Login") or fallback_login or "")
                external_id = str(info_item.get("ClientId") or login)
                if external_id:
                    accounts.append(
                        DirectAccountInfo(
                            external_id=external_id,
                            login=login,
                            name=str(info_item.get("Name") or login),
                            currency=str(info_item.get("Currency") or "RUB"),
                            client_type=str(info_item.get("Type") or ""),
                        )
                    )

        if not accounts and fallback_login:
            accounts.append(
                DirectAccountInfo(
                    external_id=fallback_login,
                    login=fallback_login,
                    name=fallback_login,
                )
            )
        if not accounts:
            message = "Не удалось получить список аккаунтов Директа."
            if first_error is not None:
                message = f"{message} {first_error.message}"
            raise OAuthError(message)
        return accounts

    def discover_metrica_counters(self, access_token: str) -> list[dict[str, Any]]:
        """Список счётчиков Метрики, доступных токену."""
        client = MetricaApiClient(
            access_token,
            client=self._client,
            settings=self.settings,
            sleep=self._sleep,
            timeout=float(self.settings.yandex_api_timeout_seconds),
        )
        try:
            return client.get_counters()
        except MetricaApiError as exc:
            raise OAuthError(f"Не удалось получить список счётчиков Метрики. {exc.message}") from exc

    # -------------------------------------------------------------- storage

    def save_connection(
        self,
        session: Session,
        provider: str,
        tokens: TokenPayload,
        *,
        user_id: int | None = None,
        yandex_login: str = "",
        scope: str = "",
        connection_id: int | None = None,
        commit: bool = True,
    ) -> Connection:
        """Сохраняет/обновляет Connection с зашифрованными токенами."""
        provider = _validate_provider(provider)
        now = self._current_time()
        expires_at = (
            now + timedelta(seconds=int(tokens.expires_in)) if tokens.expires_in is not None else None
        )
        access_enc = encrypt_token(tokens.access_token)
        refresh_enc = encrypt_token(tokens.refresh_token) if tokens.refresh_token else None
        if access_enc is None:  # pragma: no cover - защита от None
            raise OAuthError("Не удалось зашифровать токен доступа.")
        effective_scope = tokens.scope or scope

        connection: Connection | None = None
        if connection_id is not None:
            connection = session.get(Connection, connection_id)
            if connection is None:
                raise OAuthError("Подключение для обновления не найдено.")
            if connection.provider != provider:
                raise OAuthError("Подключение относится к другому сервису.")
        elif yandex_login:
            connection = session.execute(
                select(Connection)
                .where(Connection.provider == provider, Connection.yandex_login == yandex_login)
                .order_by(Connection.id)
                .limit(1)
            ).scalar_one_or_none()

        if connection is not None:
            connection.access_token_enc = access_enc
            if refresh_enc is not None:
                connection.refresh_token_enc = refresh_enc
            connection.expires_at = expires_at
            if effective_scope:
                connection.scope = effective_scope
            if yandex_login and not connection.yandex_login:
                connection.yandex_login = yandex_login
            if user_id is not None:
                connection.connected_by = user_id
            connection.status = "active"
            connection.last_error = None
            connection.updated_at = now
        else:
            connection = Connection(
                provider=provider,
                yandex_login=yandex_login or "",
                access_token_enc=access_enc,
                refresh_token_enc=refresh_enc,
                expires_at=expires_at,
                scope=effective_scope,
                status="active",
                last_error=None,
                connected_by=user_id,
            )
            session.add(connection)
        session.flush()
        if commit:
            session.commit()
            session.refresh(connection)
        return connection

    def _upsert_ad_accounts(
        self, session: Session, connection_id: int, accounts: Sequence[DirectAccountInfo]
    ) -> list[AdAccount]:
        if not accounts:
            return []
        rows = [
            {
                "connection_id": connection_id,
                "external_id": acc.external_id,
                "login": acc.login,
                "name": acc.name,
                "currency": acc.currency or "RUB",
                "status": "active",
            }
            for acc in accounts
        ]
        bulk_upsert(
            session,
            AdAccount,
            rows,
            conflict_cols=["connection_id", "external_id"],
            update_cols=["login", "name", "currency", "status"],
        )
        external_ids = [acc.external_id for acc in accounts]
        return list(
            session.execute(
                select(AdAccount).where(
                    AdAccount.connection_id == connection_id,
                    AdAccount.external_id.in_(external_ids),
                ).order_by(AdAccount.id).execution_options(populate_existing=True)
            ).scalars()
        )

    def _upsert_metrica_counters(
        self, session: Session, connection_id: int, counters: Sequence[Mapping[str, Any]]
    ) -> list[MetricaCounter]:
        rows: list[dict[str, Any]] = []
        for counter in counters:
            counter_id = counter.get("id")
            if counter_id is None:
                continue
            site2 = counter.get("site2") if isinstance(counter.get("site2"), Mapping) else {}
            site = str(counter.get("site") or site2.get("site") or "")
            rows.append(
                {
                    "connection_id": connection_id,
                    "external_id": str(counter_id),
                    "name": str(counter.get("name") or ""),
                    "site": site[:255],
                    "status": str(counter.get("status") or "active").strip().lower()[:24] or "active",
                }
            )
        if not rows:
            return []
        bulk_upsert(
            session,
            MetricaCounter,
            rows,
            conflict_cols=["connection_id", "external_id"],
            update_cols=["name", "site", "status"],
        )
        external_ids = [row["external_id"] for row in rows]
        return list(
            session.execute(
                select(MetricaCounter).where(
                    MetricaCounter.connection_id == connection_id,
                    MetricaCounter.external_id.in_(external_ids),
                ).order_by(MetricaCounter.id).execution_options(populate_existing=True)
            ).scalars()
        )

    def handle_callback(
        self,
        session: Session,
        *,
        provider: str,
        code: str,
        state: str,
        user_id: int | None = None,
    ) -> Connection:
        """Завершает OAuth: проверяет state, меняет код на токены, сохраняет подключение.

        Сразу после подключения получает доступные логины Директа или счётчики
        Метрики. Возвращает Connection (токены — только в зашифрованном виде).
        """
        provider = _validate_provider(provider)
        state_record = self.validate_state(session, state, provider, consume=True)
        effective_user_id = state_record.user_id if state_record.user_id is not None else user_id
        tokens = self.exchange_code(provider, code)

        yandex_login = ""
        try:
            user_info = self.get_user_info(tokens.access_token)
            yandex_login = str(user_info.get("login") or "")
        except OAuthError as exc:
            logger.info("Не удалось получить логин пользователя Яндекса: %s", exc.message)

        if provider == "direct":
            try:
                accounts = self.discover_direct_accounts(tokens.access_token, fallback_login=yandex_login)
            except OAuthError:
                if not yandex_login:
                    raise
                accounts = []
            if not yandex_login and accounts:
                yandex_login = accounts[0].login
            connection = self.save_connection(
                session,
                provider,
                tokens,
                user_id=effective_user_id,
                yandex_login=yandex_login,
                commit=False,
            )
            if accounts:
                self._upsert_ad_accounts(session, connection.id, accounts)
            session.commit()
            session.refresh(connection)
            return connection

        counters = self.discover_metrica_counters(tokens.access_token)
        connection = self.save_connection(
            session,
            provider,
            tokens,
            user_id=effective_user_id,
            yandex_login=yandex_login,
            commit=False,
        )
        if counters:
            self._upsert_metrica_counters(session, connection.id, counters)
        session.commit()
        session.refresh(connection)
        return connection

    def sync_accounts(
        self, session: Session, connection: Connection
    ) -> tuple[list[AdAccount], list[MetricaCounter]]:
        """Обновляет список логинов Директа / счётчиков Метрики для подключения."""
        access_token = self.get_access_token(session, connection)
        if connection.provider == "direct":
            try:
                accounts = self.discover_direct_accounts(
                    access_token, fallback_login=connection.yandex_login or ""
                )
            except OAuthError as exc:
                connection.last_error = exc.message
                session.commit()
                raise
            result_accounts = self._upsert_ad_accounts(session, connection.id, accounts)
            connection.last_error = None
            session.commit()
            return result_accounts, []

        try:
            counters = self.discover_metrica_counters(access_token)
        except OAuthError as exc:
            connection.last_error = exc.message
            session.commit()
            raise
        result_counters = self._upsert_metrica_counters(session, connection.id, counters)
        connection.last_error = None
        session.commit()
        return [], result_counters

    # ---------------------------------------------------------- tokens/refresh

    def refresh_if_needed(
        self,
        session: Session,
        connection: Connection,
        *,
        force: bool = False,
        margin_seconds: int = REFRESH_MARGIN_SECONDS,
    ) -> Connection:
        """Обновляет access-токен, если срок его действия подходит к концу.

        При ошибке обновления помечает подключение статусом ``error`` с
        понятным сообщением и поднимает :class:`OAuthError`.
        """
        now = self._current_time()
        expires_at = connection.expires_at
        needs_refresh = force
        if expires_at is None:
            needs_refresh = needs_refresh or bool(connection.refresh_token_enc)
        elif expires_at <= now + timedelta(seconds=max(0, margin_seconds)):
            needs_refresh = True
        if not needs_refresh:
            return connection

        if not connection.refresh_token_enc:
            message = "Срок действия токена истёк, а refresh-токен отсутствует. Переподключите аккаунт."
            connection.status = "error"
            connection.last_error = message
            session.commit()
            raise OAuthError(message)

        try:
            refresh_value = decrypt_token(connection.refresh_token_enc)
            tokens = self.refresh_token(refresh_value or "")
        except (OAuthError, ValueError) as exc:
            message = exc.message if isinstance(exc, OAuthError) else str(exc)
            connection.status = "error"
            connection.last_error = message
            session.commit()
            raise OAuthError(f"Не удалось обновить токен доступа: {message}") from exc

        connection.access_token_enc = encrypt_token(tokens.access_token) or connection.access_token_enc
        if tokens.refresh_token:
            connection.refresh_token_enc = encrypt_token(tokens.refresh_token)
        if tokens.expires_in is not None:
            connection.expires_at = now + timedelta(seconds=int(tokens.expires_in))
        elif tokens.expires_in is None:
            connection.expires_at = None
        if tokens.scope:
            connection.scope = tokens.scope
        connection.status = "active"
        connection.last_error = None
        connection.updated_at = now
        session.commit()
        session.refresh(connection)
        return connection

    def get_access_token(self, session: Session, connection: Connection) -> str:
        """Возвращает расшифрованный действующий access-токен (серверное использование)."""
        self.refresh_if_needed(session, connection)
        try:
            token = decrypt_token(connection.access_token_enc)
        except ValueError as exc:
            raise OAuthError(str(exc)) from exc
        if not token:
            raise OAuthError("Токен доступа отсутствует. Переподключите аккаунт.")
        return token

    # ---------------------------------------------------------------- linking

    def link_counter(
        self, session: Session, counter_id: int, ad_account_id: int | None
    ) -> MetricaCounter:
        """Привязывает счётчик Метрики к рекламному аккаунту Директа (или отвязывает)."""
        counter = session.get(MetricaCounter, counter_id)
        if counter is None:
            raise ValueError("Счётчик Метрики не найден.")
        if ad_account_id is not None:
            account = session.get(AdAccount, ad_account_id)
            if account is None:
                raise ValueError("Рекламный аккаунт Директа не найден.")
        counter.linked_ad_account_id = ad_account_id
        counter.updated_at = self._current_time()
        session.execute(
            update(MetricaGoal)
            .where(MetricaGoal.counter_id == counter.id)
            .values(account_id=ad_account_id)
        )
        session.commit()
        session.refresh(counter)
        return counter

    def link_counter_to_account(
        self, session: Session, counter_id: int, ad_account_id: int | None
    ) -> MetricaCounter:
        """Синоним :meth:`link_counter`."""
        return self.link_counter(session, counter_id, ad_account_id)

    # ------------------------------------------------------------- disconnect

    def disconnect(self, session: Session, connection_id: int) -> None:
        """Отключает подключение: удаляет Connection, токены, аккаунты и счётчики."""
        connection = session.get(Connection, connection_id)
        if connection is None:
            raise ValueError("Подключение не найдено.")
        # Явно затираем токены перед удалением, чтобы они не остались в памяти/логах.
        connection.access_token_enc = ""
        connection.refresh_token_enc = None
        session.delete(connection)
        session.commit()

    # ------------------------------------------------------------- public view

    @staticmethod
    def public_view(connection: Connection, *, now: datetime | None = None) -> dict[str, Any]:
        """Безопасное представление подключения для API/UI (без токенов)."""
        return connection_to_dict(connection, now=now)


def connection_to_dict(connection: Connection, *, now: datetime | None = None) -> dict[str, Any]:
    """Безопасные поля подключения для отдачи в API/UI.

    Никогда не включает ``access_token_enc`` / ``refresh_token_enc`` и не
    расшифровывает токены.
    """
    current = now or naive_utcnow()
    if current.tzinfo is not None:
        current = current.astimezone(UTC).replace(tzinfo=None)
    expires_at = connection.expires_at
    is_expired = bool(expires_at is not None and expires_at <= current)
    if connection.status == "active":
        token_status = "expired" if is_expired else "active"
    else:
        token_status = connection.status or "unknown"
    return {
        "id": connection.id,
        "provider": connection.provider,
        "provider_label": PROVIDER_LABELS.get(connection.provider, connection.provider),
        "yandex_login": connection.yandex_login or "",
        "status": connection.status,
        "token_status": token_status,
        "scope": connection.scope or "",
        "last_error": connection.last_error,
        "connected_by": connection.connected_by,
        "expires_at": expires_at.isoformat() if expires_at is not None else None,
        "is_expired": is_expired,
        "has_refresh_token": bool(connection.refresh_token_enc),
        "created_at": connection.created_at.isoformat() if connection.created_at is not None else None,
        "updated_at": connection.updated_at.isoformat() if connection.updated_at is not None else None,
    }
