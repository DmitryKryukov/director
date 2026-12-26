"""HTTP-клиент API Яндекс Метрики (Management + Stat v1 + скачивание логов).

Возможности:
- справочники: счётчики, цели (``/management/v1/...``);
- статистика ``/stat/v1/data`` с произвольными метриками, измерениями,
  фильтрами, моделью атрибуции и пагинацией по ``total_rows``;
- ретраи с экспоненциальным backoff на сетевые ошибки, HTTP 429/420/5xx;
- разбор ответа статистики в строки (``parse_stat_response``).

Авторизация — заголовок ``Authorization: OAuth <token>``. Для тестов можно
передать ``httpx.MockTransport`` (``transport=``) или готовый ``client=``.
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

import httpx

from ..config import Settings, get_settings

logger = logging.getLogger(__name__)

# HTTP-статусы, при которых запрос имеет смысл повторить.
RETRYABLE_HTTP_STATUSES: frozenset[int] = frozenset({420, 429, 500, 502, 503, 504})


class MetricaApiError(Exception):
    """Ошибка обращения к API Метрики с понятным пользователю сообщением."""

    def __init__(
        self,
        message: str,
        *,
        code: int | str | None = None,
        status_code: int | None = None,
        retryable: bool = False,
        details: str = "",
    ) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.status_code = status_code
        self.retryable = retryable
        self.details = details

    def __str__(self) -> str:  # pragma: no cover - тривиально
        return self.message


def _short_name(name: str) -> str:
    """``ym:s:goal123reaches`` → ``goal123reaches``; ``ym:s:visitID`` → ``visitID``."""
    text = str(name)
    if ":" in text:
        return text.rsplit(":", 1)[1]
    return text


def _parse_metric_value(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, (int, float)):
        if isinstance(value, float) and value != value:  # NaN
            return None
        return value
    if isinstance(value, str):
        text = value.strip()
        if text.lower() in {"", "nan", "none", "null", "--", "n/a"}:
            return None
        cleaned = text.replace("\xa0", "").replace(" ", "").replace(",", ".")
        try:
            number = float(cleaned)
        except ValueError:
            return value
        if number.is_integer() and "." not in cleaned and "e" not in cleaned.lower():
            return int(number)
        return number
    return value


def _parse_dimension_value(value: Any) -> Any:
    if value is None:
        return ""
    if isinstance(value, (str, int, float, bool)):
        if isinstance(value, float) and value.is_integer():
            return int(value)
        return value
    return value


@dataclass
class StatDataResult:
    """Результат запроса статистики Метрики (одна страница или все страницы)."""

    rows: list[dict[str, Any]] = field(default_factory=list)
    total_rows: int = 0
    sampled: bool = False
    sample_share: float = 1.0
    raw: dict[str, Any] = field(default_factory=dict)


def parse_stat_response(payload: Mapping[str, Any]) -> StatDataResult:
    """Разбирает ответ ``/stat/v1/data`` в список словарей.

    Ключи строк — короткие имена измерений и метрик без префикса ``ym:s:``
    (например, ``date``, ``gender``, ``visits``, ``goal123reaches``).
    Значения измерений подставляются первыми, затем значения метрик.
    """
    data = payload.get("data")
    if not isinstance(data, Mapping):
        return StatDataResult(rows=[], total_rows=0, raw=dict(payload))

    dim_meta = data.get("dimensions") or []
    dim_names: list[str] = []
    for item in dim_meta:
        if isinstance(item, Mapping):
            dim_names.append(_short_name(str(item.get("name") or "")))
        else:
            dim_names.append(_short_name(str(item)))

    query = payload.get("query")
    metric_names_raw: list[Any] = []
    if isinstance(query, Mapping) and query.get("metrics"):
        metric_names_raw = list(query["metrics"])
    else:
        for key in ("metric_names", "metrics_names"):
            if isinstance(data.get(key), Sequence) and not isinstance(data.get(key), (str, bytes)):
                metric_names_raw = list(data[key])
                break
    metric_names = [_short_name(str(name)) for name in metric_names_raw]

    matrix = data.get("metrics") or []
    rows: list[dict[str, Any]] = []
    for raw_row in matrix:
        if not isinstance(raw_row, Sequence) or isinstance(raw_row, (str, bytes)):
            continue
        values = list(raw_row)
        row: dict[str, Any] = {}
        for idx, name in enumerate(dim_names):
            if idx < len(values):
                row[name] = _parse_dimension_value(values[idx])
            else:
                row[name] = ""
        metric_offset = len(dim_names)
        for idx, name in enumerate(metric_names):
            value_idx = metric_offset + idx
            if value_idx < len(values):
                row[name or f"metric{idx}"] = _parse_metric_value(values[value_idx])
            else:
                row[name or f"metric{idx}"] = None
        # Если имена метрик не пришли в ответе, но значения есть — кладём по индексам.
        if not metric_names and len(values) > metric_offset:
            for idx in range(metric_offset, len(values)):
                row[f"metric{idx - metric_offset}"] = _parse_metric_value(values[idx])
        rows.append(row)

    total_rows = data.get("total_rows")
    try:
        total = int(total_rows) if total_rows is not None else len(rows)
    except (TypeError, ValueError):
        total = len(rows)
    sampled = bool(data.get("sampled", False))
    try:
        sample_share = float(data.get("sample_share", 1.0) or 1.0)
    except (TypeError, ValueError):
        sample_share = 1.0
    return StatDataResult(
        rows=rows,
        total_rows=total,
        sampled=sampled,
        sample_share=sample_share,
        raw=dict(payload),
    )


class MetricaApiClient:
    """Клиент API Яндекс Метрики."""

    def __init__(
        self,
        access_token: str,
        *,
        base_url: str | None = None,
        transport: httpx.BaseTransport | None = None,
        client: httpx.Client | None = None,
        settings: Settings | None = None,
        sleep: Callable[[float], None] = time.sleep,
        backoff_seconds: float | None = None,
        max_retries: int | None = None,
        timeout: float | None = None,
        max_backoff_seconds: float = 60.0,
    ) -> None:
        self._settings = settings or get_settings()
        self.access_token = access_token
        base = base_url or self._settings.metrica_api_url
        self.base_url = base.rstrip("/")
        self.backoff_seconds = (
            float(backoff_seconds) if backoff_seconds is not None else float(self._settings.yandex_api_backoff_seconds)
        )
        self.max_retries = int(max_retries) if max_retries is not None else int(self._settings.yandex_api_max_retries)
        self.timeout = float(timeout) if timeout is not None else float(self._settings.yandex_api_timeout_seconds)
        self.max_backoff_seconds = float(max_backoff_seconds)
        self._sleep = sleep
        self._owns_client = client is None
        if client is not None:
            self._client = client
        else:
            self._client = httpx.Client(timeout=self.timeout, transport=transport)

    # ------------------------------------------------------------------ infra

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def __enter__(self) -> MetricaApiClient:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def _headers(self, extra: Mapping[str, str] | None = None) -> dict[str, str]:
        headers = {
            "Authorization": f"OAuth {self.access_token}",
            "Accept": "application/json",
        }
        if extra:
            headers.update(extra)
        return headers

    def _backoff_delay(self, attempt: int, response: httpx.Response | None = None) -> float:
        delay = min(self.backoff_seconds * (2 ** attempt), self.max_backoff_seconds)
        if response is not None:
            retry_after = response.headers.get("Retry-After")
            if retry_after:
                try:
                    delay = max(float(retry_after), 0.0)
                except ValueError:
                    pass
        return delay

    def _sleep_before_retry(self, attempt: int, response: httpx.Response | None = None) -> None:
        delay = self._backoff_delay(attempt, response)
        if delay > 0:
            self._sleep(delay)

    def _error_from_response(self, response: httpx.Response) -> MetricaApiError:
        status = response.status_code
        payload: Mapping[str, Any] = {}
        try:
            data = response.json()
            if isinstance(data, dict):
                payload = data
        except (ValueError, json.JSONDecodeError):
            payload = {}
        details = ""
        message_field = payload.get("message") or payload.get("error") or ""
        if isinstance(message_field, dict):
            message_field = message_field.get("message", "")
        details = str(message_field or payload.get("details") or "").strip()
        code: int | str | None = payload.get("code")
        errors = payload.get("errors")
        if errors and not details:
            details = str(errors)

        if status == 401:
            return MetricaApiError(
                "Токен доступа Яндекса недействителен или истёк. Переподключите аккаунт.",
                code=401,
                status_code=status,
            )
        if status == 403:
            message = "Недостаточно прав доступа к Яндекс Метрике. Проверьте права приложения и доступ к счётчику."
            if details:
                message += f" ({details})"
            return MetricaApiError(message, code=code or 403, status_code=status, details=details)
        if status == 404:
            message = "Ресурс Яндекс Метрики не найден. Проверьте номер счётчика и доступ к нему."
            if details:
                message += f" ({details})"
            return MetricaApiError(message, code=code or 404, status_code=status, details=details)
        if status in RETRYABLE_HTTP_STATUSES:
            if status in (420, 429):
                message = "Превышен лимит запросов к API Яндекс Метрики. Повторите попытку позже."
            else:
                message = "Сервис Яндекс Метрики временно недоступен. Повторите попытку позже."
            if details:
                message += f" ({details})"
            return MetricaApiError(
                message, code=code or status, status_code=status, retryable=True, details=details
            )
        message = f"Ошибка API Яндекс Метрики ({status})"
        if details:
            message += f": {details}"
        return MetricaApiError(message, code=code or status, status_code=status, details=details)

    def _resolve_url(self, path_or_url: str) -> str:
        if path_or_url.startswith("http://") or path_or_url.startswith("https://"):
            return path_or_url
        if not path_or_url.startswith("/"):
            path_or_url = "/" + path_or_url
        return self.base_url + path_or_url

    def request(
        self,
        method: str,
        path_or_url: str,
        *,
        params: Mapping[str, Any] | None = None,
        json_body: Mapping[str, Any] | None = None,
        headers: Mapping[str, str] | None = None,
        retry: bool = True,
    ) -> httpx.Response:
        """Выполняет HTTP-запрос с ретраями и возвращает ``httpx.Response``."""
        url = self._resolve_url(path_or_url)
        merged_headers = self._headers(headers)
        attempts = (max(0, self.max_retries) + 1) if retry else 1
        last_error: MetricaApiError | None = None

        for attempt in range(attempts):
            try:
                response = self._client.request(
                    method, url, params=params, json=json_body, headers=merged_headers
                )
            except httpx.HTTPError as exc:
                last_error = MetricaApiError(
                    f"Не удалось соединиться с API Яндекс Метрики: {exc}. Проверьте подключение к интернету.",
                    retryable=True,
                )
                if attempt + 1 < attempts:
                    self._sleep_before_retry(attempt)
                    continue
                raise last_error from exc

            status = response.status_code
            if status in RETRYABLE_HTTP_STATUSES:
                last_error = self._error_from_response(response)
                if attempt + 1 < attempts:
                    self._sleep_before_retry(attempt, response)
                    continue
                raise last_error
            if status >= 400:
                raise self._error_from_response(response)
            return response

        assert last_error is not None  # pragma: no cover
        raise last_error

    def get_json(self, path: str, params: Mapping[str, Any] | None = None) -> Any:
        response = self.request("GET", path, params=params)
        if not response.text.strip():
            return {}
        try:
            return response.json()
        except (ValueError, json.JSONDecodeError) as exc:
            raise MetricaApiError("Некорректный ответ API Яндекс Метрики: ожидался JSON.") from exc

    def post_json(self, path: str, payload: Mapping[str, Any] | None = None,
                  params: Mapping[str, Any] | None = None) -> Any:
        response = self.request("POST", path, params=params, json_body=payload)
        if not response.text.strip():
            return {}
        try:
            return response.json()
        except (ValueError, json.JSONDecodeError) as exc:
            raise MetricaApiError("Некорректный ответ API Яндекс Метрики: ожидался JSON.") from exc

    def get_text(self, path_or_url: str, params: Mapping[str, Any] | None = None) -> str:
        response = self.request("GET", path_or_url, params=params)
        return response.text

    # ------------------------------------------------------------ management

    def get_counters(self, *, per_page: int = 1000, max_pages: int = 100) -> list[dict[str, Any]]:
        """Список счётчиков, доступных токену."""
        counters: list[dict[str, Any]] = []
        page = 1
        for _ in range(max_pages):
            payload = self.get_json(
                "/management/v1/counters", params={"per_page": per_page, "page": page}
            )
            batch = payload.get("counters") or []
            counters.extend(dict(item) for item in batch)
            rows = payload.get("rows")
            if not batch or len(batch) < per_page:
                break
            if rows is not None:
                try:
                    if len(counters) >= int(rows):
                        break
                except (TypeError, ValueError):
                    pass
            page += 1
        return counters

    def get_counter(self, counter_id: int | str) -> dict[str, Any]:
        payload = self.get_json(f"/management/v1/counter/{counter_id}")
        counter = payload.get("counter") if isinstance(payload, dict) else None
        return dict(counter) if isinstance(counter, Mapping) else {}

    def get_goals(self, counter_id: int | str) -> list[dict[str, Any]]:
        """Список целей счётчика (включая ретаргетинговые и ценные)."""
        payload = self.get_json(f"/management/v1/counter/{counter_id}/goals")
        goals = payload.get("goals") if isinstance(payload, dict) else None
        return [dict(goal) for goal in goals or []]

    # ------------------------------------------------------------------ stat

    def get_stat_page(
        self,
        counter_id: int | str,
        *,
        metrics: Sequence[str],
        date1: str,
        date2: str,
        dimensions: Sequence[str] | None = None,
        filters: str | Sequence[str] | None = None,
        attribution: str = "last",
        limit: int = 100000,
        offset: int = 0,
        accuracy: str = "full",
        lang: str = "ru",
        sort: Sequence[str] | str | None = None,
        extra_params: Mapping[str, Any] | None = None,
    ) -> StatDataResult:
        """Один запрос к ``/stat/v1/data`` с разбором ответа в строки."""
        params: dict[str, Any] = {
            "ids": str(counter_id),
            "metrics": ",".join(metrics),
            "date1": date1,
            "date2": date2,
            "attribution": attribution,
            "limit": limit,
            "offset": offset,
            "accuracy": accuracy,
            "lang": lang,
        }
        if dimensions:
            params["dimensions"] = ",".join(dimensions)
        if filters:
            params["filters"] = ",".join(filters) if not isinstance(filters, str) else filters
        if sort:
            params["sort"] = ",".join(sort) if not isinstance(sort, str) else sort
        if extra_params:
            for key, value in extra_params.items():
                if value is not None:
                    params[key] = value
        payload = self.get_json("/stat/v1/data", params=params)
        if not isinstance(payload, Mapping):
            raise MetricaApiError("Некорректный ответ статистики Яндекс Метрики.")
        return parse_stat_response(payload)

    def get_stat(
        self,
        counter_id: int | str,
        *,
        metrics: Sequence[str],
        date1: str,
        date2: str,
        dimensions: Sequence[str] | None = None,
        filters: str | Sequence[str] | None = None,
        attribution: str = "last",
        limit: int = 100000,
        offset: int = 0,
        accuracy: str = "full",
        lang: str = "ru",
        sort: Sequence[str] | str | None = None,
        extra_params: Mapping[str, Any] | None = None,
        max_pages: int = 1000,
    ) -> StatDataResult:
        """Статистика с пагинацией по ``total_rows`` (склеивает все страницы)."""
        all_rows: list[dict[str, Any]] = []
        total_rows = 0
        sampled = False
        sample_share = 1.0
        raw_first: dict[str, Any] = {}
        current_offset = offset
        page_size = max(1, int(limit))

        for page_index in range(max_pages):
            page = self.get_stat_page(
                counter_id,
                metrics=metrics,
                date1=date1,
                date2=date2,
                dimensions=dimensions,
                filters=filters,
                attribution=attribution,
                limit=page_size,
                offset=current_offset,
                accuracy=accuracy,
                lang=lang,
                sort=sort,
                extra_params=extra_params,
            )
            if page_index == 0:
                raw_first = dict(page.raw)
            total_rows = page.total_rows
            sampled = sampled or page.sampled
            sample_share = min(sample_share, page.sample_share) if page_index else page.sample_share
            if not page.rows:
                break
            all_rows.extend(page.rows)
            current_offset += len(page.rows)
            if len(all_rows) + offset >= total_rows:
                break
            if len(page.rows) < page_size:
                break
        return StatDataResult(
            rows=all_rows,
            total_rows=max(total_rows, len(all_rows)),
            sampled=sampled,
            sample_share=sample_share,
            raw=raw_first,
        )
