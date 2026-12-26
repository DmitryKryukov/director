# Развёртывание на сервере/VPS

Инструкция описывает развёртывание Director с нуля на чистом сервере (Ubuntu 22.04/24.04, Debian 12 или аналог) через `docker-compose.prod.yml`, а также эксплуатацию: миграции, healthchecks, бэкапы, обновления, логи, HTTPS и планировщик.

## 1. Требования

- **Сервер/VPS:** минимум 2 vCPU, 4 ГБ RAM, 40+ ГБ SSD (для истории за 2 года и бэкапов; при 100 тыс. визитов/сутки и хранении сырых цепочек визитов — от 80 ГБ).
- **ОС:** Linux x86_64 с установленными Docker Engine 24+ и Docker Compose v2 (`docker compose`).
- **Сеть:** открытые входящие порты 80 и 443 (HTTP/HTTPS) и SSH; порт PostgreSQL (5432) и backend (8000) наружу **не открываются**.
- **Домен** (желательно): например `director.example.ru`, A-запись на IP сервера.
- **Доступы заказчика для реальных данных:** OAuth-приложение Яндекса (client id/secret), тестовый аккаунт Директа, счётчик Метрики с пакетом Метрика Про. Без них сервис работает в демо-режиме.

## 2. Подготовка сервера

```bash
# Обновление системы
sudo apt-get update && sudo apt-get upgrade -y

# Установка Docker Engine и compose-плагина (официальный скрипт)
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker "$USER"
newgrp docker

# Проверка
docker --version
docker compose version
```

Для файрвола достаточно оставить открытыми 22 (SSH), 80 и 443. Например, для UFW:

```bash
sudo ufw allow OpenSSH
sudo ufw allow 80/tcp
sudo ufw allow 443/tcp
sudo ufw enable
```

Часовой пояс хоста может быть любым: приложение и контейнеры используют `TZ=Europe/Moscow` и `TIMEZONE=Europe/Moscow` (см. ниже).

## 3. Получение кода и настройка `.env`

```bash
sudo mkdir -p /opt/director && sudo chown "$USER":"$USER" /opt/director
cd /opt/director
git clone <адрес-репозитория> .
# либо распакуйте архив с релизом в /opt/director

cp .env.example .env
chmod 600 .env
```

Отредактируйте `.env` (минимум — секреты и боевые адреса):

```dotenv
APP_ENV=production
TIMEZONE=Europe/Moscow

# Сгенерируйте случайные значения: openssl rand -hex 32
SECRET_KEY=<случайная_строка_64_символа>
TOKEN_ENCRYPTION_KEY=<случайная_строка_64_символа>

# Обязателен для docker-compose.prod.yml. Задайте ДО первого запуска!
POSTGRES_DB=director
POSTGRES_USER=director
POSTGRES_PASSWORD=<надёжный_пароль_БД>

# Первый администратор — смените пароль!
ADMIN_EMAIL=admin@<ваш-домен>
ADMIN_PASSWORD=<надёжный_пароль_администратора>
ADMIN_NAME=Администратор

# Реальный режим (если есть доступы Яндекса) или демо-режим
DEMO_MODE=false
SEED_DEMO_ON_STARTUP=false

# OAuth-приложение Яндекса
YANDEX_CLIENT_ID=<client_id>
YANDEX_CLIENT_SECRET=<client_secret>
YANDEX_REDIRECT_URI=https://director.example.ru/api/oauth/callback
FRONTEND_URL=https://director.example.ru
CORS_ORIGINS=https://director.example.ru

# Публичный URL должен быть HTTPS; HTTP_PORT — см. раздел про HTTPS
# HTTP_PORT=127.0.0.1:8080
```

Важные замечания:

