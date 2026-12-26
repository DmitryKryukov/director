# ER-диаграмма и описание схемы БД

Источник истины — `backend/app/models.py` (SQLAlchemy 2.0, миграции Alembic в `backend/alembic/`). Документ описывает 23 таблицы, связи, ключи идемпотентности и правила хранения.

## Обзор

- **СУБД:** PostgreSQL 16 в Docker/prod; SQLite (`director.db`) допустима для локальной разработки и тестов. Типы полей переносимые (SQLAlchemy), JSON-поля хранятся как `JSON`.
- **Мультиаккаунтность:** корневая сущность данных Директа — `ad_accounts` (рекламный аккаунт/клиент), Метрики — `metrica_counters` (счётчик), связанный с рекламным аккаунтом через `linked_ad_account_id`. Все сырые данные, витрины, инсайты, сводки и ассоциированные конверсии привязаны к `account_id` (или `counter_id` + `account_id`), поэтому в одной БД можно вести несколько аккаунтов и клиентов одновременно.
- **Разделение raw ↔ mart:**
  - **raw** — сырые данные, загруженные из API (или сгенерированные демо-коннектором) на максимальной гранулярности: `direct_stats_daily`, `direct_goal_stats`, `metrica_stats_daily`, `metrica_goal_stats`, а также справочники структуры (`campaigns`, `ad_groups`, `ads`, `metrica_goals`) и `visit_chains`.
  - **mart** — пересчитываемые витрины для отчётов, дашборда, инсайтов и API: `mart_campaign_daily`, `mart_slice_daily`, `associated_conversions_daily` (+ кеш выводов `insights`, `weekly_summaries`). Витрины можно полностью пересобрать из raw-данных; повторная загрузка сырых данных не создаёт дублей (идемпотентный upsert).
- **Время:** даты статистики (`stat_date`, `period_start`/`period_end`, `week_start`/`week_end`) — календарные даты в часовом поясе `Europe/Moscow`. Служебные метки времени (`created_at`, `updated_at`, `loaded_at`, `generated_at` и т. п.) — наивные `DateTime` в UTC (`naive_utcnow()`), без хранения таймзоны.
- **Хранение 2 года:** `RETENTION_DAYS=730`; горизонт отчётов и произвольных периодов — не более 2 лет; данные старше 2 лет удаляются политикой хранения (T-010). `retention_days` не хранится в самих таблицах — горизонт задаётся конфигом и соблюдается коннекторами, синхронизацией и очисткой.

## ER-диаграмма

> Для читаемости на диаграмме у таблиц срезов показаны только ключевые поля; полный набор 10 колонок измерений (`DimsMixin`) одинаков для `direct_stats_daily`, `direct_goal_stats`, `metrica_stats_daily`, `metrica_goal_stats`, `mart_slice_daily`:
> `gender`, `age`, `income_grade`, `device_type`, `mobile_platform`, `os`, `browser`, `geo_country`, `geo_region`, `geo_city` — `String`, по умолчанию `""` (пустая строка = «не задано / все»).

