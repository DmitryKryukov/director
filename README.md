# Director

Сервис аналитики **Яндекс Директ + Яндекс Метрика**: собирает данные из API обоих сервисов, объединяет их в единую картину, считает производные метрики (CTR, CPC, отказы, глубина, CR, CPA, ROAS/ROMI и др.), строит детерминированные выводы-инсайты и недельный текстовый комментарий «Динамика за неделю», а также отдаёт агрегированные отчёты другим системам через собственный read-only API `/v1`.

Это аналитико-отчётный слой, а не инструмент управления рекламой: ставки, бюджеты и объявления сервис не меняет.

## Важно: демо-режим и доступы Яндекса

- По умолчанию сервис запускается в **демо-режиме** (`DEMO_MODE=true`, `SEED_DEMO_ON_STARTUP=true`): вместо реальных запросов в API Директа и Метрики используются синтетические данные и имитация синхронизации. **Реальные ключи и OAuth-приложение Яндекса для запуска не нужны.**
- Для работы с реальными аккаунтами нужны доступы от заказчика: тестовый аккаунт Яндекс Директа, счётчик Яндекс Метрики с пакетом **Метрика Про** и OAuth-приложение Яндекса (`YANDEX_CLIENT_ID` / `YANDEX_CLIENT_SECRET`). Затем в `.env` выставляются `DEMO_MODE=false`, `SEED_DEMO_ON_STARTUP=false` и заполняются параметры OAuth (см. [docs/admin-guide.md](docs/admin-guide.md)).
- В репозитории нет секретов: `.env` в `.gitignore`, все значения в `.env.example` — плейсхолдеры.

## Структура репозитория

```text
Director/
├── backend/                  # FastAPI + SQLAlchemy + Alembic + планировщик синхронизации
│   ├── app/                  # конфиг, модели, сервисы (коннекторы, метрики, инсайты, API)
│   │   ├── config.py         # настройки из переменных окружения (pydantic-settings)
│   │   ├── models.py         # ORM-модели (сырые данные, витрины, инсайты, токены)
│   │   ├── services/         # метрики, синхронизация, коннекторы, отчёты и т. д.
│   │   └── config/rules.json # пороги значимости и каталог правил инсайтов
│   ├── alembic/              # миграции БД
│   ├── tests/                # pytest-тесты
│   ├── Dockerfile            # python:3.12-slim, миграции при старте, healthcheck /health
│   ├── requirements.txt      # зависимости backend
│   ├── requirements-dev.txt  # dev-зависимости: pytest, ruff
│   ├── pyproject.toml        # конфигурация pytest и ruff
│   └── .env                  # локальные секреты (не коммитится)
├── frontend/                 # React + TypeScript + Vite, светлая минималистичная тема
│   ├── src/                  # страницы, компоненты, API-клиент
│   ├── e2e/                  # Playwright E2E-сценарии (mvp.spec.ts)
│   ├── nginx.conf            # SPA fallback, прокси /api/, /v1/, /health, /docs, /openapi.json, gzip (prod)
│   ├── Dockerfile            # multi-stage: node:20-alpine → nginx:1.27-alpine
│   └── package.json
├── docs/                     # документация (см. раздел «Документация»)
│   └── adr/                  # архитектурные решения (ADR)
├── scripts/
│   ├── backup.sh             # pg_dump через docker compose, хранение 14 дней
│   └── restore.sh            # восстановление БД из бэкапа
├── context/                  # согласованное понимание продукта (интервью с заказчиком)
├── tasks/                    # задачи MVP (T-001…T-024)
├── .github/workflows/ci.yml  # CI: backend (ruff + pytest), frontend (eslint + build + vitest)
├── docker-compose.yml        # окружение разработки (PostgreSQL + backend + frontend)
├── docker-compose.prod.yml   # production-окружение для сервера/VPS
├── Makefile                  # команды разработки и эксплуатации
├── .env.example              # пример конфигурации окружения
└── README.md
```

## Быстрый старт локально (без Docker)

