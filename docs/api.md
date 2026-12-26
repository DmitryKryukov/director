# API для внешних систем (`/v1`)

Руководство по публичному read-only API Director для внутренних систем и BI. API отдаёт только агрегированные отчёты, выводы и недельную сводку; сырые данные (визиты, клики, цепочки визитов) наружу не отдаются.

> **Точные схемы запросов и ответов — в OpenAPI-спецификации, которая генерируется FastAPI автоматически.** На запущенном backend доступны `/docs` (Swagger UI) и `/openapi.json`; статическая копия для репозитория лежит в [`docs/openapi.json`](openapi.json) и обновляется из каталога `backend` командой `python -m app.cli export-openapi ../docs/openapi.json`. Ниже описано фактическое поведение API; при расхождениях ориентируйтесь на `/openapi.json`.

## 1. Базовые соглашения

- **Базовый URL:** `https://<ваш-домен>/v1` (в dev: `http://localhost:8000/v1` или через frontend `http://localhost:5173/v1`).
- **Формат:** REST + JSON (`Content-Type: application/json; charset=utf-8`), только чтение (`GET`).
- **Версия:** `/v1`.
- **Авторизация:** API-токен в заголовке:

  ```http
  Authorization: Bearer drc_xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx
  ```

  Токены выдаёт администратор в разделе «Настройки» → «API-токены» (см. `docs/admin-guide.md`). Открытый токен показывается один раз; в БД хранится только его SHA-256 хеш. Неверный или отсутствующий токен → `401 unauthorized`, отозванный → `401 token_revoked`.
- **Аккаунт:** параметр `account_id` необязателен — по умолчанию берётся первый подключённый аккаунт. Все активные токены имеют доступ ко всем подключённым аккаунтам (разграничение по аккаунтам в MVP не предусмотрено).
- **Формат ответа:** успешные ответы — объект с полем `data` и сопроводительным `meta` (для списковых отчётов добавляется `pagination`).
- **Даты:** `YYYY-MM-DD`, границы дней — по Москве (`Europe/Moscow`); `date_to` не позже вчерашнего дня; максимальная длина периода — 730 дней (2 года).
- **Метрики:** ключи и формулы — в `docs/metrics.md`; машинно-читаемый каталог — `GET /v1/meta/metrics`.

## 2. Ошибки

Единый формат ответа при любой ошибке:

```json
{
  "error": {
    "code": "validation_error",
    "message": "Некорректные параметры запроса.",
    "details": [
      {"loc": "query.date_from", "message": "Input should be a valid date"}
    ]
  }
}
```

- `code` — машиночитаемый код (`snake_case`);
- `message` — понятное человеку описание на русском;
- `details` — детали (список ошибок валидации, объект с параметрами) или `null`.

| HTTP-статус | Код (`error.code`) | Когда возникает |
|---|---|---|
| 401 | `unauthorized` | Нет заголовка `Authorization`, неверный токен |
| 401 | `token_revoked` | Токен отозван администратором |
| 403 | `forbidden` | Действие недоступно (API только read-only) |
| 404 | `account_not_found` | Аккаунт с указанным `account_id` не найден (в отчётах) |
| 404 | `not_found` | Ресурс/маршрут не найден; для части эндпоинтов (например, `insights`) — нет подключённых аккаунтов |
| 405 | `method_not_allowed` | Метод не поддерживается (разрешён только `GET`) |
| 422 | `validation_error` | Ошибка валидации параметров: неверная дата, модель, база, срез, превышение лимитов |
| 429 | `rate_limited` | Превышен лимит запросов (окно — 1 минута) |
| 500 | `internal_error` | Внутренняя ошибка сервера |

## 3. Пагинация

Для списковых ответов используется постраничная пагинация (`GET /v1/reports/campaigns`):

- `page` — номер страницы, начиная с 1 (по умолчанию `1`);
- `page_size` — размер страницы, от 1 до 100 (по умолчанию `50`).

Ответ содержит блок `pagination`:

```json
{
  "data": [],
  "pagination": {"page": 1, "page_size": 50, "total": 0, "total_pages": 1},
  "meta": {}
}
```

- `total` — общее число строк до разбиения на страницы;
- `total_pages` — общее число страниц (минимум 1);
- если запрошенная `page` больше `total_pages`, сервер возвращает последнюю страницу.