- **`DATABASE_URL` в `.env` для prod можно не менять**: `docker-compose.prod.yml` сам подставляет `postgresql+psycopg://<POSTGRES_USER>:<POSTGRES_PASSWORD>@db:5432/<POSTGRES_DB>`. Если вы всё же задаёте `DATABASE_URL` явно, используйте хост `db`.
- **`POSTGRES_PASSWORD`** используется контейнером `db` и подставляется в `DATABASE_URL` для backend, поэтому выбирайте пароль без символов `@ : / ? # %` (безопасно: буквы, цифры, дефис). Если сменить пароль после первого запуска (когда том `pgdata` уже инициализирован), PostgreSQL продолжит ждать старый пароль: смените его в БД командой `ALTER USER director WITH PASSWORD '<новый_пароль>';` и продублируйте в `.env`.
- **`TOKEN_ENCRYPTION_KEY`**: смена ключа делает ранее сохранённые OAuth-токены нечитаемыми — придётся переподключить аккаунты Яндекса.
- **`DEMO_MODE=true`** допустим для демонстрационного стенда без доступов Яндекса; для боевой работы с реальными аккаунтами — `DEMO_MODE=false`, `SEED_DEMO_ON_STARTUP=false`. Демо-учётки при этом не должны использоваться с паролями по умолчанию.
- **`HTTP_PORT`** (по умолчанию `80`) — публикация frontend-контейнера. При использовании reverse proxy на том же хосте задайте `HTTP_PORT=127.0.0.1:8080` (см. § 11).
- Секреты храните только в `.env` на сервере (права `600`), не в git и не в compose-файлах.

## 4. Первый запуск

```bash
cd /opt/director
docker compose -f docker-compose.prod.yml up -d --build
```

Что происходит:

1. Собираются образы: `backend` (`python:3.12-slim`, зависимости + код) и `frontend` (multi-stage `node:20-alpine` → `nginx:1.27-alpine`).
2. Стартует `db` (PostgreSQL 16) с томом `pgdata`; healthcheck `pg_isready` должен стать `healthy`. Порт 5432 наружу не публикуется.
3. После здоровья `db` стартует `backend`. Его команда по умолчанию: `sh -c "alembic upgrade head && uvicorn app.main:app --host 0.0.0.0 --port 8000"` — **миграции применяются автоматически при старте**, затем запускаются API и планировщик синхронизации. Healthcheck проверяет `GET http://127.0.0.1:8000/health` (200).
4. После здоровья `backend` стартует `frontend` (nginx): раздаёт SPA, проксирует `/api/`, `/v1/`, `/health` на `backend:8000`. Наружу публикуется только он.
5. Все сервисы имеют `restart: unless-stopped` и ротацию логов Docker (`json-file`, 10 МБ × 5 файлов).

## 5. Проверка после запуска

```bash
cd /opt/director

# Состояние сервисов: db, backend, frontend должны быть healthy/running
docker compose -f docker-compose.prod.yml ps

# Проверка через frontend (nginx → backend)
curl -fsS http://localhost/health        # если HTTP_PORT=80
# или
curl -fsS http://localhost:8080/health   # если HTTP_PORT=127.0.0.1:8080

# Открыть веб-интерфейс
curl -I http://localhost/

# Логи backend (старт, миграции)
docker compose -f docker-compose.prod.yml logs --tail=100 backend
```

Ожидаемо: `/health` отвечает `200 OK` (JSON со статусом), главная страница отдаёт `index.html`, в логах backend видны применённые миграции и запуск uvicorn.

Проверьте также, что порты БД и backend не слушают внешние интерфейсы:

```bash
ss -tlnp | grep -E ':(5432|8000|80|443)\b'   # 5432 и 8000 не должны присутствовать
```

## 6. Миграции БД

- В prod миграции применяются **автоматически при старте backend** (`alembic upgrade head` перед uvicorn).
- Проверить текущую ревизию: `docker compose -f docker-compose.prod.yml exec backend alembic current`.
- Применить миграции вручную (например, отдельным шагом перед рестартом): `docker compose -f docker-compose.prod.yml run --rm backend alembic upgrade head`.
- Откат миграции (осторожно, с предварительным бэкапом): `docker compose -f docker-compose.prod.yml run --rm backend alembic downgrade -1`.
- Если миграция не удалась, backend-контейнер завершится с ошибкой и не поднимется; смотрите `docker compose -f docker-compose.prod.yml logs backend`. Исправьте причину (или восстановите бэкап) и повторите `up -d`.

## 7. Постоянное хранение данных