Требования: **Python 3.12+**, **Node.js 20+**. PostgreSQL не обязателен: по умолчанию используется SQLite (файл `backend/director.db`), включён демо-режим.

### Backend

```bash
cd backend
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
alembic upgrade head
uvicorn app.main:app --reload --port 8000
```

- API: http://localhost:8000
- Проверка живости: http://localhost:8000/health
- Swagger UI: http://localhost:8000/docs

Настройки читаются из переменных окружения, а также из `.env` в каталоге `backend/` или в корне репозитория (`../.env`). Без `.env` действуют значения по умолчанию: `DATABASE_URL=sqlite:///./director.db`, `DEMO_MODE=true`, `SEED_DEMO_ON_STARTUP=true`, `TIMEZONE=Europe/Moscow`. При необходимости скопируйте `cp ../.env.example ../.env` и поправьте значения.

При первом старте с `SEED_DEMO_ON_STARTUP=true` создаются демо-пользователи, демо-аккаунты и демо-данные. Заполнить БД вручную можно командой:

```bash
python -m app.cli seed --demo
```

### Frontend

В отдельном терминале:

```bash
cd frontend
npm install
npm run dev
```

Веб-интерфейс: http://localhost:5173 (запросы к backend проксируются через Vite dev server, см. `frontend/vite.config.ts`).

### Демо-учётные записи

| Роль | Email | Пароль |
|---|---|---|
| Администратор | `admin@director.local` | `Admin12345!` |
| Пользователь (только просмотр) | `user@director.local` | `User12345!` |

Логин/пароль администратора и демо-пользователя задаются переменными `ADMIN_EMAIL` / `ADMIN_PASSWORD` и `DEMO_USER_EMAIL` / `DEMO_USER_PASSWORD` — **обязательно смените их в production**.

## Быстрый старт через Docker (разработка)

Требования: Docker Engine + Docker Compose v2.

```bash
cp .env.example .env
docker compose up --build
```

Поднимутся три сервиса:

| Сервис | Адрес | Описание |
|---|---|---|
| `frontend` | http://localhost:5173 | Vite dev server (node:20-alpine), hot reload |
| `backend` | http://localhost:8000 | FastAPI + uvicorn `--reload`, миграции Alembic при старте |
| `db` | localhost:5432 | PostgreSQL 16, БД/пользователь/пароль `director` |

- `DATABASE_URL` внутри compose автоматически указывает на `postgresql+psycopg://director:director@db:5432/director` (переопределяет значение из `.env`).
- Код `backend/` и `frontend/` смонтирован в контейнеры для горячей перезагрузки; том `pgdata` хранит БД между перезапусками.
- После старта: http://localhost:8000/health → 200, вход в интерфейс — демо-учётками выше.

Остановить: `docker compose down` (том БД сохраняется; `docker compose down -v` удаляет данные).

## Production (сервер/VPS)

```bash
cp .env.example .env
# отредактируйте .env: секреты, POSTGRES_PASSWORD, APP_ENV=production,
# DEMO_MODE=false (при наличии доступов Яндекса), FRONTEND_URL, YANDEX_REDIRECT_URI, CORS_ORIGINS
docker compose -f docker-compose.prod.yml up -d --build
```

- `backend` — один экземпляр (в нём работает планировщик синхронизации), миграции `alembic upgrade head` применяются при старте контейнера; порт наружу не публикуется.
- `db` — PostgreSQL 16 с постоянным томом `pgdata`, healthcheck `pg_isready`, порт наружу не публикуется.
- `frontend` — nginx со статикой SPA, проксирует `/api/`, `/v1/`, `/health` на `backend:8000`, публикуется на порту 80 (настраивается `HTTP_PORT`).
- HTTPS подключается внешним reverse proxy (Caddy/Nginx) перед `frontend`. Полная инструкция: [docs/deployment.md](docs/deployment.md).

## Проверки и качество кода

Одной командой через Makefile:

```bash
make install   # venv + pip (backend), npm install (frontend)
make test      # pytest (backend) + vitest (frontend)
make lint      # ruff + eslint + tsc
make format    # ruff format/fix + prettier
make seed      # демо-данные: python -m app.cli seed --demo
make backup    # резервная копия БД (scripts/backup.sh)
```