Остальные эндпоинты возвращают данные целиком (срезы ограничены 400 строками с признаком `truncated` и предупреждением; инсайты и позиции отчёта ассоциированных конверсий — без пагинации).

## 4. Ограничение частоты запросов

- Лимит: **120 запросов в минуту на API-токен** (`API_RATE_LIMIT_PER_MINUTE`).
- В ответах (включая успешные) возвращаются заголовки `X-RateLimit-Limit` и `X-RateLimit-Remaining`.
- При превышении — `429 Too Many Requests`, заголовок `Retry-After` (секунды) и тело:

  ```json
  {
    "error": {
      "code": "rate_limited",
      "message": "Превышен лимит запросов. Повторите запрос позже.",
      "details": {"limit_per_minute": 120, "retry_after_seconds": 12.3}
    }
  }
  ```

- Каждый запрос с валидным токеном фиксируется в аудите (`api_token_usage`: метод, путь, код ответа, IP, время) и увеличивает `request_count` токена.

## 5. Периоды, базы сравнения и атрибуция

Общие параметры отчётных эндпоинтов:

| Параметр | Значения | Описание |
|---|---|---|
| `account_id` | integer | ID аккаунта из `GET /v1/accounts`; по умолчанию — первый подключённый |
| `period` | `week` (по умолчанию), `last_week`, `custom` | `week` — текущая календарная неделя пн–вчера (в понедельник — последняя завершённая неделя); `last_week` — последняя завершённая неделя пн–вс; `custom` — произвольный период, задаётся `date_from` и `date_to` (не позже вчера, до 730 дней) |
| `date_from`, `date_to` | date (`YYYY-MM-DD`) | Используются при `period=custom` |
| `base` | `default` (по умолчанию), `previous_equal`, `previous_week`, `previous_month_avg`, `custom` | База сравнения. `default`: для `period=week` возвращаются **две базы** — `previous_week` (предыдущая неделя, сопоставимые дни) и `previous_month_avg` (среднее за предыдущий календарный месяц в пересчёте на то же число дней); для остальных периодов — `previous_equal` (предыдущий равный период) |
| `base_from`, `base_to` | date | Произвольная база при `base=custom` (до 730 дней) |
| `model` | `last` (по умолчанию), `cross_device_last_significant`, `cross_device_first`, `automatic` | Модель атрибуции. Влияет только на конверсионные метрики (`goal_visits`, `goal_visitors`, `revenue`, `cr`, `cpa`, `cpo`, `roas`, `romi`) |

В ответах период и базы возвращаются в `meta` (для отчётов — также в `data`):

- период: `{"start", "end", "label", "preset", "days", "is_last_completed_week"}`;
- база: `{"key", "label", "start", "end", "days", "kind", "month_label"}`.

Формат дельт по каждой метрике (`deltas`):

```json
{
  "current": 45200,
  "base": 40100,
  "change_abs": 5100,
  "change_pct": 12.72,
  "direction": "up",
  "base_zero": false,
  "base_negative": false
}
```

При нулевой или отрицательной базе `change_pct = null` (`base_zero` / `base_negative` = `true`), `direction` = `up` / `down` / `flat` / `none`.

## 6. Эндпоинты

### `GET /v1/accounts` — подключённые аккаунты

Список рекламных аккаунтов Директа.

```bash
curl -sS -H "Authorization: Bearer $DIRECTOR_TOKEN" \
  "https://director.example.ru/v1/accounts"
```

```json
{
  "data": [
    {
      "id": 1,
      "name": "Демо-аккаунт",
      "login": "demo-account",
      "external_id": "12345678",
      "status": "active",
      "last_synced_at": "2026-12-25T21:05:00"
    }
  ]
}
```

### `GET /v1/reports/campaigns` — отчёт по кампаниям

Метрики по кампаниям Директа за период с дельтами к выбранной базе (базам) и моделью атрибуции.

Дополнительные параметры:

- `sort` — ключ метрики (`cost` по умолчанию, `clicks`, `ctr`, `cpa`, `goal_visitors`, …) либо `campaign_name` / `campaign_ext`;
- `order` — `desc` (по умолчанию) или `asc`;
- `search` — поиск по названию кампании или `campaign_ext`;
- `page`, `page_size` — пагинация.

