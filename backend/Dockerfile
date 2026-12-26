# Director backend — FastAPI + Alembic + планировщик синхронизации.
# Один процесс uvicorn: планировщик должен работать в единственном экземпляре.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    TZ=Europe/Moscow

WORKDIR /app

# tzdata нужен для ZoneInfo("Europe/Moscow") в slim-образе
RUN apt-get update \
    && apt-get install -y --no-install-recommends tzdata \
    && rm -rf /var/lib/apt/lists/*

# Сначала зависимости — слой кешируется, пока не изменится requirements.txt
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

# Код приложения (backend/.venv и локальные артефакты исключены через .dockerignore)
COPY . .

EXPOSE 8000

# Проверка живости через стандартный urllib (curl в образ не устанавливаем)
HEALTHCHECK --interval=30s --timeout=5s --start-period=40s --retries=3 \
    CMD python -c "import sys, urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3).status == 200 else 1)"

# Миграции применяются при старте, затем запускается API и планировщик.
# Для prod допустимо увеличить число воркеров uvicorn, но планировщик должен остаться
# в единственном экземпляре (см. docs/deployment.md).
CMD ["sh", "-c", "alembic upgrade head && uvicorn app.main:app --host 0.0.0.0 --port 8000"]