Вручную:

```bash
# Backend (из каталога backend, venv активирован)
ruff check .
pytest -q

# Frontend (из каталога frontend)
npm run lint
npm run build      # tsc --noEmit && vite build
npm test           # vitest run
npm run format:check

# E2E (Playwright): backend на :8000 и frontend на :5173 должны быть запущены
npx playwright install chromium
npm run test:e2e
```

- **Backend-тесты:** `pytest -q` — 222 теста (сравнение периодов, метрики и витрины, инсайты, недельная сводка со снапшотом, ассоциированные конверсии, авторизация и роли, синхронизация и планировщик, отчёты и срезы, конструктор группировок, OAuth и коннекторы на моках/фикстурах, API-токены и публичный API, производительность).
- **Frontend-тесты:** `vitest` (форматирование чисел и дат), Playwright E2E-спецификация `frontend/e2e/mvp.spec.ts` (авторизация и роли, дашборд и выводы, конструктор отчёта с группировками и CSV, срезы и ассоциированные конверсии, настройки/синхронизация/пользователи/API-токены и `/v1`, мобильная версия).
- **CI** (`.github/workflows/ci.yml`) запускает: `ruff check .` и `pytest -q` для Python 3.12; `npm ci`, `npm run lint`, `npm run build`, `npm test` для Node 20.

> Примечание для backend-разработчика: CI устанавливает `-r requirements.txt`, затем `-r requirements-dev.txt` и дополнительно `pip install ruff pytest` как страховку.

## Миграции БД и CLI

```bash
cd backend
source .venv/bin/activate
alembic upgrade head                       # применить миграции
alembic revision --autogenerate -m "..."  # создать миграцию после изменения models.py
alembic downgrade -1                       # откатить последнюю миграцию
alembic current                            # текущая ревизия
```

- В Docker-образах миграции применяются автоматически перед запуском uvicorn.
- `python -m app.cli seed --demo` — демо-данные (пользователи, подключения, история за 2 года); `--reset` — пересоздать схему и данные с нуля.
- `python -m app.cli create-admin --email admin@example.ru --password '<пароль>' --name 'Администратор'` — создать администратора; `create-user --email ... --password ... --role user` — пользователя.
- `python -m app.cli export-openapi ../docs/openapi.json` — выгрузка OpenAPI-схемы (запускать из каталога `backend/`; путь вывода считается от текущего каталога).
- `python -m app.cli run-sync --type manual --days 14` — запустить синхронизацию из командной строки (`manual` / `daily` / `full_reload`, период `--days` или `--date-from`/`--date-to`).
- `python -m app.cli recompute` — пересчитать витрины, ассоциированные конверсии, инсайты и недельную сводку.
- `python -m app.cli visit-chains --fixture <путь>` — прототип загрузки цепочек визитов из фикстуры.
- Подробная схема БД: [docs/ER.md](docs/ER.md).

## Документация

| Документ | О чём |
|---|---|
| [docs/deployment.md](docs/deployment.md) | Развёртывание на чистом сервере/VPS, HTTPS, бэкапы, обновление, логи |
| [docs/admin-guide.md](docs/admin-guide.md) | Руководство администратора: OAuth, синхронизация, пользователи, API-токены |
| [docs/user-guide.md](docs/user-guide.md) | Руководство пользователя: дашборд, отчёты, срезы, атрибуция, выводы |
| [docs/api.md](docs/api.md) | API для внешних систем: Bearer-токены, `/v1`, ошибки, пагинация, лимиты |
| [docs/ER.md](docs/ER.md) | ER-диаграмма и описание схемы БД, идемпотентность, хранение |
| [docs/metrics.md](docs/metrics.md) | Формулы и определения всех метрик, единицы, округление |
| [docs/adr/0001-visit-chains.md](docs/adr/0001-visit-chains.md) | ADR: цепочки визитов для ассоциированных конверсий (Logs API) |
| [docs/acceptance-checklist.md](docs/acceptance-checklist.md) | Чек-лист приёмки MVP (T-001…T-024) |
| [docs/context-updates.md](docs/context-updates.md) | Уточнения к `context/` по итогам реализации |
| [docs/openapi.json](docs/openapi.json) | OpenAPI-схема публичного API (генерируется из backend) |
| `context/` | Согласованное понимание продукта ([context/README.md](context/README.md)) |
| `tasks/` | Реестр задач MVP ([tasks/README.md](tasks/README.md)) |