- Данные PostgreSQL хранятся в именованном томе `pgdata` проекта `director-prod` (фактическое имя — `director-prod_pgdata`, проверка: `docker volume ls | grep pgdata`).
- Том переживает перезапуск и пересоздание контейнеров, `docker compose down` и обновления образов.
- **Не используйте `docker compose down -v`** в prod — это удалит том БД.
- Настройки приложения и секреты хранятся в `.env` на хосте; OAuth-токены — в БД (в зашифрованном виде).
- При переезде на другой сервер: сделайте бэкап (`scripts/backup.sh`), перенесите код и `.env`, поднимите пустой `db`, восстановьте бэкап (`scripts/restore.sh`) и запустите backend.

## 8. Бэкапы и восстановление

### Ручной бэкап

```bash
cd /opt/director
./scripts/backup.sh
# или
make backup
```

Скрипт `scripts/backup.sh`:

- делает `pg_dump` (plain SQL, `--clean --if-exists --no-owner --no-privileges`) через `docker compose -f docker-compose.prod.yml exec -T db`;
- сжимает `gzip` и сохраняет в `backups/director-YYYYMMDD-HHMMSS.sql.gz`;
- проверяет целостность архива (`gzip -t`);
- удаляет копии старше **14 дней** (`BACKUP_RETENTION_DAYS`, по умолчанию 14);
- параметры можно переопределить: `COMPOSE_FILE`, `BACKUP_DIR`, `BACKUP_RETENTION_DAYS`, `POSTGRES_USER`, `POSTGRES_DB`.

Рекомендуется дополнительно копировать каталог `backups/` за пределы сервера (объектное хранилище, другой сервер) — бэкап на том же диске не защищает от потери диска.

### Автоматический бэкап по cron

```bash
crontab -e
```

Добавьте (с явным `PATH`, чтобы cron нашёл `docker`):

```cron
PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
17 3 * * * cd /opt/director && ./scripts/backup.sh >> /var/log/director-backup.log 2>&1
```

Проверка: `tail -n 20 /var/log/director-backup.log`, `ls -lh /opt/director/backups/`. Для ротации самого лога можно добавить конфиг в `/etc/logrotate.d/director-backup`.

### Восстановление

```bash
cd /opt/director

# 1. Остановите backend, чтобы API и планировщик не писали в БД
docker compose -f docker-compose.prod.yml stop backend

# 2. (желательно) свежий бэкап текущего состояния
./scripts/backup.sh

# 3. Восстановление (скрипт спросит подтверждение; --yes — без вопроса)
./scripts/restore.sh backups/director-20261226-031700.sql.gz

# 4. Запустите backend (миграции применятся автоматически, если нужно)
docker compose -f docker-compose.prod.yml start backend

# 5. Проверьте здоровье и логи
docker compose -f docker-compose.prod.yml ps
curl -fsS http://localhost/health
```

- Восстановление **перезаписывает** объекты в БД (бэкап содержит `DROP ... IF EXISTS`). Всегда делайте свежий бэкап перед восстановлением.
- Если том `pgdata` утерян: поднимите только БД (`docker compose -f docker-compose.prod.yml up -d db`), дождитесь `healthy` (образ создаст пустую БД `director`), затем выполните `restore.sh` и `up -d`.
- Регулярно (например, раз в квартал) проводите **учебное восстановление** на тестовом стенде и проверяйте вход в интерфейс.

## 9. Обновление версии

```bash
cd /opt/director

# 1. Бэкап перед обновлением
./scripts/backup.sh

# 2. Получить новую версию кода
git pull --ff-only
# (или распаковать новый релиз)

# 3. Пересобрать образы и перезапустить сервисы
docker compose -f docker-compose.prod.yml up -d --build

# 4. Проверить
docker compose -f docker-compose.prod.yml ps
docker compose -f docker-compose.prod.yml logs --tail=100 backend
curl -fsS http://localhost/health
```

- Миграции применяются автоматически при старте backend.
- Frontend-образ пересобирается (`npm ci && npm run build`), nginx перезапускается с новой статикой.
- Откат: вернуть предыдущий коммит/релиз (`git checkout <тег>`), выполнить `up -d --build`; если новая схема БД несовместима — восстановить бэкап, сделанный до обновления (и при необходимости откатить миграции).
- Простой при обновлении — секунды–десятки секунд (пересоздание контейнеров backend/frontend); БД при этом не пересоздаётся.