```mermaid
erDiagram
    users ||--o{ connections : "connected_by"
    users ||--o{ oauth_states : "user_id"
    users |o--o{ sync_runs : "created_by"
    users |o--o{ api_tokens : "created_by"

    connections ||--o{ ad_accounts : "connection_id"
    connections ||--o{ metrica_counters : "connection_id"
    ad_accounts |o--o{ metrica_counters : "linked_ad_account_id"

    ad_accounts ||--o{ campaigns : "account_id"
    campaigns ||--o{ ad_groups : "campaign_id"
    ad_groups ||--o{ ads : "group_id"

    ad_accounts ||--o{ direct_stats_daily : "account_id"
    ad_accounts ||--o{ direct_goal_stats : "account_id"

    metrica_counters ||--o{ metrica_goals : "counter_id"
    ad_accounts |o--o{ metrica_goals : "account_id"
    metrica_counters ||--o{ metrica_stats_daily : "counter_id"
    ad_accounts |o--o{ metrica_stats_daily : "account_id"
    metrica_counters ||--o{ metrica_goal_stats : "counter_id"
    ad_accounts |o--o{ metrica_goal_stats : "account_id"

    ad_accounts ||--o{ mart_campaign_daily : "account_id"
    ad_accounts ||--o{ mart_slice_daily : "account_id"

    ad_accounts |o--o{ sync_runs : "account_id"

    ad_accounts ||--o{ insights : "account_id"
    insights |o--o{ insight_history : "insight_id"
    ad_accounts ||--o{ weekly_summaries : "account_id"

    api_tokens ||--o{ api_token_usage : "token_id"

    metrica_counters ||--o{ visit_chains : "counter_id"
    ad_accounts ||--o{ associated_conversions_daily : "account_id"

    users {
        int id PK
        string email UK
        string full_name
        string password_hash
        string role "admin | user"
        bool is_active
        datetime created_at
        datetime updated_at
    }

    connections {
        int id PK
        string provider "direct | metrica"
        string yandex_login
        text access_token_enc
        text refresh_token_enc
        datetime expires_at
        text scope
        string status
        text last_error
        int connected_by FK
        datetime created_at
        datetime updated_at
    }

    oauth_states {
        int id PK
        string state UK
        string provider
        int user_id FK
        string redirect_after
        bool used
        datetime created_at
        datetime expires_at
    }

    ad_accounts {
        int id PK
        int connection_id FK
        string external_id "UK с connection_id"
        string login
        string name
        string currency
        string timezone
        string status
        datetime last_synced_at
        datetime created_at
        datetime updated_at
    }

    metrica_counters {
        int id PK
        int connection_id FK
        string external_id "UK с connection_id"
        string name
        string site
        string status
        int linked_ad_account_id FK
        datetime last_synced_at
        datetime created_at
        datetime updated_at
    }

    campaigns {
        int id PK
        int account_id FK
        string external_id "UK с account_id"
        string name
        string campaign_type
        string state
        string status
        date start_date
        datetime created_at
        datetime updated_at
    }

    ad_groups {
        int id PK
        int campaign_id FK
        string external_id "UK с campaign_id"
        string name
        string state
        string status
        datetime created_at
        datetime updated_at
    }

    ads {
        int id PK
        int group_id FK
        string external_id "UK с group_id"
        string name
        string state
        string status
        datetime created_at
        datetime updated_at
    }

    direct_stats_daily {
        int id PK
        int account_id FK
        string level "campaign | group | ad"
        string campaign_ext
        string campaign_name
        string group_ext
        string group_name
        string ad_ext
        string ad_name
        date stat_date
        int impressions
        int clicks
        float cost
        string dims "10 колонок DimsMixin"
    }

    direct_goal_stats {
        int id PK
        int account_id FK
        string campaign_ext
        string campaign_name
        date stat_date
        string goal_key
        string goal_name
        string attribution_model
        float conversions
        float conversion_rate
        float cost_per_conversion
        float revenue
        float roi
        string dims "10 колонок DimsMixin"
    }

    metrica_goals {
        int id PK
        int counter_id FK
        int account_id FK
        string external_id "UK с counter_id"
        string name
        bool is_target
        bool is_revenue
        string status
        datetime created_at
    }

    metrica_stats_daily {
        int id PK
        int counter_id FK
        int account_id FK
        string campaign_ext
        string campaign_name
        date stat_date
        int visits
        int visitors
        int pageviews
        float bounce_rate "доля 0..1"
        float avg_visit_duration "сек"
        string dims "10 колонок DimsMixin"
    }

    metrica_goal_stats {
        int id PK
        int counter_id FK
        int account_id FK
        string campaign_ext
        string campaign_name
        date stat_date
        string attribution_model
        string goal_key
        string goal_name
        float goal_visits
        float goal_visitors
        float revenue
        string dims "10 колонок DimsMixin"
    }

    mart_campaign_daily {
        int id PK
        int account_id FK
        date stat_date
        string campaign_ext
        string campaign_name
        string attribution_model
        float impressions
        float clicks
        float cost
        float visits
        float visitors
        float pageviews
        float bounce_rate
        float avg_visit_duration
        float goal_visits
        float goal_visitors
        float revenue
    }

    mart_slice_daily {
        int id PK
        int account_id FK
        date stat_date
        string campaign_ext
        string attribution_model
        string dims "gender, age, income_grade, device_type, mobile_platform, os, browser, geo_country, geo_region, geo_city"
        float direct_impressions
        float direct_clicks
        float direct_cost
        float visits
        float visitors
        float pageviews
        float bounce_rate
        float avg_visit_duration
        float goal_visits
        float goal_visitors
        float revenue
        float direct_conversions
        float direct_revenue
    }

    sync_runs {
        int id PK
        int account_id FK
        string job_type "initial | daily | manual | full_reload"
        string status "queued | running | success | failed"
        int progress "0..100"
        string stage
        date period_start
        date period_end
        string lock_key UK
        text error_message
        int attempts
        int created_by FK
        datetime created_at
        datetime started_at
        datetime finished_at
        json details
    }

    insights {
        int id PK
        int account_id FK
        string rule_code
        string severity "critical | warning | positive"
        string entity_type "account | campaign"
        string entity_name
        string entity_ref
        date period_start
        date period_end
        string base_key
        date base_start
        date base_end
        string title
        text explanation
        json metrics
        text recommendation
        string dedup_key UK
        bool is_active
        int times_seen
        datetime first_detected_at
        datetime last_detected_at
    }

    insight_history {
        int id PK
        int insight_id FK
        string dedup_key
        json payload
        datetime generated_at
    }

    weekly_summaries {
        int id PK
        string summary_key UK
        int account_id FK
        string attribution_model
        date week_start
        date week_end
        date base1_start
        date base1_end
        string base2_month "YYYY-MM"
        int base2_days
        json meta
        json attention
        json paragraphs
        json campaigns
        json deviations
        text text
        datetime generated_at
        bool is_current
    }

    api_tokens {
        int id PK
        string name
        string token_hash UK
        string token_prefix
        int created_by FK
        datetime created_at
        datetime last_used_at
        datetime revoked_at
        bool is_active
        int request_count
    }

    api_token_usage {
        int id PK
        int token_id FK
        string method
        string path
        int status_code
        string ip
        datetime created_at
    }

    visit_chains {
        int id PK
        int counter_id FK
        string visitor_id
        string visit_id "UK с counter_id, version"
        datetime visit_time
        string source_name
        string source_engine
        string campaign_ext
        string utm_source
        string utm_campaign
        json goals
        bool is_direct_visit
        int version
        int sign
        datetime loaded_at
    }

    associated_conversions_daily {
        int id PK
        int account_id FK
        date stat_date
        string campaign_ext
        string campaign_name
        string last_source
        string goal_key
        float associated_conversions
        float associated_visitors
    }
```

