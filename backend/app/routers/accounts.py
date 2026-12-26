from __future__ import annotations

from fastapi import APIRouter, HTTPException
from sqlalchemy import select

from ..config import get_settings
from ..deps import AdminUser, CurrentUser, DbSession
from ..models import AdAccount, Connection, MetricaCounter

router = APIRouter(prefix="/api/accounts", tags=["accounts"])


def _account_dict(account: AdAccount, connection: Connection | None) -> dict:
    return {
        "id": account.id,
        "external_id": account.external_id,
        "name": account.name,
        "login": account.login,
        "currency": account.currency,
        "status": account.status,
        "connection_status": connection.status if connection else "active",
        "connection_login": connection.yandex_login if connection else "",
        "last_synced_at": account.last_synced_at.isoformat() if account.last_synced_at else None,
        "created_at": account.created_at.isoformat() if account.created_at else None,
    }


def _counter_dict(counter: MetricaCounter) -> dict:
    return {
        "id": counter.id,
        "external_id": counter.external_id,
        "name": counter.name,
        "site": counter.site,
        "status": counter.status,
        "linked_account_id": counter.linked_ad_account_id,
        "last_synced_at": counter.last_synced_at.isoformat() if counter.last_synced_at else None,
    }


@router.get("")
def list_accounts(_: CurrentUser, db: DbSession) -> dict:
    settings = get_settings()
    accounts = list(db.scalars(select(AdAccount).order_by(AdAccount.id)))
    counters = list(db.scalars(select(MetricaCounter).order_by(MetricaCounter.id)))
    connections = {c.id: c for c in db.scalars(select(Connection))}
    return {
        "accounts": [_account_dict(a, connections.get(a.connection_id)) for a in accounts],
        "counters": [_counter_dict(c) for c in counters],
        "oauth": {
            "demo_mode": settings.demo_mode,
            "configured": bool(settings.yandex_client_id and settings.yandex_client_secret),
        },
    }


@router.delete("/{account_id}")
def disconnect_account(account_id: int, _: AdminUser, db: DbSession) -> dict:
    account = db.get(AdAccount, account_id)
    if account is None:
        raise HTTPException(status_code=404, detail="Аккаунт не найден.")
    connection = db.get(Connection, account.connection_id)
    linked_counters = list(
        db.scalars(select(MetricaCounter).where(MetricaCounter.linked_ad_account_id == account.id))
    )
    counter_connection_ids = {c.connection_id for c in linked_counters}
    for counter in linked_counters:
        db.delete(counter)
    db.delete(account)
    db.flush()
    if connection is not None:
        remaining = db.scalars(select(AdAccount).where(AdAccount.connection_id == connection.id)).all()
        if not remaining:
            db.delete(connection)
    for conn_id in counter_connection_ids:
        conn = db.get(Connection, conn_id)
        if conn is not None:
            remaining_counters = db.scalars(
                select(MetricaCounter).where(MetricaCounter.connection_id == conn_id)
            ).all()
            if not remaining_counters:
                db.delete(conn)
    db.commit()
    return {"ok": True, "message": "Аккаунт отключён, сохранённые OAuth-токены удалены."}