```bash
curl -sS -H "Authorization: Bearer $DIRECTOR_TOKEN" \
  "https://director.example.ru/v1/reports/campaigns?account_id=1&period=custom&date_from=2026-12-14&date_to=2026-12-20&base=previous_week&model=last&page=1&page_size=50&sort=cost&order=desc"
```

Пример ответа (сокращённо):

```json
{
  "data": [
    {
      "campaign_ext": "101",
      "campaign_name": "Поиск — бренд",
      "values": {"impressions": 28400, "clicks": 1840, "ctr": 6.48, "cpc": 24.57, "cost": 45200, "visits": 1710, "goal_visitors": 36, "goal_visits": 41, "cr": 2.4, "cpa": 1102.44, "revenue": 158200, "roas": 350},
      "bases": [
        {
          "key": "previous_week",
          "label": "Предыдущая неделя (сопоставимые дни)",
          "start": "2026-12-07",
          "end": "2026-12-13",
          "days": 7,
          "values": {"cost": 40100, "clicks": 1760},
          "deltas": {
            "cost": {"current": 45200, "base": 40100, "change_abs": 5100, "change_pct": 12.72, "direction": "up", "base_zero": false, "base_negative": false}
          }
        }
      ]
    }
  ],
  "pagination": {"page": 1, "page_size": 50, "total": 1, "total_pages": 1},
  "meta": {
    "account": {"id": 1, "name": "Демо-аккаунт"},
    "period": {"preset": "custom", "start": "2026-12-14", "end": "2026-12-20", "label": "14.12.2026 – 20.12.2026", "days": 7, "is_last_completed_week": false},
    "bases": [{"key": "previous_week", "label": "Предыдущая неделя (сопоставимые дни)", "start": "2026-12-07", "end": "2026-12-13", "days": 7, "kind": "range", "month_label": null}],
    "model": "last",
    "model_label": "Последний переход",
    "metric_keys": ["impressions", "clicks", "ctr", "cpc", "cost", "visits", "bounce_rate", "depth", "avg_visit_duration", "goal_visitors", "goal_visits", "cr", "cpa", "revenue", "roas"],
    "metrics": {"cost": {"key": "cost", "label": "Расход", "unit": "money", "precision": 0, "higher_is_better": null}},
    "sort": "cost",
    "order": "desc",
    "search": ""
  }
}
```

### `GET /v1/reports/campaigns/{campaign_ext}/items` — детализация кампании

Детализация до групп объявлений и объявлений. `{campaign_ext}` — внешний идентификатор кампании.

Параметры: `account_id`, `period`, `date_from`, `date_to`, `base`, `base_from`, `base_to`, `model`.

Особенность: детализация содержит **метрики Директа** (`impressions`, `clicks`, `ctr`, `cpc`, `cost`) с дельтами к базам — Метрика собирает статистику только по кампаниям (UTM), поэтому визиты и конверсии на уровне групп/объявлений недоступны.

```bash
curl -sS -H "Authorization: Bearer $DIRECTOR_TOKEN" \
  "https://director.example.ru/v1/reports/campaigns/101/items?account_id=1&period=last_week&base=previous_equal"
```

Пример ответа (сокращённо):

```json
{
  "data": {
    "campaign_ext": "101",
    "campaign_name": "Поиск — бренд",
    "metrics": ["impressions", "clicks", "ctr", "cpc", "cost"],
    "groups": [
      {
        "ext": "2001",
        "name": "Группа — брендовые запросы",
        "level": "group",
        "values": {"impressions": 15000, "clicks": 980, "ctr": 6.53, "cpc": 25.1, "cost": 24598},
        "bases": [{"key": "previous_equal", "label": "Предыдущий равный период", "values": {}, "deltas": {}}],
        "ads": [
          {"ext": "3001", "name": "Объявление 1", "level": "ad", "values": {}, "bases": []}
        ]
      }
    ],
    "note": "Детализация до групп и объявлений доступна по данным Директа: Метрика собирает статистику только по кампаниям (UTM)."
  },
  "meta": {
    "account": {"id": 1, "name": "Демо-аккаунт"},
    "period": {"preset": "last_week", "start": "2026-12-14", "end": "2026-12-20", "label": "Предыдущая неделя", "days": 7, "is_last_completed_week": true},
    "bases": [],
    "note": "Детализация до групп и объявлений содержит метрики Директа: Метрика собирает статистику только по кампаниям."
  }
}
```