**OpenAPI:** интерактивная документация доступна на запущенном backend и через frontend/reverse proxy — `/docs` (Swagger UI), схема — `/openapi.json`. Статическая копия для репозитория лежит в [`docs/openapi.json`](docs/openapi.json) и обновляется из каталога `backend/` командой `python -m app.cli export-openapi ../docs/openapi.json`.

## Переменные окружения

Полный шаблон — [.env.example](.env.example). Все переменные читаются в `backend/app/config.py` (pydantic-settings, регистр имён не важен; лишние переменные игнорируются).

### Приложение и БД

| Переменная | По умолчанию | Описание |
|---|---|---|
| `APP_NAME` | `Director` | Название приложения |
| `APP_ENV` | `development` | Режим: `development` / `production` (в prod compose задаётся `production`) |
| `TIMEZONE` | `Europe/Moscow` | Часовой пояс границ дней и планировщика (МСК) |
| `DATABASE_URL` | `sqlite:///./director.db` | Строка подключения SQLAlchemy. Prod/Postgres: `postgresql+psycopg://director:director@db:5432/director` |
| `POSTGRES_DB` | `director` | Имя БД для контейнера PostgreSQL (docker compose) |
| `POSTGRES_USER` | `director` | Пользователь PostgreSQL (docker compose) |
| `POSTGRES_PASSWORD` | — (плейсхолдер в `.env.example`) | Пароль PostgreSQL; обязателен для `docker-compose.prod.yml`; в dev compose зафиксирован `director` |
| `HTTP_PORT` | `80` | Внешний порт frontend в `docker-compose.prod.yml` (например `127.0.0.1:8080` при reverse proxy) |

### Безопасность и авторизация

| Переменная | По умолчанию | Описание |
|---|---|---|
| `SECRET_KEY` | `dev-secret-change-me-in-production` | Секрет подписи JWT; в prod замените (`openssl rand -hex 32`) |
| `JWT_ALGORITHM` | `HS256` | Алгоритм JWT |
| `ACCESS_TOKEN_EXPIRE_MINUTES` | `720` | Время жизни JWT веб-сессии, минут |
| `TOKEN_ENCRYPTION_KEY` | `dev-token-encryption-key-change-me` | Ключ шифрования OAuth-токенов (Fernet); смена делает сохранённые токены нечитаемыми |
| `ADMIN_EMAIL` | `admin@director.local` | Email первого администратора |
| `ADMIN_PASSWORD` | `Admin12345!` | Пароль первого администратора (демо; смените в prod) |
| `ADMIN_NAME` | `Администратор` | Имя администратора |
| `DEMO_USER_EMAIL` | `user@director.local` | Email демо-пользователя (роль «пользователь») |
| `DEMO_USER_PASSWORD` | `User12345!` | Пароль демо-пользователя |
| `DEMO_USER_NAME` | `Аналитик` | Имя демо-пользователя |
| `CORS_ORIGINS` | `http://localhost:5173,http://127.0.0.1:5173` | Разрешённые origin через запятую; в prod — домен интерфейса |

### Демо-режим и планировщик

| Переменная | По умолчанию | Описание |
|---|---|---|
| `DEMO_MODE` | `true` | Синтетические данные вместо реальных запросов в API Яндекса |
| `SEED_DEMO_ON_STARTUP` | `true` | Наполнять демо-данными при старте (для prod с реальными данными — `false`) |
| `DEMO_HISTORY_DAYS` | `730` | Глубина демо-истории, дней |
| `SYNC_DEMO_DELAY` | `0.15` | Задержка имитации шагов синхронизации в демо-режиме, сек |
| `SYNC_SCHEDULER_ENABLED` | `true` | Включает планировщик ежедневной синхронизации |
| `SCHEDULER_HOUR_MSK` | `0` | Час ежедневного запуска (МСК) |
| `SCHEDULER_MINUTE_MSK` | `0` | Минута ежедневного запуска (МСК) |
| `SCHEDULER_POLL_SECONDS` | `30` | Интервал опроса расписания планировщиком, сек |

