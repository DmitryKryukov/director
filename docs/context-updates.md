# Уточнения к `context/` по итогам реализации

Документ фиксирует уточнения и принятые решения, которые появились в ходе технического проектирования и реализации MVP и которые следует внести в `context/*.md` при следующей актуализации. **Сами файлы `context/` в рамках этой работы не редактировались** — источник согласованных договорённостей остаётся в `context/`, а здесь собраны предлагаемые формулировки и ссылки на артефакты реализации.

Формат: раздел → какой документ `context/` уточняется → что предлагается зафиксировать → где это реализовано/описано.

## 1. Механизм получения цепочек визитов (ADR 0001)

**Уточняет:** `context/README.md`, `context/tech.md` (раздел «Технические риски»), `context/data.md` (раздел «Ассоциированные конверсии»).

**Предлагаемая формулировка:**

> Для ассоциированных конверсий в MVP используется **Logs API Яндекс Метрики Про** как прототип (`backend/app/services/visit_chains.py`: `MetricaLogsClient`, `parse_visits_tsv`, `import_visit_chains`, `collapse_visit_versions`, `sync_visit_chains`, CLI `visit-chains --fixture`); этапы загрузки разделены, чтобы при росте объёмов (более ~30–50 тыс. визитов/сутки на счётчик или более 5–10 активных счётчиков) или необходимости near-real-time заменить источник на **Data Streaming** (ClickHouse в Yandex Cloud, `ReplacingMergeTree`, `sum(Sign)`) без изменения расчёта отчёта. Визиты хранятся версионированно (`visit_chains`: уникальность `(counter_id, visit_id, version)`, поля `version`, `sign`), ретроспективные изменения учитываются перечитыванием последних 14 дней при каждой синхронизации (99% визитов закрываются за 3 дня). Проверка Logs API на реальном счётчике Метрика Про **не выполнена** из-за отсутствия доступов заказчика (путь запроса, поля и статусы в прототипе настраиваемые и требуют уточнения) и остаётся обязательным условием подтверждения решения.

**Где описано:** `docs/adr/0001-visit-chains.md`, `docs/ER.md` (таблицы `visit_chains`, `associated_conversions_daily`), `docs/acceptance-checklist.md` (блок «Требует доступов заказчика»).

## 2. Схема данных: raw ↔ mart и витрины

**Уточняет:** `context/data.md` (разделы «Гранулярность», «Хранение и синхронизация»), `context/tech.md` (архитектура, хранилище).

**Предлагаемая формулировка:**

> В БД явно разделены слои:
>
> - **raw**: `direct_stats_daily` (показы, клики, расход по дням и уровням `campaign`/`group`/`ad`), `direct_goal_stats` (конверсии Директа по целям и моделям атрибуции), `metrica_stats_daily` (визиты, посетители, просмотры, отказы, время на сайте), `metrica_goal_stats` (достижения целей, целевые посетители, выручка по 4 моделям и целям), справочники (`campaigns`, `ad_groups`, `ads`, `metrica_goals`), а также `visit_chains`;
> - **mart**: `mart_campaign_daily` — объединённая дневная витрина с ключом `(account_id, stat_date, campaign_ext, attribution_model)`; `mart_slice_daily` — витрина по срезам с ключом `(account_id, stat_date, campaign_ext, attribution_model, *10 измерений)` и раздельными полями `direct_*` (Директ) и метриками Метрики; `associated_conversions_daily` — дневные агрегаты ассоциированных конверсий.
>
> Срезы представлены 10 строковыми измерениями (`gender`, `age`, `income_grade`, `device_type`, `mobile_platform`, `os`, `browser`, `geo_country`, `geo_region`, `geo_city`); пустая строка означает «не задано / все». Для среза `income_grade` (платёжеспособность) заполняются только директовские поля (`direct_impressions`, `direct_clicks`, `direct_cost`, `direct_conversions`, `direct_revenue`).
>
> Несуммарные поведенческие метрики (`bounce_rate`, `avg_visit_duration`) хранятся в сырых таблицах/витринах как доля 0..1 и секунды соответственно и агрегируются взвешенно по числу визитов; в итоговых метриках `bounce_rate` отдаётся в процентах.
>
> Мультиаккаунтность: `connections` (OAuth-подключение, отдельно `direct` и `metrica`) → `ad_accounts` / `metrica_counters`; счётчик связывается с рекламным аккаунтом через `metrica_counters.linked_ad_account_id`. Все сырые данные, витрины, инсайты и сводки привязаны к `account_id` (в таблицах Метрики — `counter_id` + `account_id`).