### `GET /v1/reports/grouped` — отчёт с настраиваемыми группировками и вложенностью

Иерархический отчёт: можно выбрать несколько группировок (до трёх) и задать порядок уровней вложенности.

Параметры (дополнительно к общим `account_id`, `period`, `date_from`, `date_to`, `base`, `base_from`, `base_to`, `model`):

- `group_by` — ключи группировок через запятую **в порядке вложенности** (первый — верхний уровень, последний — самый глубокий); по умолчанию `campaign`:
  - `campaign` — Кампания;
  - `group` — Группа объявлений;
  - `ad` — Объявление.
  - Примеры: `group_by=campaign,group,ad` (кампания → группа → объявление), `group_by=group,campaign` (группа → кампания), `group_by=group,ad` (группа → объявление). Повтор, неизвестный ключ или пустой список → `422 validation_error`.
- `sort` — ключ метрики (`cost` по умолчанию) либо `label` (сортировка по названию); сортировка применяется к корневым и дочерним узлам на каждом уровне;
- `order` — `desc` (по умолчанию) или `asc`;
- `search` — поиск по названию или ID на выбранных уровнях; строки, не прошедшие фильтр, исключаются, а итоги родительских узлов пересчитываются по оставшимся строкам;
- `page`, `page_size` — пагинация по **корневым** узлам (1..100, по умолчанию 1/50); каждый корень возвращается вместе со всем поддеревом.

Область метрик (`meta.metric_scope`):

- **`full`** — только для `group_by=campaign`: метрики Директа и Метрики, поведение и конверсии с учётом `model` (как в `/v1/reports/campaigns`);
- **`direct`** — если выбрана группировка `group` или `ad`: доступны только метрики Директа (`impressions`, `clicks`, `ctr`, `cpc`, `cost`), так как Метрика собирает статистику только по кампаниям. В `meta.note` возвращается пояснение.

Узел дерева (`data[*]` и `children[*]`): `key`, `grouping`, `grouping_label`, `value`, `label`, `level`, `path`, `values`, `bases` (с `values` и `deltas` по каждой базе), `has_children`, `children`. Если различных узлов больше 3000, возвращается `422 validation_error` с рекомендацией уточнить поиск.

```bash
curl -sS -H "Authorization: Bearer $DIRECTOR_TOKEN" \
  "https://director.example.ru/v1/reports/grouped?account_id=1&period=last_week&group_by=campaign,group,ad&sort=cost&order=desc&page=1&page_size=50"
```

Пример ответа (сокращённо):

```json
{
  "data": [
    {
      "key": "campaign=101",
      "grouping": "campaign",
      "grouping_label": "Кампания",
      "value": "101",
      "label": "Поиск — бренд",
      "level": 1,
      "path": ["101"],
      "values": {"impressions": 28400, "clicks": 1840, "ctr": 6.48, "cpc": 24.57, "cost": 45200},
      "bases": [{"key": "previous_week", "label": "Предыдущая неделя", "values": {}, "deltas": {}}],
      "has_children": true,
      "children": [
        {
          "key": "campaign=101|group=2001",
          "grouping": "group",
          "grouping_label": "Группа объявлений",
          "value": "2001",
          "label": "Группа — брендовые запросы",
          "level": 2,
          "path": ["101", "2001"],
          "values": {"impressions": 15000, "clicks": 980, "ctr": 6.53, "cpc": 25.1, "cost": 24598},
          "bases": [],
          "has_children": true,
          "children": []
        }
      ]
    }
  ],
  "pagination": {"page": 1, "page_size": 50, "total": 4, "total_pages": 1},
  "meta": {
    "account": {"id": 1, "name": "Демо-аккаунт"},
    "period": {"start": "2026-12-14", "end": "2026-12-20", "label": "Предыдущая неделя"},
    "bases": [],
    "model": "last",
    "model_label": "Последний переход",
    "groupings": [{"key": "campaign", "label": "Кампания", "description": "…", "scope": "full"}],
    "grouping_keys": ["campaign", "group", "ad"],
    "metric_scope": "direct",
    "note": "В отчёт включены группировки «Группа объявлений» и «Объявление» — они доступны только по данным Директа…",
    "metric_keys": ["impressions", "clicks", "ctr", "cpc", "cost"],
    "metrics": {},
    "sort": "cost",
    "order": "desc",
    "search": "",
    "total_nodes": 28
  }
}
```