## Таблицы по группам

### 1. Пользователи и подключения

| Таблица | Назначение | Ключи и особенности |
|---|---|---|
| `users` | Пользователи веб-интерфейса: администратор и пользователь | PK `id`; уникальный `email`; `password_hash` (PBKDF2-SHA256); `role` = `admin` / `user`; `is_active` |
| `connections` | Подключения к Яндексу по OAuth (отдельно для Директа и Метрики) | PK `id`; `provider` = `direct` / `metrica`; `access_token_enc` / `refresh_token_enc` — шифротекст Fernet (ключ из `TOKEN_ENCRYPTION_KEY`), открытые токены не хранятся; `expires_at`, `status`, `last_error`; FK `connected_by → users.id` (`SET NULL`); при удалении подключения каскадно удаляются его аккаунты/счётчики |
| `oauth_states` | Одноразовые `state`-параметры OAuth-потока с TTL | PK `id`; уникальный `state`; `used`, `expires_at`; FK `user_id → users.id` (`CASCADE`) |
| `ad_accounts` | Рекламные аккаунты (клиенты) Яндекс Директа | PK `id`; FK `connection_id → connections.id` (`CASCADE`); уникальность `(connection_id, external_id)`; `login`, `name`, `currency`, `timezone`, `status`, `last_synced_at` |
| `metrica_counters` | Счётчики Яндекс Метрики | PK `id`; FK `connection_id → connections.id` (`CASCADE`); уникальность `(connection_id, external_id)`; FK `linked_ad_account_id → ad_accounts.id` (`SET NULL`) — связь счётчика с рекламным аккаунтом для склейки Директ ↔ Метрика; `site`, `status`, `last_synced_at` |

### 2. Структура Директа

| Таблица | Назначение | Ключи и особенности |
|---|---|---|
| `campaigns` | Кампании Директа | PK `id`; FK `account_id → ad_accounts.id` (`CASCADE`); уникальность `(account_id, external_id)`; `name`, `campaign_type`, `state`, `status`, `start_date` |
| `ad_groups` | Группы объявлений | PK `id`; FK `campaign_id → campaigns.id` (`CASCADE`); уникальность `(campaign_id, external_id)` |
| `ads` | Объявления | PK `id`; FK `group_id → ad_groups.id` (`CASCADE`); уникальность `(group_id, external_id)` |