**Где описано:** `docs/ER.md` (ER-диаграмма, группы таблиц, уникальные ключи), `backend/app/models.py`.

## 3. Атрибуция и конверсионные метрики

**Уточняет:** `context/data.md` (раздел «Модели атрибуции»).

**Предлагаемая формулировка:**

> Ключи 4 моделей атрибуции: `last`, `cross_device_last_significant`, `cross_device_first`, `automatic`. Конверсионные данные Директа и Метрики хранятся отдельно по каждой модели (`direct_goal_stats.attribution_model`, `metrica_goal_stats.attribution_model`), витрины (`mart_campaign_daily`, `mart_slice_daily`) также содержат `attribution_model` в уникальном ключе. Переключатель модели пересчитывает только конверсионные метрики (`goal_visits`, `goal_visitors`, `revenue`, `cr`, `cpa`, `cpo`, `roas`, `romi`); показы, клики, расход, визиты, посетители, просмотры, отказы, глубина, время на сайте от модели не зависят (в витрине они дублируются для каждой модели, чтобы запросы были однотипными). Модель по умолчанию — `last`.
>
> В отчёте по ассоциированным конверсиям сами ассоциированные конверсии определяются по последнему источнику и не зависят от переключателя моделей; выбранная модель атрибуции (`model`, по умолчанию `last`) используется для расчёта `direct_conversions` — конверсий, приписанных Директу, — и через них для доли `share_pct = associated / (associated + direct) × 100%`.

**Где описано:** `docs/ER.md`, `docs/metrics.md` (§ 5), `docs/adr/0001-visit-chains.md` (§ 4), `docs/api.md` (`/v1/reports/associated`).

## 4. Формулы и определения метрик

**Уточняет:** `context/product.md` (раздел «Метрики»).

**Предлагаемая формулировка:**

> Каталог метрик и формулы зафиксированы в `backend/app/services/metrics.py` и `docs/metrics.md`:
>
> - `CTR = clicks / impressions × 100`;
> - `CPC = cost / clicks`;
> - `Отказы = Σ(bounce_rate_i × visits_i) / Σ visits_i × 100%` (взвешенно по визитам; в сырых данных доля 0..1);
> - `Глубина = pageviews / visits`;
> - `Время на сайте = Σ(avg_visit_duration_i × visits_i) / Σ visits_i` (секунды, взвешенно по визитам);
> - `CR = goal_visits / visits × 100%`;
> - `CPA = cost / goal_visits`;
> - `CPO = cost / goal_visitors` (стоимость целевого посетителя; добавлена как отдельная метрика каталога);
> - `ROAS = revenue / cost × 100%`, `ROMI = (revenue − cost) / cost × 100%` — показываются только при наличии ценных целей (`revenue > 0`), иначе `null`;
> - при нулевом знаменателе относительная метрика возвращает `null` (не 0); поведенческие средние при отсутствии визитов равны 0;
> - вычисления ведутся в полной точности, округление — только при отображении: деньги и ROAS/ROMI — до целых, CTR/CR — 2 знака, отказы — 1 знак, глубина — 2 знака, время — целые секунды.
>
> Наборы метрик: KPI дашборда — `cost`, `clicks`, `ctr`, `cpc`, `visits`, `goal_visitors`, `cpa`, `roas`; полный список отчётов — `impressions`, `clicks`, `ctr`, `cpc`, `cost`, `visits`, `bounce_rate`, `depth`, `avg_visit_duration`, `goal_visitors`, `goal_visits`, `cr`, `cpa`, `revenue`, `roas`; графики — `cost`, `clicks`, `visits`, `goal_visitors`, `cpa`, `ctr`.
>
> **Ограничение целевых посетителей:** в дневных данных `visitors` и `goal_visitors` — уникальные посетители за день; при агрегации за период они суммируются (как в витринах), поэтому значение за период может превышать число уникальных посетителей за весь период. Для MVP это принятое упрощение; точные уникальные за период требуют отдельной выгрузки Метрики (кандидат на развитие).

