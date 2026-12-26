# Director — команды разработки и эксплуатации.
# Запуск: make help

SHELL := /bin/sh

BACKEND_DIR := backend
FRONTEND_DIR := frontend
VENV := $(BACKEND_DIR)/.venv
PY := $(VENV)/bin/python
PIP := $(VENV)/bin/pip
COMPOSE_PROD := docker-compose.prod.yml

.DEFAULT_GOAL := help

.PHONY: help install backend frontend seed test lint format \
	docker-up docker-down prod-up prod-down backup

help: ## Показать список команд
	@echo "Director — доступные команды:"
	@awk 'BEGIN {FS = ":.*## "} /^[a-zA-Z_-]+:.*## / {printf "  %-14s %s\n", $$1, $$2}' $(MAKEFILE_LIST)

install: ## Установить зависимости backend (venv + pip) и frontend (npm)
	@if command -v python3.12 >/dev/null 2>&1; then python3.12 -m venv $(VENV); else python3 -m venv $(VENV); fi
	cd $(BACKEND_DIR) && .venv/bin/pip install --upgrade pip && .venv/bin/pip install -r requirements.txt
	@if [ -f $(BACKEND_DIR)/requirements-dev.txt ]; then \
		cd $(BACKEND_DIR) && .venv/bin/pip install -r requirements-dev.txt; \
	else \
		$(PIP) install ruff pytest httpx; \
	fi
	cd $(FRONTEND_DIR) && npm install

backend: ## Запустить backend в режиме разработки (uvicorn, http://localhost:8000)
	cd $(BACKEND_DIR) && .venv/bin/uvicorn app.main:app --reload --host 0.0.0.0 --port 8000

frontend: ## Запустить frontend в режиме разработки (Vite, http://localhost:5173)
	cd $(FRONTEND_DIR) && npm run dev

seed: ## Заполнить БД демо-данными (CLI seed --demo)
	cd $(BACKEND_DIR) && .venv/bin/python -m app.cli seed --demo

test: ## Запустить тесты backend (pytest) и frontend (vitest)
	cd $(BACKEND_DIR) && .venv/bin/python -m pytest -q
	cd $(FRONTEND_DIR) && npm test

lint: ## Проверки качества: ruff + eslint + tsc
	cd $(BACKEND_DIR) && .venv/bin/python -m ruff check .
	cd $(FRONTEND_DIR) && npm run lint && npx tsc --noEmit -p tsconfig.json

format: ## Отформатировать код: ruff format/fix + prettier
	cd $(BACKEND_DIR) && .venv/bin/python -m ruff format . && .venv/bin/python -m ruff check --fix .
	cd $(FRONTEND_DIR) && npm run format

docker-up: ## Поднять dev-окружение в Docker (PostgreSQL + backend + frontend)
	@test -f .env || (cp .env.example .env && echo "Создан .env из .env.example")
	docker compose up --build -d
	@echo "Frontend: http://localhost:5173  Backend: http://localhost:8000/docs  Логи: docker compose logs -f"

docker-down: ## Остановить dev-окружение (том БД сохраняется)
	docker compose down

prod-up: ## Поднять production-окружение (docker-compose.prod.yml)
	@test -f .env || (echo "Нет файла .env: скопируйте .env.example в .env и заполните секреты" && exit 1)
	docker compose -f $(COMPOSE_PROD) up -d --build
	docker compose -f $(COMPOSE_PROD) ps

prod-down: ## Остановить production-окружение (том БД сохраняется)
	docker compose -f $(COMPOSE_PROD) down

backup: ## Сделать резервную копию БД (scripts/backup.sh)
	COMPOSE_FILE=$(COMPOSE_PROD) ./scripts/backup.sh