Иерархия: аккаунт → кампания → группа → объявление. В сырых таблицах и витринах дополнительно хранятся внешние идентификаторы и имена (`campaign_ext`, `group_ext`, `ad_ext`) — денормализация, чтобы отчёты не зависели от наличия строки в справочнике (например, для удалённых кампаний).

### 3. Сырые данные Директа

| Таблица | Назначение | Ключи и особенности |
|---|---|---|
| `direct_stats_daily` | Показы, клики, расход по дням | PK `id`; FK `account_id → ad_accounts.id` (`CASCADE`). Уникальный ключ идемпотентности: `(account_id, level, campaign_ext, group_ext, ad_ext, stat_date, gender, age, income_grade, device_type, mobile_platform, os, browser, geo_country, geo_region, geo_city)`. `level` = `campaign` / `group` / `ad`; для уровня кампании `group_ext` и `ad_ext` пустые. Индекс `(account_id, stat_date)` |
| `direct_goal_stats` | Конверсионные метрики Директа по целям и моделям атрибуции | PK `id`; FK `account_id` (`CASCADE`). Уникальный ключ: `(account_id, campaign_ext, stat_date, goal_key, attribution_model, *10 dims)`. Поля: `conversions`, `conversion_rate`, `cost_per_conversion`, `revenue`, `roi` — как отдаёт API Директа (`Conversions_<goal>_<model>`, `Revenue_...`, `GoalsRoi_...`). Индекс `(account_id, stat_date)` |

### 4. Сырые данные Метрики

| Таблица | Назначение | Ключи и особенности |
|---|---|---|
| `metrica_goals` | Справочник целей счётчика (включая ценные) | PK `id`; FK `counter_id → metrica_counters.id` (`CASCADE`); FK `account_id → ad_accounts.id` (`SET NULL`); уникальность `(counter_id, external_id)`; `is_target` (цель учитывается как целевая), `is_revenue` (цель с ценностью) |
| `metrica_stats_daily` | Поведенческие метрики по дням: визиты, посетители, просмотры, отказы, время на сайте | PK `id`; FK `counter_id` (`CASCADE`), FK `account_id` (`SET NULL`). Уникальный ключ: `(counter_id, campaign_ext, stat_date, *10 dims)`. `bounce_rate` хранится как доля `0..1` (в метриках отдаётся в процентах, см. `docs/metrics.md`); `avg_visit_duration` — секунды. Индекс `(account_id, stat_date)` |
| `metrica_goal_stats` | Достижения целей, целевые посетители, выручка по дням, целям и моделям атрибуции | PK `id`; FK `counter_id` (`CASCADE`), FK `account_id` (`SET NULL`). Уникальный ключ: `(counter_id, campaign_ext, stat_date, attribution_model, goal_key, *10 dims)`. `attribution_model` ∈ `last`, `cross_device_last_significant`, `cross_device_first`, `automatic`. Индекс `(account_id, stat_date)` |

### 5. Витрины (mart)

| Таблица | Назначение | Ключи и особенности |
|---|---|---|
| `mart_campaign_daily` | Объединённая дневная витрина по аккаунту → кампании → модели атрибуции | PK `id`; FK `account_id` (`CASCADE`). Уникальный ключ: `(account_id, stat_date, campaign_ext, attribution_model)`. Содержит метрики Директа (`impressions`, `clicks`, `cost`) и Метрики (`visits`, `visitors`, `pageviews`, `bounce_rate`, `avg_visit_duration`, `goal_visits`, `goal_visitors`, `revenue`). Индекс `(account_id, stat_date, attribution_model)`. Несуммарные поля (`bounce_rate`, `avg_visit_duration`) хранятся как доли/средние для строки; при агрегации по периоду пересчитываются взвешенно (см. `docs/metrics.md`) |
| `mart_slice_daily` | Дневная витрина по срезам (до 10 измерений одновременно) | PK `id`; FK `account_id` (`CASCADE`). Уникальный ключ: `(account_id, stat_date, campaign_ext, attribution_model, *10 dims)`. Директовские поля: `direct_impressions`, `direct_clicks`, `direct_cost`, `direct_conversions`, `direct_revenue`; метрики Метрики: `visits`, `visitors`, `pageviews`, `bounce_rate`, `avg_visit_duration`, `goal_visits`, `goal_visitors`, `revenue`. Срез `income_grade` (платёжеспособность) заполняется только в директовских полях — в Метрике его нет. Индекс `(account_id, stat_date, attribution_model)` |

