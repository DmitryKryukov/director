#!/usr/bin/env bash
# Резервное копирование PostgreSQL для Director.
#
# Использование:
#   ./scripts/backup.sh [каталог_бэкапов]
#
# Переменные окружения:
#   COMPOSE_FILE            — compose-файл (по умолчанию docker-compose.prod.yml)
#   BACKUP_DIR              — каталог бэкапов (по умолчанию ./backups)
#   BACKUP_RETENTION_DAYS   — сколько дней хранить копии (по умолчанию 14)
#   POSTGRES_USER / POSTGRES_DB — реквизиты БД (по умолчанию director / director)
#
# Пример для cron (ежедневно в 03:17):
#   17 3 * * * cd /opt/director && ./scripts/backup.sh >> /var/log/director-backup.log 2>&1
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

COMPOSE_FILE="${COMPOSE_FILE:-docker-compose.prod.yml}"
BACKUP_DIR="${1:-${BACKUP_DIR:-$ROOT_DIR/backups}}"
RETENTION_DAYS="${BACKUP_RETENTION_DAYS:-14}"
DB_USER="${POSTGRES_USER:-director}"
DB_NAME="${POSTGRES_DB:-director}"

# Подхватываем POSTGRES_USER / POSTGRES_DB из .env, если они там заданы
if [ -f .env ]; then
    ENV_DB_USER="$(grep -E '^POSTGRES_USER=' .env | tail -n 1 | cut -d= -f2- | tr -d '"' | tr -d "'" || true)"
    ENV_DB_NAME="$(grep -E '^POSTGRES_DB=' .env | tail -n 1 | cut -d= -f2- | tr -d '"' | tr -d "'" || true)"
    [ -n "${ENV_DB_USER}" ] && DB_USER="${ENV_DB_USER}"
    [ -n "${ENV_DB_NAME}" ] && DB_NAME="${ENV_DB_NAME}"
fi

if [ ! -f "$COMPOSE_FILE" ]; then
    echo "ОШИБКА: compose-файл не найден: $COMPOSE_FILE (запускайте скрипт из корня репозитория)" >&2
    exit 1
fi

mkdir -p "$BACKUP_DIR"

STAMP="$(date +%Y%m%d-%H%M%S)"
BACKUP_FILE="$BACKUP_DIR/director-$STAMP.sql.gz"
TMP_FILE="$BACKUP_FILE.tmp"

cleanup() {
    rm -f "$TMP_FILE"
}
trap cleanup EXIT

echo "[$(date '+%Y-%m-%d %H:%M:%S')] Бэкап БД '$DB_NAME' (пользователь '$DB_USER') -> $BACKUP_FILE"

# pg_dump через unix-сокет внутри контейнера db; --clean --if-exists упрощают восстановление
docker compose -f "$COMPOSE_FILE" exec -T db \
    pg_dump -U "$DB_USER" -d "$DB_NAME" --clean --if-exists --no-owner --no-privileges \
    | gzip -9 > "$TMP_FILE"

if [ ! -s "$TMP_FILE" ]; then
    echo "ОШИБКА: файл бэкапа пуст, копия не создана" >&2
    exit 1
fi

# Проверяем целостность gzip-потока
gzip -t "$TMP_FILE"

mv "$TMP_FILE" "$BACKUP_FILE"
trap - EXIT

SIZE="$(du -h "$BACKUP_FILE" | cut -f1)"
echo "[$(date '+%Y-%m-%d %H:%M:%S')] Готово: $BACKUP_FILE ($SIZE)"

# Ротация: удаляем копии старше RETENTION_DAYS дней
DELETED="$(find "$BACKUP_DIR" -maxdepth 1 -type f -name 'director-*.sql.gz' -mtime "+$((RETENTION_DAYS - 1))" -print -delete | wc -l | tr -d ' ')"
echo "[$(date '+%Y-%m-%d %H:%M:%S')] Ротация: удалено старых копий (старше $RETENTION_DAYS дн.): $DELETED"
