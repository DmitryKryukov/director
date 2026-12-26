from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Any

from sqlalchemy import delete, insert
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session


def bulk_upsert(
    session: Session,
    model: type,
    rows: Sequence[dict[str, Any]],
    conflict_cols: Sequence[str],
    update_cols: Sequence[str] | None = None,
    chunk_size: int = 1500,
) -> int:
    """Portable idempotent upsert (SQLite and PostgreSQL)."""
    if not rows:
        return 0
    table = model.__table__
    dialect = session.get_bind().dialect.name
    insert_fn = sqlite_insert if dialect == "sqlite" else pg_insert
    if update_cols is None:
        first = rows[0]
        update_cols = [c for c in first.keys() if c not in conflict_cols and c != "id"]
    total = 0
    for i in range(0, len(rows), chunk_size):
        chunk = [dict(r) for r in rows[i : i + chunk_size]]
        stmt = insert_fn(table).values(chunk)
        if update_cols:
            stmt = stmt.on_conflict_do_update(
                index_elements=list(conflict_cols),
                set_={c: getattr(stmt.excluded, c) for c in update_cols},
            )
        else:
            stmt = stmt.on_conflict_do_nothing(index_elements=list(conflict_cols))
        session.execute(stmt)
        total += len(chunk)
    return total


def bulk_insert(session: Session, model: type, rows: Iterable[dict[str, Any]], chunk_size: int = 2000) -> int:
    table = model.__table__
    total = 0
    chunk: list[dict[str, Any]] = []
    for row in rows:
        chunk.append(dict(row))
        if len(chunk) >= chunk_size:
            session.execute(insert(table), chunk)
            total += len(chunk)
            chunk = []
    if chunk:
        session.execute(insert(table), chunk)
        total += len(chunk)
    return total


def delete_rows(session: Session, model: type, *conditions) -> int:
    table = model.__table__
    result = session.execute(delete(table).where(*conditions))
    return int(result.rowcount or 0)