Витрины пересчитываются после каждой синхронизации (в том числе за последние 14 дней — из-за ретроспективных изменений Метрики) и идемпотентны за счёт уникальных ключей: upsert по ключу, устаревшие строки за пересчитываемый период удаляются/перезаписываются.

### 6. Синхронизация

| Таблица | Назначение | Ключи и особенности |
|---|---|---|
| `sync_runs` | Задания и запуски синхронизации | PK `id`; FK `account_id → ad_accounts.id` (`SET NULL`), FK `created_by → users.id` (`SET NULL`). `job_type` = `initial` (первичная загрузка 2 лет) / `daily` (00:00 МСК) / `manual` (ручной период, по умолчанию 14 дней) / `full_reload` (полная перезагрузка 2 лет); `status` = `queued` / `running` / `success` / `failed` (+ возможные промежуточные, см. код); `progress` 0–100, `stage`, `period_start`, `period_end`, `error_message`, `attempts`, `details` (JSON). **`lock_key`** — уникальный ключ активной блокировки: гарантирует отсутствие параллельных запусков (в БД может быть только одна строка с данным `lock_key`; после завершения задания ключ освобождается/сбрасывается) |

### 7. Инсайты и недельные сводки

| Таблица | Назначение | Ключи и особенности |
|---|---|---|
| `insights` | Актуальные выводы-инсайты | PK `id`; FK `account_id` (`CASCADE`). `rule_code` — код правила из `backend/app/config/rules.json`; `severity` = `critical` / `warning` / `positive`; `entity_type` = `account` / `campaign`; `entity_name`, `entity_ref`; `period_start`/`period_end`, `base_key`, `base_start`/`base_end`; `title`, `explanation`, `metrics` (JSON с цифрами-подтверждениями), `recommendation`; **уникальный `dedup_key`** — идемпотентность и дедупликация между пересчётами; `is_active`, `times_seen`, `first_detected_at`, `last_detected_at` |
| `insight_history` | История сгенерированных инсайтов (снимки) | PK `id`; FK `insight_id → insights.id` (`SET NULL`); `dedup_key` (индекс), `payload` JSON, `generated_at` |
| `weekly_summaries` | Кеш недельного текстового вывода «Динамика за неделю» | PK `id`; FK `account_id` (`CASCADE`); **уникальный `summary_key`** (ключ аккаунт + модель + неделя/база); `attribution_model`; `week_start`/`week_end`, база 1 (`base1_start`/`base1_end` — предыдущая неделя, сопоставимые дни), база 2 (`base2_month`, `base2_days` — среднее за предыдущий месяц); `meta`, `attention` (блок «Требует внимания»), `paragraphs`, `campaigns`, `deviations` (структурированный список отклонений), `text`, `generated_at`, `is_current` |

### 8. API-токены

| Таблица | Назначение | Ключи и особенности |
|---|---|---|
| `api_tokens` | API-токены внешних систем (read-only) | PK `id`; уникальный `token_hash` (SHA-256 от токена; открытый токен `drc_…` показывается администратору один раз и в БД не хранится); `token_prefix` — маска для отображения; `created_by → users.id` (`SET NULL`); `created_at`, `last_used_at`, `revoked_at`, `is_active`, `request_count` |
| `api_token_usage` | Аудит использования API-токенов | PK `id`; FK `token_id → api_tokens.id` (`CASCADE`); `method`, `path`, `status_code`, `ip`, `created_at`. Индекс `(token_id, created_at)` |

### 9. Цепочки визитов и ассоциированные конверсии

| Таблица | Назначение | Ключи и особенности |
|---|---|---|
| `visit_chains` | Версионированные визиты посетителей Метрики (для ассоциированных конверсий; механизм — Logs API, см. `docs/adr/0001-visit-chains.md`) | PK `id`; FK `counter_id → metrica_counters.id` (`CASCADE`). **Уникальный ключ `(counter_id, visit_id, version)`** — каждая версия визита хранится отдельно; `sign` (+1 — актуальная версия, −1 — отменённая) и `version` позволяют схлопывать версии по правилам `ReplacingMergeTree` / `sum(Sign)`. `visitor_id`, `visit_time`, `source_name`, `source_engine`, `campaign_ext`, `utm_source`, `utm_campaign`, `goals` (JSON), `is_direct_visit`, `loaded_at`. Индекс `(counter_id, visitor_id)` для построения цепочек |
| `associated_conversions_daily` | Дневные агрегаты ассоциированных конверсий по кампаниям Директа | PK `id`; FK `account_id` (`CASCADE`). Уникальный ключ: `(account_id, stat_date, campaign_ext, last_source, goal_key)`. `goal_key` — идентификатор цели (значение по умолчанию в модели `'__all__'`; прототип расчёта пишет фактические id целей, сводка по всем целям агрегируется в отчёте); `associated_conversions`, `associated_visitors`, `campaign_name`. Индекс `(account_id, stat_date)` |