## 10. Логи и диагностика

```bash
cd /opt/director
DC="docker compose -f docker-compose.prod.yml"

$DC ps                         # статусы и healthcheck
$DC logs -f backend            # логи backend (API, синхронизация, планировщик)
$DC logs --tail=200 backend
$DC logs -f frontend           # access/error логи nginx
$DC logs -f db                 # логи PostgreSQL
$DC exec backend env | grep -E 'APP_ENV|TIMEZONE'   # проверка окружения (без секретов)
```

- Ротация логов Docker настроена в `docker-compose.prod.yml` (`json-file`, `max-size=10m`, `max-file=5`).
- Для внешнего мониторинга используйте `GET /health` через frontend (`http://127.0.0.1:<HTTP_PORT>/health`) — 200 означает, что backend жив; проверяйте также `docker compose ps` (healthcheck'и `db`, `backend`, `frontend`).
- При проблемах с OAuth проверьте, что `YANDEX_REDIRECT_URI`, `FRONTEND_URL`, `CORS_ORIGINS` соответствуют публичному HTTPS-домену, а в OAuth-приложении Яндекса указан тот же Redirect URI.

## 11. HTTPS и reverse proxy

TLS-терминация выполняется **внешним reverse proxy на хосте** перед контейнером `frontend`. Сам compose HTTPS не настраивает: `frontend` слушает HTTP внутри, наружу публикуется порт `HTTP_PORT` (по умолчанию `80`).

**Схема:**

```text
Интернет --443/80--> Caddy / Nginx (TLS на хосте) --> 127.0.0.1:${HTTP_PORT} --> frontend (nginx) --> backend:8000
```

Чтобы frontend не был доступен напрямую с внешнего интерфейса, задайте в `.env`:

```dotenv
HTTP_PORT=127.0.0.1:8080
```

и перезапустите: `docker compose -f docker-compose.prod.yml up -d`.

### Вариант A. Caddy (проще всего, автоматический Let's Encrypt)

```bash
sudo apt-get install -y debian-keyring debian-archive-keyring apt-transport-https
curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/gpg.key' | sudo gpg --dearmor -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt' | sudo tee /etc/apt/sources.list.d/caddy-stable.list
sudo apt-get update && sudo apt-get install -y caddy
```

`/etc/caddy/Caddyfile`:

```caddyfile
director.example.ru {
    encode zstd gzip
    reverse_proxy 127.0.0.1:8080
}
```

```bash
sudo systemctl reload caddy
```

Caddy сам получит и будет обновлять сертификат Let's Encrypt (порты 80/443 должны быть свободны и открыты). В `.env`: `FRONTEND_URL=https://director.example.ru`, `YANDEX_REDIRECT_URI=https://director.example.ru/api/oauth/callback`, `CORS_ORIGINS=https://director.example.ru`.

### Вариант B. Nginx на хосте + Certbot

```bash
sudo apt-get install -y nginx certbot python3-certbot-nginx
```

`/etc/nginx/sites-available/director`:

```nginx
server {
    listen 80;
    server_name director.example.ru;

    location /.well-known/acme-challenge/ {
        root /var/www/html;
    }

    location / {
        return 301 https://$host$request_uri;
    }
}

server {
    listen 443 ssl;
    server_name director.example.ru;

    ssl_certificate     /etc/letsencrypt/live/director.example.ru/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/director.example.ru/privkey.pem;

    client_max_body_size 10m;

    location / {
        proxy_pass http://127.0.0.1:8080;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_read_timeout 120s;
    }
}
```

```bash
sudo ln -s /etc/nginx/sites-available/director /etc/nginx/sites-enabled/director
sudo nginx -t && sudo systemctl reload nginx
sudo certbot --nginx -d director.example.ru
```

> Примечание: если на хосте занят порт 80 (например, Nginx/Caddy слушает 80/443), обязательно переведите frontend на `HTTP_PORT=127.0.0.1:8080`, иначе `docker compose up` завершится ошибкой привязки порта.

## 12. Планировщик и часовой пояс

- Ежедневная синхронизация запускается планировщиком **внутри backend** в 00:00 по Москве (`TIMEZONE=Europe/Moscow`, `SCHEDULER_HOUR_MSK=0`, `SCHEDULER_MINUTE_MSK=0`, `SYNC_SCHEDULER_ENABLED=true`).
- **Планировщик должен работать в единственном экземпляре.** В `docker-compose.prod.yml` запускается один контейнер `backend` с одним процессом uvicorn — не масштабируйте его (`--scale backend=2` / `deploy.replicas > 1`) и не запускайте второй экземпляр backend на том же сервере/хосте с тем же `SYNC_SCHEDULER_ENABLED=true`.
- Защита от параллельных запусков на уровне БД (`sync_runs.lock_key`) предотвращает одновременное выполнение двух синхронизаций, но при нескольких репликах планировщика возможны лишние попытки запуска и гонки; при вынужденном масштабировании оставьте `SYNC_SCHEDULER_ENABLED=true` только на одной реплике, а на остальных — `false`.
- Контейнеры и приложение работают в `Europe/Moscow` (`TZ` и `TIMEZONE`), служебные метки времени в БД — UTC. Убедитесь, что в `.env` не переопределён `TIMEZONE` на другой пояс.
- После перезапуска контейнера пропущенные ежедневные запуски не выполняются «задним числом»; при необходимости запустите ручное обновление в интерфейсе администратора.

## 13. Устранение неполадок

| Симптом | Что проверить |
|---|---|
| `backend` не стартует / `unhealthy` | `docker compose -f docker-compose.prod.yml logs backend`: ошибки миграций, подключения к БД (`POSTGRES_PASSWORD`), импорта приложения |
| Ошибка аутентификации PostgreSQL после смены пароля | Пароль в `.env` должен совпадать с паролем в уже инициализированной БД (смените в БД через `ALTER USER` или восстановите исходный) |
| `frontend` не поднимается: `port is already allocated` | Порт 80 занят (nginx/Caddy на хосте) — задайте `HTTP_PORT=127.0.0.1:8080` и настройте reverse proxy |
| `502 Bad Gateway` на `/api/` | `backend` не здоров: смотрите его логи и `docker compose ps` |
| OAuth возвращает ошибку `redirect_uri mismatch` | `YANDEX_REDIRECT_URI` должен совпадать с Redirect URI в OAuth-приложении и проходить через HTTPS-домен (`/api/oauth/callback`) |
| После OAuth пользователь попадает не на тот адрес | Проверьте `FRONTEND_URL` и `CORS_ORIGINS` |
| Синхронизация не запускается по расписанию | `SYNC_SCHEDULER_ENABLED=true`, `SCHEDULER_HOUR_MSK=0`, `TIMEZONE=Europe/Moscow`, логи backend; проверьте, что запущен один экземпляр |
| Нет места на диске | Размер томов и `backups/`, `docker system df`; уменьшите `BACKUP_RETENTION_DAYS`, очистите старые образы `docker image prune` |

## 14. Чек-лист запуска на чистом сервере

- [ ] Docker и Compose v2 установлены, порты 22/80/443 открыты, 5432 и 8000 — закрыты.
- [ ] Код размещён в `/opt/director`, `.env` создан из `.env.example`, права `600`, секреты сгенерированы, пароли админа и БД изменены.
- [ ] `docker compose -f docker-compose.prod.yml up -d --build` — все сервисы `healthy`.
- [ ] `curl -fsS http://localhost/health` (или через reverse proxy) возвращает 200.
- [ ] Вход администратора в веб-интерфейс работает, демо-учётки с паролями по умолчанию отключены/изменены.
- [ ] HTTPS-сертификат активен, `FRONTEND_URL` / `YANDEX_REDIRECT_URI` / `CORS_ORIGINS` — HTTPS-адреса.
- [ ] Настроен cron для `scripts/backup.sh`, выполнен пробный бэкап и учебное восстановление.
- [ ] Проверено, что запущен один экземпляр backend и планировщик включён.
- [ ] После перезапуска контейнеров (`docker compose -f docker-compose.prod.yml restart`) данные и настройки сохраняются.