### `GET /v1/reports/slices` — отчёт по срезам

Метрики в разрезе до 3 срезов одновременно.

Параметры: `account_id`, `period`, `date_from`, `date_to`, `base`, `base_from`, `base_to`, `model`, `slices`, `campaign_ext` (фильтр по кампании).

- `slices` — ключи групп срезов через запятую (по умолчанию `social`), не более трёх:
  - `social` — соцдем: пол и возраст (`gender`, `age`);
  - `device` — устройства: тип устройства, ОС, браузер (`device_type`, `os`, `browser`);
  - `income` — платёжеспособность: топ 1%, 2–5%, 6–10%, остальные (`income_grade`) — **только директовские метрики**;
  - `geo` — гео: страна → регион → город (`geo_country`, `geo_region`, `geo_city`).
- Неизвестный срез или более 3 срезов → `422 validation_error`.
- При `slices`, включающих `income`, `meta.metric_scope = "direct"` и доступны только директовские метрики (показы, клики, CTR, CPC, расход, конверсии по Директу и CPA по Директу); в `meta.note` возвращается пояснение. Для остальных срезов `metric_scope = "full"`.
- Если строк больше 60, в `meta.warnings` добавляется предупреждение о слишком большой детализации; если больше 400 — возвращаются первые 400 строк и `meta.truncated = true`.

```bash
curl -sS -H "Authorization: Bearer $DIRECTOR_TOKEN" \
  "https://director.example.ru/v1/reports/slices?account_id=1&period=last_week&slices=social,device&model=last"
```

Пример ответа (сокращённо):

```json
{
  "data": [
    {
      "key": "Женский · 25–34 · Смартфоны",
      "dimensions": {"gender": "Женский", "age": "25–34", "device_type": "Смартфоны"},
      "values": {"impressions": 5200, "clicks": 310, "ctr": 5.96, "cpc": 22.1, "cost": 6851, "visits": 285, "bounce_rate": 28.4, "goal_visitors": 8, "goal_visits": 9, "cr": 3.16, "cpa": 761.22},
      "bases": [{"key": "previous_equal", "label": "Предыдущий равный период", "values": {}, "deltas": {}}]
    }
  ],
  "meta": {
    "account": {"id": 1, "name": "Демо-аккаунт"},
    "period": {"start": "2026-12-14", "end": "2026-12-20", "label": "Предыдущая неделя"},
    "bases": [],
    "slices": ["social", "device"],
    "dimensions": [{"key": "gender", "label": "Пол"}, {"key": "age", "label": "Возраст"}, {"key": "device_type", "label": "Тип устройства"}],
    "model": "last",
    "model_label": "Последний переход",
    "metric_scope": "full",
    "metric_keys": [],
    "metrics": {},
    "note": null,
    "warnings": [],
    "slice_groups": [{"key": "social", "label": "Соцдем", "dimensions": ["gender", "age"], "availability": "both"}],
    "truncated": false
  }
}
```

### `GET /v1/reports/associated` — ассоциированные конверсии

Отчёт по ассоциированным конверсиям по кампаниям Директа: конверсии, в цепочке визитов которых был визит из кампании Директа, но по последнему источнику конверсия приписана другому источнику.

Параметры: `account_id`, `period`, `date_from`, `date_to`, `model`.

```bash
curl -sS -H "Authorization: Bearer $DIRECTOR_TOKEN" \
  "https://director.example.ru/v1/reports/associated?account_id=1&period=last_week&model=last"
```

Пример ответа (сокращённо):