## Правила идемпотентности (уникальные ключи)

Повторная загрузка тех же данных (ретрай, ручное обновление, перезагрузка истории) не создаёт дублей — все записи пишутся через upsert по уникальному ключу:

| Таблица | Уникальный ключ |
|---|---|
| `users` | `email` |
| `oauth_states` | `state` |
| `ad_accounts` | `(connection_id, external_id)` |
| `metrica_counters` | `(connection_id, external_id)` |
| `campaigns` | `(account_id, external_id)` |
| `ad_groups` | `(campaign_id, external_id)` |
| `ads` | `(group_id, external_id)` |
| `metrica_goals` | `(counter_id, external_id)` |
| `direct_stats_daily` | `(account_id, level, campaign_ext, group_ext, ad_ext, stat_date, *dims)` |
| `direct_goal_stats` | `(account_id, campaign_ext, stat_date, goal_key, attribution_model, *dims)` |
| `metrica_stats_daily` | `(counter_id, campaign_ext, stat_date, *dims)` |
| `metrica_goal_stats` | `(counter_id, campaign_ext, stat_date, attribution_model, goal_key, *dims)` |
| `mart_campaign_daily` | `(account_id, stat_date, campaign_ext, attribution_model)` |
| `mart_slice_daily` | `(account_id, stat_date, campaign_ext, attribution_model, *dims)` |
| `sync_runs` | `lock_key` (частичная уникальность: непустые значения уникальны) |
| `insights` | `dedup_key` |
| `weekly_summaries` | `summary_key` |
| `api_tokens` | `token_hash` |
| `visit_chains` | `(counter_id, visit_id, version)` |
| `associated_conversions_daily` | `(account_id, stat_date, campaign_ext, last_source, goal_key)` |

Дополнительно:

- **Версии визитов.** Визит может прийти повторно с новой версией (`version` увеличивается) или с `sign = -1` (отмена). Актуальное состояние визита — последняя версия с учётом `sign`; агрегаты `associated_conversions_daily` пересчитываются за затронутый период после загрузки.
- **Пересчёт витрин.** Синхронизация пишет raw-данные, затем пересчитывает `mart_campaign_daily`, `mart_slice_daily`, `associated_conversions_daily`, инсайты и недельные сводки за затронутый период (включая последние 14 дней из-за ретроспективных изменений Метрики). Витрины — производные от raw, поэтому расхождений «двойной записи» не возникает.
- **Инсайты и сводки.** `dedup_key` / `summary_key` обеспечивают обновление существующей записи вместо создания дубля при каждом пересчёте.

## Хранение 2 года и мультиаккаунтность

- **Горизонт 2 года.** `RETENTION_DAYS=730`; первичная загрузка при подключении аккаунта — вся доступная история за 2 года; произвольные периоды в UI/API ограничены 2 годами; данные старше 730 дней удаляются из raw, витрин и цепочек визитов (T-010). Кеш инсайтов/сводок и аудит API-токенов — служебные, чистятся по тем же/отдельным правилам.
- **Мультиаккаунтность.**
  - один `connections` (OAuth-подключение) → много `ad_accounts` и/или `metrica_counters`;
  - счётчик Метрики связывается с рекламным аккаунтом через `metrica_counters.linked_ad_account_id`, поэтому один счётчик может обслуживать один или несколько аккаунтов (в текущей модели — один `linked_ad_account_id` на счётчик; для нескольких аккаунтов используются отдельные счётчики/связи);
  - во всех raw- и mart-таблицах есть `account_id` (в таблицах Метрики — `counter_id` + опциональный `account_id`);
  - запросы отчётов, инсайтов и API всегда фильтруются по аккаунту; API-токены дают доступ на чтение ко всем аккаунтам (разграничение по аккаунтам не предусмотрено MVP).
- **Связь Директ ↔ Метрика.** Склейка выполняется по `campaign_ext` (идентификатор кампании Директа, извлечённый из UTM-меток/авторазметки `yclid`) и по `linked_ad_account_id`; справочники срезов нормализуются в общие строковые значения (`gender`, `age`, `device_type`, `geo_*` и т. д.).
