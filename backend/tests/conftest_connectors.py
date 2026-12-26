"""Общие тестовые фикстуры и фабрики для тестов коннекторов.

Файл не называется ``conftest.py``, чтобы не конфликтовать с общим conftest
других наборов тестов. Тестовые модули импортируют отсюда ``db_session``
(pytest-фикстура) и фабричные функции.
"""

from __future__ import annotations

from collections.abc import Generator

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker

import app.models  # noqa: F401 - регистрация всех таблиц в Base.metadata
from app.db import Base
from app.models import AdAccount, Connection, MetricaCounter, User
from app.security import hash_password


@pytest.fixture()
def db_session() -> Generator[Session, None, None]:
    """In-memory SQLite с включёнными внешними ключами и всей схемой."""
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        future=True,
    )

    @event.listens_for(engine, "connect")
    def _enable_foreign_keys(dbapi_connection, _connection_record):  # pragma: no cover - driver hook
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=True, expire_on_commit=False, future=True)
    session = factory()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def make_user(session: Session, email: str = "admin@director.local") -> User:
    user = User(
        email=email,
        full_name="Администратор",
        password_hash=hash_password("Admin12345!"),
        role="admin",
        is_active=True,
    )
    session.add(user)
    session.commit()
    session.refresh(user)
    return user


def make_connection(
    session: Session,
    *,
    provider: str = "direct",
    yandex_login: str = "test-login",
    user_id: int | None = None,
) -> Connection:
    connection = Connection(
        provider=provider,
        yandex_login=yandex_login,
        access_token_enc="encrypted-access",
        refresh_token_enc="encrypted-refresh",
        status="active",
        connected_by=user_id,
    )
    session.add(connection)
    session.commit()
    session.refresh(connection)
    return connection


def make_ad_account(
    session: Session,
    connection: Connection,
    *,
    external_id: str = "101",
    login: str = "client-a",
    name: str = "Клиент А",
) -> AdAccount:
    account = AdAccount(
        connection_id=connection.id,
        external_id=external_id,
        login=login,
        name=name,
        currency="RUB",
        status="active",
    )
    session.add(account)
    session.commit()
    session.refresh(account)
    return account


def make_counter(
    session: Session,
    connection: Connection,
    *,
    external_id: str = "42",
    name: str = "Счётчик",
    linked_ad_account_id: int | None = None,
) -> MetricaCounter:
    counter = MetricaCounter(
        connection_id=connection.id,
        external_id=external_id,
        name=name,
        site="example.ru",
        status="active",
        linked_ad_account_id=linked_ad_account_id,
    )
    session.add(counter)
    session.commit()
    session.refresh(counter)
    return counter
