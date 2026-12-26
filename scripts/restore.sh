#!/usr/bin/env bash
# Восстановление PostgreSQL для Director из бэкапа, созданного scripts/backup.sh.
#
# Использование:
#   ./scripts/restore.sh <путь_к_файлу.sql.gz> [--yes]
#
# Переменные окружения:
#   COMPOSE_FILE — compose-файл (по умолчанию docker-compose.prod.yml)
#   POSTGRES_USER / POSTGRES_DB — реквизиты БД (по умолчанию director / director)
#
# Порядок действий (скрипт делает шаги 2–4, шаг 1 — вручную):
#   1. Остановите backend, чтобы планировщик и API не писали в БД:
#        docker compose -f docker-compose.prod.yml stop backend
#   2. Запустите восстановление:
#        ./scripts/restore.sh backups/director-YYYYMMDD-HHMMSS.sql.gz
#   3. Поднимите backend (при необходимости примените миграции: alembic upgrade head):
#        docker compose -f docker-compose.prod.yml start backend
#   4. Проверьте healthcheck и логи:
#        docker compose -f docker-compose.prod.yml ps
#        docker compose -f docker-compose.prod.yml logs --tail=100 backend
#
# ВНИМАНИЕ: бэкап содержит DROP ... IF EXISTS для объектов БД, поэтому текущие
# данные в целевой БД будут перезаписаны. Перед восстановлением сделайте свежий бэкап.
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

if [ $# -lt 1 ] || [ "$1" = "-h" ] || [ "$1" = "--help" ]; then
    echo "Использование: $0 <путь_к_бэкапу.sql.gz> [--yes]"
    echo "Пример:        $0 backups/director-20261226-031700.sql.gz"
    exit 1
fi

BACKUP_FILE="$1"
ASSUME_YES="${2:-}"
ASSUME_YES="${FORCE_YES:-$ASSUME_YES}"

COMPOSE_FILE="${COMPOSE_FILE:-docker-compose.prod.yml}"
DB_USER="${POSTGRES_USER:-director}"
DB_NAME="${POSTGRES_DB:-director}"

if [ -f .env ]; then
    ENV_DB_USER="$(grep -E '^POSTGRES_USER=' .env | tail -n 1 | cut -d= -f2- | tr -d '"' | tr -d "'" || true)"
    ENV_DB_NAME="$(grep -E '^POSTGRES_DB=' .env | tail -n 1 | cut -d= -f2- | tr -d '"' | tr -d "'" || true)"
    [ -n "${ENV_DB_USER}" ] && DB_USER="${ENV_DB_USER}"
    [ -n "${ENV_DB_NAME}" ] && DB_NAME="${ENV_DB_NAME}"
fi

if [ ! -f "$BACKUP_FILE" ]; then
    echo "ОШИБКА: файл бэкапа не найден: $BACKUP_FILE" >&2
    exit 1
fi

if ! gzip -t "$BACKUP_FILE"; then
    echo "ОШИБКА: файл повреждён или не является gzip-архивом: $BACKUP_FILE" >&2
    exit 1
fi

if [ "$ASSUME_YES" != "--yes" ] && [ "$ASSUME_YES" != "1" ]; then
    echo "Восстановление перезапишет данные в БД '$DB_NAME' (пользователь '$DB_USER')."
    printf "Продолжить? [y/N]: "
    read -r ANSWER
    case "$ANSWER" in
        y|Y|yes|YES|д|Д|да|ДА) ;;
        *) echo "Отменено."; exit 0 ;;
    esac
fi

echo "[$(date '+%Y-%m-%d %H:%M:%S')] Восстановление БД '$DB_NAME' из $BACKUP_FILE ..."

# psql выполняется внутри контейнера db; ON_ERROR_STOP=1 прерывает восстановление при ошибке
gunzip -c "$BACKUP_FILE" | docker compose -f "$COMPOSE_FILE" exec -T db \
    psql -v ON_ERROR_STOP=1 -U "$DB_USER" -d "$DB_NAME"

echo "[$(date '+%Y-%m-%d %H:%M:%S')] Восстановление завершено."
echo "Запустите backend: docker compose -f $COMPOSE_FILE start backend"
echo "Проверьте здоровье: curl -fsS http://localhost/health"
