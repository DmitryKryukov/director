from __future__ import annotations

import re

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from ..deps import AdminUser, DbSession
from ..models import User
from ..security import hash_password
from ..timeutil import naive_utcnow

router = APIRouter(prefix="/api/users", tags=["users"])

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
ROLES = {"admin", "user"}


def _public(user: User) -> dict:
    return {
        "id": user.id,
        "email": user.email,
        "full_name": user.full_name,
        "role": user.role,
        "is_active": user.is_active,
        "created_at": user.created_at.isoformat() if user.created_at else None,
        "updated_at": user.updated_at.isoformat() if user.updated_at else None,
    }


class UserCreate(BaseModel):
    email: str = Field(max_length=255)
    full_name: str = Field(default="", max_length=255)
    password: str = Field(min_length=8, max_length=200)
    role: str = Field(default="user")


class UserUpdate(BaseModel):
    full_name: str | None = Field(default=None, max_length=255)
    role: str | None = None
    is_active: bool | None = None


class PasswordReset(BaseModel):
    new_password: str = Field(min_length=8, max_length=200)


def _validate_role(role: str) -> str:
    if role not in ROLES:
        raise HTTPException(status_code=422, detail="Роль должна быть «admin» или «user».")
    return role


@router.get("")
def list_users(_: AdminUser, db: DbSession) -> dict:
    users = list(db.scalars(select(User).order_by(User.id)))
    return {"users": [_public(u) for u in users]}


@router.post("", status_code=status.HTTP_201_CREATED)
def create_user(payload: UserCreate, _: AdminUser, db: DbSession) -> dict:
    email = payload.email.strip().lower()
    if not EMAIL_RE.match(email):
        raise HTTPException(status_code=422, detail="Укажите корректный адрес электронной почты, например name@company.ru.")
    role = _validate_role(payload.role)
    if db.scalars(select(User).where(User.email == email)).first() is not None:
        raise HTTPException(status_code=409, detail="Пользователь с таким адресом уже существует.")
    user = User(
        email=email,
        full_name=payload.full_name.strip(),
        password_hash=hash_password(payload.password),
        role=role,
        is_active=True,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return {"user": _public(user)}


@router.patch("/{user_id}")
def update_user(user_id: int, payload: UserUpdate, admin: AdminUser, db: DbSession) -> dict:
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="Пользователь не найден.")
    if payload.role is not None:
        _validate_role(payload.role)
    if payload.full_name is not None:
        user.full_name = payload.full_name.strip()
    if payload.is_active is not None and payload.is_active != user.is_active:
        if not payload.is_active:
            if user.id == admin.id:
                raise HTTPException(status_code=400, detail="Нельзя деактивировать собственную учётную запись.")
            if user.role == "admin":
                active_admins = db.scalar(
                    select(func.count()).select_from(User).where(User.role == "admin", User.is_active.is_(True))
                )
                if active_admins and active_admins <= 1:
                    raise HTTPException(status_code=400, detail="Нельзя деактивировать последнего активного администратора.")
        user.is_active = payload.is_active
    if payload.role is not None and payload.role != user.role:
        if user.role == "admin" and payload.role != "admin":
            active_admins = db.scalar(
                select(func.count()).select_from(User).where(User.role == "admin", User.is_active.is_(True))
            )
            if active_admins and active_admins <= 1 and user.is_active:
                raise HTTPException(status_code=400, detail="Нельзя снять роль с последнего активного администратора.")
        user.role = payload.role
    user.updated_at = naive_utcnow()
    db.commit()
    db.refresh(user)
    return {"user": _public(user)}


@router.post("/{user_id}/reset-password")
def reset_password(user_id: int, payload: PasswordReset, _: AdminUser, db: DbSession) -> dict:
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="Пользователь не найден.")
    user.password_hash = hash_password(payload.new_password)
    user.updated_at = naive_utcnow()
    db.commit()
    return {"ok": True, "message": "Пароль обновлён. Сообщите новый пароль пользователю."}