```json
{
  "data": [
    {
      "campaign_ext": "101",
      "campaign_name": "Поиск — бренд",
      "associated_conversions": 14,
      "associated_visitors": 11,
      "direct_conversions": 41,
      "total_conversions": 55,
      "share_pct": 25.45,
      "sources": [{"source": "Поисковые системы", "conversions": 9}, {"source": "Прямые заходы", "conversions": 5}],
      "primary_source": "Поисковые системы",
      "goals": {"123456": 14}
    }
  ],
  "totals": {"associated_conversions": 14, "associated_visitors": 11, "direct_conversions": 41, "share_pct": 25.45},
  "meta": {
    "account": {"id": 1, "name": "Демо-аккаунт"},
    "period": {"start": "2026-12-14", "end": "2026-12-20", "label": "Предыдущая неделя"},
    "model": "last",
    "model_label": "Последний переход",
    "methodology": "Учитываются конверсии, в цепочке визитов которых был визит из кампании Директа, но по последнему источнику конверсия приписана другому источнику. Кампании Директа отнесён последний директовский визит перед конверсией."
  }
}
```

Пояснения:

- `associated_conversions` — ассоциированные достижения целей; `associated_visitors` — уникальные посетители с ассоциированными конверсиями;
- `direct_conversions` — конверсии, приписанные кампании Директа по выбранной модели атрибуции (`model`);
- `total_conversions = associated_conversions + direct_conversions`; `share_pct = associated_conversions / total_conversions × 100`;
- `sources` — источники, получившие прямую конверсию, по убыванию количества; `primary_source` — основной из них; `goals` — разбивка по целям.

### `GET /v1/insights` — выводы-инсайты

Актуальные инсайты с фильтрами.

Параметры: `account_id`, `severity` (`critical`, `warning`, `positive` — можно несколько через запятую), `entity_type` (`account` | `campaign`), `campaign_ext`, `date_from`, `date_to` (пересечение с периодом инсайта), `sort` (`severity` по умолчанию или `fresh`).

```bash
curl -sS -H "Authorization: Bearer $DIRECTOR_TOKEN" \
  "https://director.example.ru/v1/insights?account_id=1&severity=critical,warning&sort=severity"
```

Ответ: `data` — список инсайтов, `meta` — аккаунт, счётчики по важности `counts` (`critical`, `warning`, `positive`, `total`) и `sort`. Поля инсайта: `id`, `account_id`, `rule_code`, `severity`, `entity_type`, `entity_name`, `entity_ref`, `period_start`, `period_end`, `base_key`, `base_start`, `base_end`, `title`, `explanation`, `metrics` (цифры-подтверждения), `recommendation`, `times_seen`, `first_detected_at`, `last_detected_at`, `is_active`.

### `GET /v1/weekly-summary` — «Динамика за неделю»

Недельный текстовый вывод + структурированные отклонения. Всегда использует дефолтные базы (предыдущая неделя + среднее за предыдущий месяц).

Параметры: `account_id`, `model` (по умолчанию `last`).

```bash
curl -sS -H "Authorization: Bearer $DIRECTOR_TOKEN" \
  "https://director.example.ru/v1/weekly-summary?account_id=1&model=last"
```

Структура `data`:

- `id`, `account_id`, `model`;
- `period` — `start`, `end`, `label`, `days`, `is_last_completed_week`;
- `bases` — две базы сравнения (предыдущая неделя, сопоставимые дни; среднее за предыдущий месяц);
- `attention` — элементы блока «Требует внимания»;
- `paragraphs` — абзацы текста;
- `campaigns` — кампании со значимыми отклонениями;
- `deviations` — структурированный список отклонений (метрика, было/стало, изменение, важность, сущность, база);
- `text` — связный текст комментария;
- `generated_at`.
- `meta` — аккаунт, модель, `model_label`.

### `GET /v1/meta/metrics` — справочник метрик

```bash
curl -sS -H "Authorization: Bearer $DIRECTOR_TOKEN" \
  "https://director.example.ru/v1/meta/metrics"
```

Возвращает `data` — список метрик (`key`, `label`, `unit`, `kind`, `precision`, `higher_is_better`, `description`) и `meta` с наборами `dashboard_kpis`, `report_metrics`, `chart_metrics`.

### `GET /v1/meta/attribution-models` — модели атрибуции

`data`: список `{key, label, default}` для 4 моделей (`last` — по умолчанию).

### `GET /v1/meta/slices` — справочник срезов

