"""Yandex OAuth endpoints (T-005)."""

from __future__ import annotations

import logging
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import RedirectResponse
from pydantic import BaseModel
from sqlalchemy import select

from ..config import get_settings
from ..deps import AdminUser, CurrentUser, DbSession
from ..models import Connection, OAuthState
from ..services.yandex_oauth import OAuthError, YandexOAuthService

logger = logging.getLogger("director.oauth")
router = APIRouter(prefix="/api/oauth", tags=["oauth"])

PROVIDERS = ("direct", "metrica")


def _validate_provider(provider: str) -> str:
    if provider not in PROVIDERS:
        raise HTTPException(status_code=404, detail="Неизвестный провайдер. Доступны direct и metrica.")
    return provider


def _configured() -> bool:
    settings = get_settings()
    return bool(settings.yandex_client_id and settings.yandex_client_secret)


@router.get("/status")
def oauth_status(_: CurrentUser, db: DbSession) -> dict:
    settings = get_settings()
    connections = list(db.scalars(select(Connection).order_by(Connection.id)))
    return {
        "configured": _configured(),
        "demo_mode": settings.demo_mode,
        "providers": [
            {"key": "direct", "label": "Яндекс Директ"},
            {"key": "metrica", "label": "Яндекс Метрика"},
        ],
        "connections": [
            {
                "id": c.id,
                "provider": c.provider,
                "yandex_login": c.yandex_login,
                "status": c.status,
                "last_error": c.last_error,
                "updated_at": c.updated_at.isoformat() if c.updated_at else None,
            }
            for c in connections
        ],
    }


@router.get("/{provider}/start")
def oauth_start(provider: str, admin: AdminUser, db: DbSession, redirect_after: str = Query(default="/settings")) -> dict:
    _validate_provider(provider)
    settings = get_settings()
    if not _configured():
        if settings.demo_mode:
            raise HTTPException(
                status_code=400,
                detail=(
                    "Подключение через Яндекс OAuth не настроено: задайте YANDEX_CLIENT_ID и YANDEX_CLIENT_SECRET в окружении. "
                    "Сейчас сервис работает в демо-режиме с демо-аккаунтом."
                ),
            )
        raise HTTPException(
            status_code=503,
            detail="OAuth-приложение Яндекса не настроено. Укажите YANDEX_CLIENT_ID и YANDEX_CLIENT_SECRET.",
        )
    service = YandexOAuthService()
    try:
        authorize_url = service.start_authorization(
            db, provider=provider, user_id=admin.id, redirect_after=redirect_after or "/settings"
        )
    except OAuthError as exc:
        raise HTTPException(status_code=400, detail=exc.message) from exc
    finally:
        service.close()
    return {"authorize_url": authorize_url, "provider": provider, "demo_mode": settings.demo_mode}


@router.get("/callback")
def oauth_callback(
    db: DbSession,
    code: str | None = Query(default=None),
    state: str | None = Query(default=None),
    error: str | None = Query(default=None),
    error_description: str | None = Query(default=None),
) -> RedirectResponse:
    settings = get_settings()
    frontend = settings.frontend_url.rstrip("/")

    def redirect(params: str) -> RedirectResponse:
        return RedirectResponse(url=f"{frontend}/settings?{params}", status_code=302)

    if error:
        message = error_description or "Яндекс отклонил запрос авторизации. Попробуйте ещё раз."
        return redirect(f"oauth=error&message={quote(message)}")
    if not code or not state:
        return redirect(f"oauth=error&message={quote('Не передан код авторизации. Начните подключение заново.')}")
    state_record = db.scalars(select(OAuthState).where(OAuthState.state == state)).first()
    provider = state_record.provider if state_record else "direct"
    service = YandexOAuthService()
    try:
        service.handle_callback(db, provider=provider, code=code, state=state)
        return redirect(f"oauth=success&provider={provider}")
    except OAuthError as exc:
        db.rollback()
        logger.warning("OAuth callback failed: %s", exc.message)
        return redirect(f"oauth=error&message={quote(exc.message)}")
    except Exception:  # noqa: BLE001
        db.rollback()
        logger.exception("Unexpected OAuth callback error")
        return redirect(f"oauth=error&message={quote('Не удалось завершить подключение. Попробуйте ещё раз или обратитесь к администратору.')}")
    finally:
        service.close()


class LinkCounterRequest(BaseModel):
    counter_id: int
    account_id: int


@router.post("/link-counter")
def link_counter(payload: LinkCounterRequest, admin: AdminUser, db: DbSession) -> dict:
    service = YandexOAuthService()
    try:
        counter = service.link_counter(db, payload.counter_id, payload.account_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    finally:
        service.close()
    return {"ok": True, "counter_id": counter.id, "account_id": counter.linked_ad_account_id}


@router.post("/connections/{connection_id}/refresh")
def refresh_connection(connection_id: int, admin: AdminUser, db: DbSession) -> dict:
    connection = db.get(Connection, connection_id)
    if connection is None:
        raise HTTPException(status_code=404, detail="Подключение не найдено.")
    service = YandexOAuthService()
    try:
        connection = service.refresh_if_needed(db, connection, force=True)
    except OAuthError as exc:
        raise HTTPException(status_code=400, detail=exc.message) from exc
    finally:
        service.close()
    return {"ok": True, "status": connection.status, "expires_at": connection.expires_at.isoformat() if connection.expires_at else None}
