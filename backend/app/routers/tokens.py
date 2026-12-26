from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import select

from ..config import get_settings
from ..deps import AdminUser, DbSession
from ..models import ApiToken, ApiTokenUsage, User
from ..security import generate_api_token
from ..timeutil import naive_utcnow

router = APIRouter(prefix="/api/api-tokens", tags=["api-tokens"])


def _token_dict(token: ApiToken, creator: str | None = None) -> dict:
    return {
        "id": token.id,
        "name": token.name,
        "token_prefix": token.token_prefix,
        "created_by": creator,
        "created_at": token.created_at.isoformat() if token.created_at else None,
        "last_used_at": token.last_used_at.isoformat() if token.last_used_at else None,
        "revoked_at": token.revoked_at.isoformat() if token.revoked_at else None,
        "is_active": token.is_active,
        "status": "active" if token.is_active else "revoked",
        "request_count": token.request_count,
    }


class TokenCreate(BaseModel):
    name: str = Field(min_length=2, max_length=120)


@router.get("")
def list_tokens(_: AdminUser, db: DbSession) -> dict:
    tokens = list(db.scalars(select(ApiToken).order_by(ApiToken.id.desc())))
    users = {u.id: (u.full_name or u.email) for u in db.scalars(select(User))}
    usage_rows = list(db.scalars(select(ApiTokenUsage).order_by(ApiTokenUsage.id.desc()).limit(30)))
    token_names = {t.id: t.name for t in tokens}
    return {
        "tokens": [_token_dict(t, users.get(t.created_by)) for t in tokens],
        "usage": [
            {
                "id": u.id,
                "token_id": u.token_id,
                "token_name": token_names.get(u.token_id, f"#{u.token_id}"),
                "method": u.method,
                "path": u.path,
                "status_code": u.status_code,
                "created_at": u.created_at.isoformat() if u.created_at else None,
            }
            for u in usage_rows
        ],
        "rate_limit_per_minute": get_settings().api_rate_limit_per_minute,
    }


@router.post("", status_code=status.HTTP_201_CREATED)
def create_token(payload: TokenCreate, admin: AdminUser, db: DbSession) -> dict:
    name = payload.name.strip()
    if len(name) < 2:
        raise HTTPException(status_code=422, detail="Укажите название токена (минимум 2 символа).")
    plain, token_hash, prefix = generate_api_token()
    token = ApiToken(
        name=name,
        token_hash=token_hash,
        token_prefix=prefix,
        created_by=admin.id,
        is_active=True,
    )
    db.add(token)
    db.commit()
    db.refresh(token)
    return {
        "token": plain,
        "item": _token_dict(token, admin.full_name or admin.email),
        "message": "Токен создан. Скопируйте его сейчас — повторно он показан не будет.",
    }


@router.delete("/{token_id}")
def revoke_token(token_id: int, _: AdminUser, db: DbSession) -> dict:
    token = db.get(ApiToken, token_id)
    if token is None:
        raise HTTPException(status_code=404, detail="Токен не найден.")
    if not token.is_active:
        return {"ok": True, "message": "Токен уже отозван."}
    token.is_active = False
    token.revoked_at = naive_utcnow()
    db.commit()
    return {"ok": True, "message": "Токен отозван. Запросы с ним больше не принимаются."}


@router.get("/usage")
def token_usage(_: AdminUser, db: DbSession, limit: int = Query(default=50, ge=1, le=200)) -> dict:
    rows = list(db.scalars(select(ApiTokenUsage).order_by(ApiTokenUsage.id.desc()).limit(limit)))
    token_names = {t.id: t.name for t in db.scalars(select(ApiToken))}
    return {
        "usage": [
            {
                "id": u.id,
                "token_id": u.token_id,
                "token_name": token_names.get(u.token_id, f"#{u.token_id}"),
                "method": u.method,
                "path": u.path,
                "status_code": u.status_code,
                "created_at": u.created_at.isoformat() if u.created_at else None,
            }
            for u in rows
        ]
    }