**Где описано:** `docs/metrics.md`, `backend/app/services/metrics.py`.

## 5. Пороги значимости и каталог правил инсайтов

**Уточняет:** `context/insights.md` (разделы «Инсайты», «Порог значимости»), `context/README.md` («Что осталось на этап проектирования»).

**Предлагаемая формулировка:**

> Пороги и правила хранятся в `backend/app/config/rules.json` (без редактора в UI). Базовый порог значимости — **±20%**, для отдельных метрик он переопределён; минимальный объём данных задаётся по метрикам (в базовом периоде):
>
> | Метрика | Порог | Минимальный объём базы |
> |---|---|---|
> | `cost` | 20% | расход ≥ 3 000 ₽ |
> | `impressions` | 20% | показы ≥ 1 000 |
> | `clicks` | 20% | клики ≥ 100 |
> | `ctr` | 15% | клики ≥ 100 |
> | `cpc` | 15% | клики ≥ 100 |
> | `visits` | 20% | визиты ≥ 100 |
> | `bounce_rate` | 15% | визиты ≥ 100 |
> | `depth` | 15% | визиты ≥ 100 |
> | `avg_visit_duration` | 20% | визиты ≥ 100 |
> | `goal_visitors` | 20% | ≥ 5 |
> | `goal_visits` | 20% | ≥ 5 |
> | `cr` | 20% | визиты ≥ 100 |
> | `cpa` | 20% | достижения целей ≥ 5 |
> | `revenue` | 20% | выручка ≥ 5 000 ₽ |
> | `roas` | 20% | выручка ≥ 5 000 ₽ |
>
> Каталог правил инсайтов (11 правил, применяются к аккаунту и кампании; период по умолчанию — предыдущая неделя):
>
> | Код | Важность | Условие | Порог | Мин. база |
> |---|---|---|---|---|
> | `zero_conversions` | critical | расход без достижений целей | расход ≥ 3 000 ₽ | — |
> | `cpa_growth` | critical | CPA вырос | +25% | goal_visits ≥ 5 |
> | `cpa_improvement` | positive | CPA снизился | −20% | goal_visits ≥ 5 |
> | `ctr_drop` | warning | CTR упал | −20% | clicks ≥ 100 |
> | `ctr_growth` | positive | CTR вырос | +25% | clicks ≥ 100 |
> | `traffic_drop` | critical | визиты упали | −25% | visits ≥ 100 |
> | `traffic_growth` | positive | визиты выросли | +30% | visits ≥ 100 |
> | `cost_spike` | warning | расход вырос | +30% | cost ≥ 3 000 ₽ |
> | `cpc_growth` | warning | CPC вырос | +25% | clicks ≥ 100 |
> | `bounce_growth` | warning | отказы выросли | +20% | visits ≥ 100 |
> | `roas_drop` | warning | ROAS снизился | −25% | revenue ≥ 5 000 ₽ |
>
> Инсайты идемпотентны и дедуплицируются по `dedup_key` (`insights`), история хранится в `insight_history`; тексты детерминированы (шаблоны с подстановкой цифр, без LLM).

**Где описано:** `backend/app/config/rules.json`, `docs/user-guide.md` (§ 6), `docs/context-updates.md` (этот раздел).

## 6. Недельный вывод «Динамика за неделю» и хранение результата

**Уточняет:** `context/insights.md` (раздел «Недельный текстовый вывод»), `context/tech.md` (хранилище).

**Предлагаемая формулировка:**

