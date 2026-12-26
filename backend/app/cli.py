"""Command line utilities for Director backend.

Usage examples:
    python -m app.cli seed --demo
    python -m app.cli seed --demo --reset
    python -m app.cli create-user --email analyst@company.ru --password 'StrongPass123' --name 'Аналитик' --role user
    python -m app.cli export-openapi ../docs/openapi.json
    python -m app.cli run-sync --type manual --days 14
    python -m app.cli recompute
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date, timedelta
from pathlib import Path

from sqlalchemy import select, text

from .config import get_settings
from .db import Base, get_engine, get_session_factory, reset_db_state
from .models import User
from .security import hash_password
from .timeutil import today_msk


def _ensure_schema() -> None:
    from .main import run_migrations

    run_migrations()


def cmd_seed(args: argparse.Namespace) -> int:
    from .demo_data import seed_demo

    if args.reset:
        engine = get_engine()
        Base.metadata.drop_all(engine)
        with engine.begin() as conn:
            conn.execute(text("DROP TABLE IF EXISTS alembic_version"))
        reset_db_state()
        _ensure_schema()
    else:
        _ensure_schema()
    session = get_session_factory()()
    try:
        if args.reset:
            # Drop cleared users too; ensure_seed_users recreates demo accounts.
            pass
        info = seed_demo(session, today=today_msk(), reset_account_data=args.reset)
        print(f"Демо-данные готовы: аккаунт #{info['account_id']}, счётчик #{info['counter_id']}, дата {info['today']}")
    finally:
        session.close()
    return 0


def cmd_create_user(args: argparse.Namespace) -> int:
    _ensure_schema()
    session = get_session_factory()()
    try:
        email = args.email.strip().lower()
        existing = session.scalars(select(User).where(User.email == email)).first()
        if existing is not None:
            print(f"Пользователь {email} уже существует.", file=sys.stderr)
            return 1
        if len(args.password) < 8:
            print("Пароль должен содержать не менее 8 символов.", file=sys.stderr)
            return 1
        if args.role not in ("admin", "user"):
            print("Роль должна быть admin или user.", file=sys.stderr)
            return 1
        user = User(
            email=email,
            full_name=args.name.strip(),
            password_hash=hash_password(args.password),
            role=args.role,
            is_active=True,
        )
        session.add(user)
        session.commit()
        print(f"Пользователь создан: {email} ({args.role}).")
    finally:
        session.close()
    return 0


def cmd_export_openapi(args: argparse.Namespace) -> int:
    from .main import app

    target = Path(args.path).resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    schema = app.openapi()
    target.write_text(json.dumps(schema, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"OpenAPI спецификация сохранена: {target}")
    return 0


def cmd_run_sync(args: argparse.Namespace) -> int:
    _ensure_schema()
    from .services.sync_service import create_run, run_sync

    session = get_session_factory()()
    try:
        today = today_msk()
        end = today - timedelta(days=1)
        if args.type == "full_reload":
            start = today - timedelta(days=730)
            job_type = "full_reload"
        else:
            days = args.days or int(get_settings().sync_default_days)
            start = date.fromisoformat(args.date_from) if args.date_from else today - timedelta(days=days)
            end = date.fromisoformat(args.date_to) if args.date_to else end
            job_type = args.type
        run = create_run(session, job_type=job_type, period_start=start, period_end=end, details={"steps": []})
        run_id = run.id
    finally:
        session.close()
    run_sync(get_session_factory(), run_id)
    session = get_session_factory()()
    try:
        from .models import SyncRun

        run = session.get(SyncRun, run_id)
        print(f"Запуск #{run_id}: {run.status}, прогресс {run.progress}%, этап «{run.stage}»")
        if run.error_message:
            print(run.error_message, file=sys.stderr)
        return 0 if run.status == "success" else 1
    finally:
        session.close()


def cmd_recompute(args: argparse.Namespace) -> int:
    _ensure_schema()
    from .models import AdAccount
    from .services.associated import compute_associated_conversions
    from .services.insights_engine import run_insights
    from .services.mart import rebuild_marts
    from .services.weekly import generate_weekly_summary

    today = today_msk()
    session = get_session_factory()()
    try:
        result = rebuild_marts(session, full=True)
        session.commit()
        for account in session.scalars(select(AdAccount)):
            compute_associated_conversions(session, account.id, today - timedelta(days=730), today - timedelta(days=1))
            run_insights(session, account.id, today=today)
            generate_weekly_summary(session, account.id, today=today)
            session.commit()
        print(f"Пересчёт завершён: витрины {result}.")
    finally:
        session.close()
    return 0


def cmd_visit_chains(args: argparse.Namespace) -> int:
    _ensure_schema()
    from .services import visit_chains as vc

    session = get_session_factory()()
    try:
        if not hasattr(vc, "load_fixture_chains"):
            print("В модуле visit_chains нет функции load_fixture_chains.", file=sys.stderr)
            return 1
        rows = vc.load_fixture_chains(args.fixture)
        print(f"Загружено строк из фикстуры: {len(rows)}")
    finally:
        session.close()
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="director", description="CLI сервиса Director")
    sub = parser.add_subparsers(dest="command", required=True)

    p_seed = sub.add_parser("seed", help="Создать схему и демо-данные")
    p_seed.add_argument("--demo", action="store_true", help="Заполнить демо-данными (по умолчанию)")
    p_seed.add_argument("--reset", action="store_true", help="Полностью пересоздать схему и данные")
    p_seed.set_defaults(func=cmd_seed)

    p_user = sub.add_parser("create-user", help="Создать пользователя")
    p_user.add_argument("--email", required=True)
    p_user.add_argument("--password", required=True)
    p_user.add_argument("--name", default="")
    p_user.add_argument("--role", default="user", choices=["admin", "user"])
    p_user.set_defaults(func=cmd_create_user)

    p_admin = sub.add_parser("create-admin", help="Создать администратора")
    p_admin.add_argument("--email", required=True)
    p_admin.add_argument("--password", required=True)
    p_admin.add_argument("--name", default="Администратор")
    p_admin.set_defaults(func=cmd_create_user, role="admin")

    p_openapi = sub.add_parser("export-openapi", help="Сохранить OpenAPI JSON")
    p_openapi.add_argument("path", nargs="?", default="docs/openapi.json")
    p_openapi.set_defaults(func=cmd_export_openapi)

    p_sync = sub.add_parser("run-sync", help="Запустить синхронизацию вручную")
    p_sync.add_argument("--type", default="manual", choices=["manual", "daily", "full_reload"])
    p_sync.add_argument("--days", type=int, default=None)
    p_sync.add_argument("--date-from", default=None)
    p_sync.add_argument("--date-to", default=None)
    p_sync.set_defaults(func=cmd_run_sync)

    p_recompute = sub.add_parser("recompute", help="Пересчитать витрины, выводы и недельную динамику")
    p_recompute.set_defaults(func=cmd_recompute)

    p_chains = sub.add_parser("visit-chains", help="Прототип загрузки цепочек визитов из фикстуры")
    p_chains.add_argument("--fixture", required=True)
    p_chains.set_defaults(func=cmd_visit_chains)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