`data`: список групп срезов `{key, label, description, dimensions, availability}` (`social`, `device`, `income`, `geo`; `availability`: `both` или `direct`).

## 7. Примеры использования (curl)

```bash
export DIRECTOR_URL="https://director.example.ru"
export DIRECTOR_TOKEN="drc_xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx"

# 1. Аккаунты
curl -sS -H "Authorization: Bearer $DIRECTOR_TOKEN" "$DIRECTOR_URL/v1/accounts"

# 2. Отчёт по кампаниям: последняя завершённая неделя к предыдущей, модель кросс-девайс
curl -sS -H "Authorization: Bearer $DIRECTOR_TOKEN" \
  "$DIRECTOR_URL/v1/reports/campaigns?account_id=1&period=last_week&base=previous_week&model=cross_device_last_significant&page=1&page_size=50&sort=cost&order=desc"

# 3. Произвольный период с произвольной базой
curl -sS -H "Authorization: Bearer $DIRECTOR_TOKEN" \
  "$DIRECTOR_URL/v1/reports/campaigns?account_id=1&period=custom&date_from=2026-12-01&date_to=2026-12-15&base=custom&base_from=2026-11-15&base_to=2026-11-29"

# 4. Детализация кампании до групп и объявлений
curl -sS -H "Authorization: Bearer $DIRECTOR_TOKEN" \
  "$DIRECTOR_URL/v1/reports/campaigns/101/items?account_id=1&period=last_week"

# 5. Срезы: соцдем и устройства
curl -sS -H "Authorization: Bearer $DIRECTOR_TOKEN" \
  "$DIRECTOR_URL/v1/reports/slices?account_id=1&period=last_week&slices=social,device"

# 6. Срез по платёжеспособности (только метрики Директа)
curl -sS -H "Authorization: Bearer $DIRECTOR_TOKEN" \
  "$DIRECTOR_URL/v1/reports/slices?account_id=1&period=last_week&slices=income"

# 7. Ассоциированные конверсии
curl -sS -H "Authorization: Bearer $DIRECTOR_TOKEN" \
  "$DIRECTOR_URL/v1/reports/associated?account_id=1&period=last_week&model=last"

# 8. Инсайты и недельная сводка
curl -sS -H "Authorization: Bearer $DIRECTOR_TOKEN" \
  "$DIRECTOR_URL/v1/insights?account_id=1&severity=critical,warning&sort=severity"
curl -sS -H "Authorization: Bearer $DIRECTOR_TOKEN" \
  "$DIRECTOR_URL/v1/weekly-summary?account_id=1"

# 9. Справочники
curl -sS -H "Authorization: Bearer $DIRECTOR_TOKEN" "$DIRECTOR_URL/v1/meta/metrics"
curl -sS -H "Authorization: Bearer $DIRECTOR_TOKEN" "$DIRECTOR_URL/v1/meta/attribution-models"
curl -sS -H "Authorization: Bearer $DIRECTOR_TOKEN" "$DIRECTOR_URL/v1/meta/slices"
```

## 8. Обработка ошибок на клиенте

- `401 unauthorized` / `token_revoked` — проверьте заголовок `Authorization` и статус токена у администратора; не повторяйте запрос с тем же токеном.
- `422 validation_error` / `404 account_not_found` — исправьте параметры по `error.message` и `error.details`.
- `429 rate_limited` — уменьшите частоту запросов, используйте экспоненциальную задержку и заголовок `Retry-After`; лимит 120 запросов/мин на токен.
- `500 internal_error` — временная ошибка сервиса: повторите с задержкой; если повторяется — проверьте `/health` и логи сервера (администратор).

## 9. Связанные документы

- OpenAPI: `/docs`, `/openapi.json` на запущенном backend; статическая выгрузка — [`docs/openapi.json`](openapi.json) (`python -m app.cli export-openapi ../docs/openapi.json` из каталога `backend`).
- Метрики и формулы: [docs/metrics.md](metrics.md).
- Модель данных: [docs/ER.md](ER.md).
- Руководство администратора (токены, лимиты, аудит): [docs/admin-guide.md](admin-guide.md).
- ADR по цепочкам визитов и ассоциированным конверсиям: [docs/adr/0001-visit-chains.md](adr/0001-visit-chains.md).