> Результат недельного вывода кешируется в `weekly_summaries` (уникальный `summary_key`: аккаунт + модель атрибуции + неделя/базы; поля `week_start`, `week_end`, `base1_start`/`base1_end` — предыдущая неделя, сопоставимые дни, `base2_month`/`base2_days` — среднее за предыдущий календарный месяц, `attention` — блок «Требует внимания», `paragraphs`, `campaigns`, `deviations` — структурированный список отклонений для API, `text`, `is_current`). Отклонение считается значимым, если порог превышен хотя бы по одной из двух баз и выполнен минимальный объём данных базы. Недельный вывод всегда использует дефолтные базы (предыдущая неделя + среднее за предыдущий месяц) независимо от выбранной пользователем базы на дашборде.

**Где описано:** `docs/ER.md` (таблица `weekly_summaries`), `docs/api.md` (`/v1/weekly-summary`), `docs/metrics.md` (§ 8).

## 7. Демо-режим и CLI

**Уточняет:** `context/tech.md` (стек и запуск), `context/README.md` (доступы для разработки).

**Предлагаемая формулировка:**

> Предусмотрен **демо-режим** (`DEMO_MODE=true` по умолчанию, `SEED_DEMO_ON_STARTUP=true`, `DEMO_HISTORY_DAYS=730`): синтетические подключения, аккаунты, статистика за 2 года, цели, инсайты и цепочки визитов, имитация синхронизации с задержкой `SYNC_DEMO_DELAY`. Реальные ключи и OAuth-приложение Яндекса для запуска и демонстрации не нужны. Демо-учётки: `admin@director.local` / `Admin12345!` (администратор) и `user@director.local` / `User12345!` (пользователь); в production пароли меняются, демо-режим отключается (`DEMO_MODE=false`, `SEED_DEMO_ON_STARTUP=false`).
>
> CLI backend: `python -m app.cli seed --demo` — наполнение демо-данными; `python -m app.cli export-openapi docs/openapi.json` — выгрузка OpenAPI-схемы.

**Где описано:** `README.md`, `.env.example`, `docs/admin-guide.md`, `docs/openapi.json`.

## 8. Синхронизация, блокировки и хранение

**Уточняет:** `context/data.md` (раздел «Хранение и синхронизация»), `context/tech.md` (обновление данных, риски).

**Предлагаемая формулировка:**

> Задания синхронизации хранятся в `sync_runs`: `job_type` ∈ `initial` | `daily` | `manual` | `full_reload`; `status` (начиная с `queued`, далее `running` / `success` / `failed`), `progress` 0–100, `stage`, `period_start`/`period_end`, `error_message`, `attempts`, `details`. Параллельный запуск запрещён на уровне БД: активное задание удерживает уникальный `lock_key`. Ручное обновление по умолчанию — последние 14 дней (`SYNC_DEFAULT_DAYS=14`), ежедневное автообновление — в 00:00 `Europe/Moscow` (`SCHEDULER_HOUR_MSK=0`, `SCHEDULER_MINUTE_MSK=0`, `SCHEDULER_POLL_SECONDS=30`), при каждом запуске перечитываются последние 14 дней для учёта ретроспективных изменений Метрики; полная перезагрузка истории за 2 года — только отдельным явным действием с подтверждением. Ретраи: `SYNC_MAX_RETRIES=3`, `SYNC_RETRY_BACKOFF_SECONDS=0.5`; для API Яндекса — `YANDEX_API_MAX_RETRIES=4`, `YANDEX_API_BACKOFF_SECONDS=1.0`, таймаут 30 с.
>
> Глубина хранения — `RETENTION_DAYS=730` (2 года); данные старше удаляются. После загрузки автоматически пересчитываются витрины, ассоциированные конверсии, инсайты и недельная сводка.
>
> В production запускается **ровно один экземпляр backend** (в нём работают uvicorn и планировщик), чтобы не дублировать ежедневные запуски.

**Где описано:** `docs/ER.md` (`sync_runs`), `docs/deployment.md` (§ 12), `backend/app/config.py`.

## 9. Аутентификация, роли и хранение секретов

**Уточняет:** `context/ui.md` (авторизация и роли), `context/tech.md` (безопасность).

**Предлагаемая формулировка:**