### Яндекс OAuth и API

| Переменная | По умолчанию | Описание |
|---|---|---|
| `YANDEX_CLIENT_ID` | пусто | Client ID OAuth-приложения Яндекса |
| `YANDEX_CLIENT_SECRET` | пусто | Client Secret OAuth-приложения Яндекса |
| `YANDEX_REDIRECT_URI` | `http://localhost:8000/api/oauth/callback` | Redirect URI (должен совпадать с настройкой OAuth-приложения); в prod — `https://<домен>/api/oauth/callback` |
| `YANDEX_OAUTH_AUTHORIZE_URL` | `https://oauth.yandex.ru/authorize` | Endpoint авторизации OAuth |
| `YANDEX_OAUTH_TOKEN_URL` | `https://oauth.yandex.ru/token` | Endpoint получения/обновления токенов |
| `FRONTEND_URL` | `http://localhost:5173` | Адрес веб-интерфейса для возврата после OAuth; в prod — публичный URL |
| `DIRECT_API_URL` | `https://api.direct.yandex.com/json/v5` | Базовый URL API Директа |
| `DIRECT_API_SANDBOX_URL` | `https://api-sandbox.direct.yandex.com/json/v5` | URL песочницы Директа |
| `DIRECT_API_SANDBOX` | `false` | Использовать песочницу Директа |
| `METRICA_API_URL` | `https://api-metrika.yandex.net` | Базовый URL API Метрики |
| `YANDEX_API_TIMEOUT_SECONDS` | `30.0` | Таймаут запросов к API Яндекса, сек |
| `YANDEX_API_MAX_RETRIES` | `4` | Максимум повторов при ошибках/лимитах API |
| `YANDEX_API_BACKOFF_SECONDS` | `1.0` | Базовая пауза экспоненциального backoff, сек |

### Синхронизация, хранение, API и правила

| Переменная | По умолчанию | Описание |
|---|---|---|
| `RETENTION_DAYS` | `730` | Глубина хранения данных, дней (2 года) |
| `SYNC_DEFAULT_DAYS` | `14` | Период ручного обновления по умолчанию, дней |
| `SYNC_MAX_RETRIES` | `3` | Максимум повторов задания синхронизации |
| `SYNC_RETRY_BACKOFF_SECONDS` | `0.5` | Пауза backoff между повторами задания, сек |
| `API_RATE_LIMIT_PER_MINUTE` | `120` | Лимит запросов публичного API `/v1` на токен в минуту |
| `RULES_CONFIG_PATH` | `backend/app/config/rules.json` | Путь к конфигу порогов и правил (вычисляется от кода; переопределяется при необходимости) |

## Оговорки

- **Демо-данные синтетические.** Цифры в демо-режиме не являются реальной статистикой и предназначены для демонстрации интерфейса, отчётов, выводов и API.
- **Реальные ключи Яндекса не требуются** для разработки и приёмки интерфейсной части; OAuth-подключение, загрузка из API Директа/Метрики и цепочки визитов Метрики Про требуют доступов заказчика (см. `docs/acceptance-checklist.md`, раздел «Требует доступов заказчика»).
- **Механизм цепочек визитов** (ассоциированные конверсии): выбран Logs API Метрики как прототип MVP с абстракцией загрузчика; проверка на реальном счётчике Метрика Про ещё не выполнена — см. [docs/adr/0001-visit-chains.md](docs/adr/0001-visit-chains.md).
- Сервис не управляет рекламой, не хранит формальные планы/KPI, не использует LLM для выводов и не отправляет уведомления в Telegram/email (границы MVP — `context/product.md`).
