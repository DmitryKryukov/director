# T-001 — Каркас проекта и окружение разработки

**Этап:** 1 — Подключение аккаунтов, сбор и хранение
**Приоритет:** P0
**Зависимости:** нет
**Контекст:** `context/tech.md`, `context/README.md`

## Цель

Рабочий каркас репозитория для backend, frontend и БД, который поднимается одной командой в Docker.

## Объём работ

- Структура проекта: `backend/`, `frontend/`, инфраструктура для Docker, `.env.example`.
- Backend: скелет FastAPI, конфиг из env (включая часовой пояс Europe/Moscow), `/health`, логирование, Alembic.
- Frontend: скелет React + TypeScript (Vite).
- `docker-compose` для разработки: PostgreSQL, backend, frontend.
- Линтеры, форматтеры, тесты: ruff + pytest на backend, eslint + prettier на frontend.
- README: как поднять локально и запустить проверки.

## Критерии готовности

- [ ] `docker compose up` поднимает PostgreSQL, backend и frontend; `/health` отвечает 200.
- [ ] `alembic upgrade head` работает на чистой БД.
- [ ] Команды линтеров и тестов проходят.
- [ ] В репозитории нет секретов, есть `.env.example`.
- [ ] README позволяет новому разработчику запустить проект с нуля.