> Веб-сессия — JWT (HS256, `SECRET_KEY`, срок жизни `ACCESS_TOKEN_EXPIRE_MINUTES=720`). Пароли — PBKDF2-SHA256 (260 000 итераций, случайная соль). Первый администратор задаётся `ADMIN_EMAIL` / `ADMIN_PASSWORD` / `ADMIN_NAME`, демо-пользователь — `DEMO_USER_*`. Роли: `admin` (настройки, подключение аккаунтов, синхронизация, пользователи, API-токены) и `user` (только просмотр; административные действия → 403). Неактивные пользователи не могут войти.
>
> OAuth-токены Яндекса хранятся в БД только в зашифрованном виде (`access_token_enc`, `refresh_token_enc`, Fernet; ключ из `TOKEN_ENCRYPTION_KEY`), автоматически обновляются; при отключении подключения удаляются. OAuth-`state` одноразовый, с TTL (`oauth_states`). API-токены: формат `drc_<random>`, в БД только SHA-256 хеш (`api_tokens.token_hash`), префикс для отображения, отзыв через `revoked_at`/`is_active`; аудит запросов — `api_token_usage`.

**Где описано:** `backend/app/security.py`, `backend/app/services/token_crypto.py`, `docs/ER.md`, `docs/admin-guide.md`.

## 10. Публичный API `/v1`

**Уточняет:** `context/api.md` (раздел «Технические детали»).

**Предлагаемая формулировка:**

> Базовый URL — `/v1`, только `GET`, авторизация `Authorization: Bearer drc_...` (read-only API-токен, выдаёт администратор). Ресурсы: `accounts`, `reports/campaigns`, `reports/campaigns/{campaign_ext}/items`, `reports/slices`, `reports/associated`, `insights`, `weekly-summary`, `meta/metrics`, `meta/attribution-models`, `meta/slices`. Успешные ответы — `{"data": ..., "meta": ...}` (у отчёта по кампаниям также `pagination`). Единый формат ошибок: `{"error": {"code": "...", "message": "...", "details": ...}}`; коды: `unauthorized`, `token_revoked`, `forbidden`, `account_not_found`, `not_found`, `method_not_allowed`, `validation_error`, `rate_limited`, `internal_error` (HTTP 401, 403, 404, 405, 422, 429, 500). Пагинация отчёта по кампаниям — `page`/`page_size` (1..100, по умолчанию 1/50), ответ `pagination: {page, page_size, total, total_pages}`; остальные эндпоинты возвращают данные целиком (срезы ограничены 400 строками с `truncated`). Лимит частоты — 120 запросов/мин на токен (`API_RATE_LIMIT_PER_MINUTE`), заголовки `X-RateLimit-Limit`/`X-RateLimit-Remaining`, при превышении `429` с `Retry-After`. Все активные токены видят все аккаунты (разграничение по аккаунтам в MVP не предусмотрено); `account_id` необязателен — по умолчанию первый аккаунт. Сырые данные наружу не отдаются.
>
> Периоды: `period` = `week` (по умолчанию; текущая неделя пн–вчера, в понедельник — последняя завершённая), `last_week`, `custom` + `date_from`/`date_to`. Базы: `base` = `default` (для `week` — две базы `previous_week` + `previous_month_avg`, иначе `previous_equal`), `previous_equal`, `previous_week`, `previous_month_avg`, `custom` + `base_from`/`base_to`. Модель атрибуции — `model` (`last` по умолчанию). Срезы — `slices` (группы `social`, `device`, `income`, `geo`; до 3 одновременно; для `income` — только директовские метрики, `meta.metric_scope = "direct"`). В дельтах: `current`, `base`, `change_abs`, `change_pct` (`null` при нулевой/отрицательной базе), `direction`, `base_zero`, `base_negative`. OpenAPI генерируется FastAPI (`/docs`, `/openapi.json`) и выгружается из каталога `backend` командой `python -m app.cli export-openapi ../docs/openapi.json`.

**Где описано:** `docs/api.md`, `docs/openapi.json`.

## 11. Развёртывание и эксплуатация

**Уточняет:** `context/tech.md` (хостинг, запуск в Docker).

**Предлагаемая формулировка:**

> Поставка — Docker Compose: `docker-compose.yml` для разработки (PostgreSQL 16 + backend с `--reload` + Vite dev server) и `docker-compose.prod.yml` для сервера (PostgreSQL без публикации порта, один экземпляр backend с миграциями `alembic upgrade head` при старте и healthcheck `/health`, frontend nginx 1.27 со статикой SPA, проксированием `/api/`, `/v1/`, `/health` и gzip; наружу публикуется только frontend). HTTPS — внешний reverse proxy (Caddy/Nginx) на хосте. Часовой пояс контейнеров и приложения — `Europe/Moscow`; служебные метки времени в БД — UTC. Бэкапы — `scripts/backup.sh` (`pg_dump` через `docker compose exec`, gzip, хранение 14 дней, cron) и `scripts/restore.sh`. Секреты — только в `.env` (`.env.example` с плейсхолдерами). CI — GitHub Actions: backend (Python 3.12, ruff, pytest) и frontend (Node 20, eslint, build, vitest).

**Где описано:** `README.md`, `docs/deployment.md`, `.env.example`, `.github/workflows/ci.yml`, `Makefile`.

## 12. Что ещё открыто и требует подтверждения

| Вопрос | Статус | Где закрывается |
|---|---|---|
| Реальные поля, лимиты и задержка Logs API Метрики Про | не проверено (нет доступа к счётчику Метрика Про) | T-015/T-016/T-023, `docs/adr/0001-visit-chains.md` § 5 |
| Точные лимиты API Директа и Метрики, пагинация, обновление refresh-токенов | требуют проверки на реальных аккаунтах | T-006, T-007, блок «Требует доступов заказчика» |
| Сопоставление справочников гео/устройств Директа и Метрики | требует сверки на реальных данных | T-006, T-007, T-014 |
| Точные уникальные посетители за период (сейчас — сумма дневных уникальных) | принятое упрощение MVP | кандидат на развитие после MVP |
| Схемы и параметры `/v1` | зафиксированы в `docs/api.md` и OpenAPI (`/docs`, `/openapi.json`); статическая выгрузка — `python -m app.cli export-openapi ../docs/openapi.json` | T-021, T-024, `docs/api.md`, `docs/openapi.json` |
| Сверка контрольных цифр с интерфейсами Директа и Метрики | не выполнена (нет доступов) | T-010, T-016, T-023 |


## 13. Конструктор отчёта: несколько группировок и уровни вложенности

**Уточняет:** `context/ui.md` (раздел «Отчёты»), `context/data.md` (раздел «Гранулярность»), `context/api.md` (раздел «Что отдаёт API»).

**Предлагаемая формулировка:**

> Вкладка «Кампании и группировки» раздела «Отчёты» позволяет выбрать до трёх группировок из набора `campaign` (Кампания), `group` (Группа объявлений), `ad` (Объявление) и задать порядок уровней вложенности (первый — верхний, последний — самый глубокий). Строки образуют дерево: родительские узлы агрегируют дочерние, узлы сворачиваются/разворачиваются, поиск фильтрует строки на всех выбранных уровнях с пересчётом итогов, сортировка применяется к каждому уровню, пагинация — по корневым узлам (10 на страницу в UI, до 100 в API). Если выбрана только группировка `campaign` — доступны полные метрики (Директ + Метрика, поведение, конверсии по выбранной модели атрибуции); если в наборе есть `group` или `ad` — отчёт показывает только метрики Директа (`impressions`, `clicks`, `ctr`, `cpc`, `cost`), так как Метрика собирает статистику только по кампаниям. Реализация: `backend/app/services/grouped_report.py`, `GET /api/reports/grouped`, `GET /api/reports/grouped/export.csv`, `GET /v1/reports/grouped`, `frontend/src/pages/reports/CampaignsTab.tsx`. Ограничение: не более 3000 различных узлов дерева (иначе `422 validation_error` с рекомендацией уточнить поиск).

**Где описано:** `docs/api.md` (`/v1/reports/grouped`), `docs/user-guide.md` (§ 3), `backend/tests/test_grouped_report.py`, `frontend/e2e/mvp.spec.ts`.
