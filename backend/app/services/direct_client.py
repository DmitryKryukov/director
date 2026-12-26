"""HTTP-клиент JSON API Яндекс Директа v5.

Возможности:
- вызовы методов ``POST {base_url}/{service}`` с телом ``{"method", "params"}``;
- заголовок ``Authorization: Bearer <token>``;
- ретраи с экспоненциальным backoff на сетевые ошибки, HTTP 429/5xx и
  известные коды лимитов Директа (52, 53, 54, 55, 506 и т. п.);
- постраничное чтение кампаний, групп и объявлений (``Page``);
- асинхронные отчёты Reports: постановка запроса, поллинг до готовности
  (``retry_in`` / ``jobId`` / ``status``) и разбор табличного TSV-ответа.

Клиент не привязан к реальной сети: для тестов достаточно передать
``httpx.MockTransport`` в параметр ``transport`` (или готовый ``client``).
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

# Коды ошибок API Директа, при которых имеет смысл повторить запрос позже.
# 52 — недостаточно баллов; 53/54/55 — превышены лимиты обращений;
# 500/502/503/504/506 — временные/серверные ошибки и лимиты.
RETRYABLE_DIRECT_ERROR_CODES: frozenset[int] = frozenset({52, 53, 54, 55, 500, 502, 503, 504, 506})

DEFAULT_CAMPAIGN_FIELDS: tuple[str, ...] = (
    "Id",
    "Name",
    "Type",
    "State",
    "Status",
    "StartDate",
)
DEFAULT_AD_GROUP_FIELDS: tuple[str, ...] = (
    "Id",
    "CampaignId",
    "Name",
    "State",
    "Status",
    "Type",
)
DEFAULT_AD_FIELDS: tuple[str, ...] = (
    "Id",
    "CampaignId",
    "AdGroupId",
    "State",
    "Status",
    "Type",
    "TextAd",
)
DEFAULT_CLIENT_INFO_FIELDS: tuple[str, ...] = (
    "Login",
    "ClientId",
    "Currency",
    "AccountCountry",
    "AccountType",
)
DEFAULT_AGENCY_CLIENT_FIELDS: tuple[str, ...] = (
    "Login",
    "ClientId",
    "ClientInfo",
    "Currency",
    "Type",
    "Status",
)


class DirectApiError(Exception):
    """Ошибка обращения к API Директа с понятным пользователю сообщением."""

    def __init__(
        self,
        message: str,
        *,
        code: int | None = None,
        error_string: str = "",
        error_detail: str = "",
        request_id: str = "",
        http_status: int | None = None,
        retryable: bool = False,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.error_string = error_string
        self.error_detail = error_detail
        self.request_id = request_id
        self.http_status = http_status
        self.retryable = retryable

    def __str__(self) -> str:  # pragma: no cover - тривиально
        return self.message


@dataclass
class ReportResult:
    """Разобранный табличный отчёт Директа."""

    columns: list[str] = field(default_factory=list)
    rows: list[dict[str, str]] = field(default_factory=list)
    raw_text: str = ""

    @property
    def row_count(self) -> int:
        return len(self.rows)


_SUMMARY_PREFIXES = ("total ", "итого", "всего")


def parse_report(text: str) -> ReportResult:
    """Разбирает TSV-ответ сервиса Reports Директа в колонки и строки.

    Поддерживает ответы с заголовком колонок и без, а также с итоговыми
    строками вида ``Total rows: 10`` / ``Total cost: ...`` — они отбрасываются.
    Значения возвращаются строками (``"--"`` означает отсутствие значения).
    """
    raw = (text or "").lstrip("\ufeff")
    lines = [line.rstrip("\r") for line in raw.split("\n")]
    lines = [line for line in lines if line.strip() != "" and not line.lstrip().startswith("#")]
    if not lines:
        return ReportResult(columns=[], rows=[], raw_text=text)

    def is_summary(line: str) -> bool:
        stripped = line.strip().lower()
        if stripped.startswith(_SUMMARY_PREFIXES) and ":" in stripped:
            return True
        # Итоговые строки вида «Итого\t\t\t» / «Total\t\t» без двоеточия.
        first_cell = stripped.split("\t", 1)[0].strip().rstrip(":")
        if first_cell in {"total", "итого", "всего"}:
            return True
        return False

    content_lines = [line for line in lines if not is_summary(line)]
    if not content_lines:
        return ReportResult(columns=[], rows=[], raw_text=text)

    header_line = content_lines[0]
    columns = [col.strip() for col in header_line.split("\t")]
    if len(columns) == 1 and "," in header_line and "\t" not in content_lines[min(1, len(content_lines) - 1)]:
        # На случай CSV-подобного ответа с запятыми.
        columns = [col.strip().strip('"') for col in header_line.split(",")]
        delimiter = ","
    else:
        delimiter = "\t"

    rows: list[dict[str, str]] = []
    for line in content_lines[1:]:
        if is_summary(line):
            continue
        # Строки с префиксом "Total" без двоеточия (некоторые отчёты).
        if line.lower().startswith("total ") and delimiter not in line:
            continue
        parts = [part.strip().strip('"') if delimiter == "," else part.strip() for part in line.split(delimiter)]
        if len(parts) < len(columns):
            parts.extend([""] * (len(columns) - len(parts)))
        row = {columns[i]: parts[i] for i in range(len(columns))}
        rows.append(row)
    return ReportResult(columns=columns, rows=rows, raw_text=text)


class DirectApiClient:
    """Клиент API Яндекс Директа v5 (JSON + Reports)."""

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
        processing_mode: str = "auto",
        max_report_wait_seconds: float = 900.0,
        skip_report_header: bool = True,
        skip_report_summary: bool = True,
        skip_column_header: bool = False,
    ) -> None:
        self._settings = settings or get_settings()
        self.access_token = access_token
        if base_url:
            self.base_url = base_url.rstrip("/")
        else:
            self.base_url = (
                self._settings.direct_api_sandbox_url
                if self._settings.direct_api_sandbox
                else self._settings.direct_api_url
            ).rstrip("/")
        self.backoff_seconds = (
            float(backoff_seconds) if backoff_seconds is not None else float(self._settings.yandex_api_backoff_seconds)
        )
        self.max_retries = int(max_retries) if max_retries is not None else int(self._settings.yandex_api_max_retries)
        self.timeout = float(timeout) if timeout is not None else float(self._settings.yandex_api_timeout_seconds)
        self.max_backoff_seconds = float(max_backoff_seconds)
        self.processing_mode = processing_mode
        self.max_report_wait_seconds = float(max_report_wait_seconds)
        self.skip_report_header = skip_report_header
        self.skip_report_summary = skip_report_summary
        self.skip_column_header = skip_column_header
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

    def __enter__(self) -> DirectApiClient:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def _headers(self, extra: Mapping[str, str] | None = None) -> dict[str, str]:
        headers = {
            "Authorization": f"Bearer {self.access_token}",
            "Content-Type": "application/json; charset=utf-8",
            "Accept-Language": "ru",
        }
        if extra:
            headers.update(extra)
        return headers

    def _backoff_delay(self, attempt: int, response: httpx.Response | None = None) -> float:
        delay = min(self.backoff_seconds * (2 ** attempt), self.max_backoff_seconds)
        if response is not None:
            retry_after = response.headers.get("Retry-After") or response.headers.get("retryIn")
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

    @staticmethod
    def _coerce_code(value: Any) -> int | None:
        try:
            return int(value)
        except (TypeError, ValueError):
            return None

    def _build_api_error(self, error: Mapping[str, Any], *, http_status: int | None = None) -> DirectApiError:
        code = self._coerce_code(error.get("error_code", error.get("code")))
        error_string = str(error.get("error_string") or error.get("message") or "Неизвестная ошибка")
        error_detail = str(error.get("error_detail") or error.get("details") or "")
        request_id = str(error.get("request_id") or "")
        retryable = code in RETRYABLE_DIRECT_ERROR_CODES or (http_status is not None and (http_status == 429 or http_status >= 500))
        message = f"Ошибка API Директа {code}: {error_string}" if code is not None else f"Ошибка API Директа: {error_string}"
        if error_detail:
            message += f" ({error_detail})"
        if code in RETRYABLE_DIRECT_ERROR_CODES:
            message += ". Превышен лимит запросов или сервис временно недоступен — повторите попытку позже."
        elif http_status == 401:
            message = "Токен доступа Яндекса недействителен или истёк. Переподключите аккаунт."
        elif http_status == 403:
            message = "Недостаточно прав доступа к API Директа. Проверьте права приложения Яндекса."
        return DirectApiError(
            message,
            code=code,
            error_string=error_string,
            error_detail=error_detail,
            request_id=request_id,
            http_status=http_status,
            retryable=retryable,
        )

    def _error_from_http(self, response: httpx.Response) -> DirectApiError:
        status = response.status_code
        error_payload: Mapping[str, Any] = {}
        try:
            data = response.json()
            if isinstance(data, dict):
                if isinstance(data.get("error"), dict):
                    error_payload = data["error"]
                elif "error_code" in data or "error_string" in data:
                    error_payload = data
        except (ValueError, json.JSONDecodeError):
            error_payload = {}
        err = self._build_api_error(error_payload, http_status=status)
        if status == 401:
            err = DirectApiError(
                "Токен доступа Яндекса недействителен или истёк. Переподключите аккаунт.",
                code=401,
                http_status=401,
            )
        elif status == 403:
            err = DirectApiError(
                "Недостаточно прав доступа к API Директа. Проверьте права приложения Яндекса.",
                code=403,
                http_status=403,
            )
        elif status == 429:
            err = DirectApiError(
                "Превышен лимит запросов к API Директа. Повторите попытку позже.",
                code=err.code or 429,
                http_status=429,
                retryable=True,
            )
        elif status >= 500 and err.code is None:
            err = DirectApiError(
                "Сервис API Директа временно недоступен. Повторите попытку позже.",
                http_status=status,
                retryable=True,
            )
        return err

    # ------------------------------------------------------------- generic call

    def call(
        self,
        service: str,
        method: str,
        params: Mapping[str, Any] | None = None,
        *,
        extra_headers: Mapping[str, str] | None = None,
    ) -> Any:
        """Вызывает метод сервиса Директа и возвращает содержимое ``result``.

        Повторяет запрос при сетевых ошибках, HTTP 429/5xx и кодах лимитов
        Директа. Неустранимые ошибки поднимаются как :class:`DirectApiError`.
        """
        url = f"{self.base_url}/{service.lstrip('/')}"
        payload = {"method": method, "params": dict(params or {})}
        headers = self._headers(extra_headers)
        attempts = max(0, self.max_retries) + 1
        last_error: DirectApiError | None = None

        for attempt in range(attempts):
            try:
                response = self._client.post(url, json=payload, headers=headers)
            except httpx.HTTPError as exc:
                last_error = DirectApiError(
                    f"Не удалось соединиться с API Директа: {exc}. Проверьте подключение к интернету.",
                    retryable=True,
                )
                if attempt + 1 < attempts:
                    self._sleep_before_retry(attempt)
                    continue
                raise last_error from exc

            status = response.status_code
            if status == 429 or status >= 500:
                last_error = self._error_from_http(response)
                if attempt + 1 < attempts:
                    self._sleep_before_retry(attempt, response)
                    continue
                raise last_error

            try:
                data = response.json()
            except (ValueError, json.JSONDecodeError):
                if status >= 400:
                    raise self._error_from_http(response) from None
                last_error = DirectApiError("Некорректный ответ API Директа: ожидался JSON.")
                if attempt + 1 < attempts:
                    self._sleep_before_retry(attempt, response)
                    continue
                raise last_error from None

            if isinstance(data, dict) and isinstance(data.get("error"), dict):
                error = self._build_api_error(data["error"], http_status=status)
                if error.retryable and attempt + 1 < attempts:
                    last_error = error
                    self._sleep_before_retry(attempt, response)
                    continue
                raise error

            if status >= 400:
                raise self._error_from_http(response)

            if isinstance(data, dict) and "result" in data:
                return data["result"]
            return data

        assert last_error is not None  # pragma: no cover - цикл всегда возвращает или бросает
        raise last_error

    # ---------------------------------------------------------------- methods

    def get_client_info(self, field_names: Sequence[str] | None = None) -> dict[str, Any]:
        """Информация о клиенте, от имени которого выполняется запрос."""
        params = {
            "FieldNames": list(field_names or DEFAULT_CLIENT_INFO_FIELDS),
            "SelectionCriteria": {},
            "Page": {"Limit": 1, "Offset": 0},
        }
        try:
            result = self.call("clients", "get", params)
        except DirectApiError:
            # У агентств/некоторых типов аккаунтов метод clients.get может быть
            # недоступен — пробуем agencyclients.get.
            clients = self.get_agency_clients()
            return clients[0] if clients else {}
        clients = (result or {}).get("Clients") or []
        return dict(clients[0]) if clients else {}

    def get_agency_clients(
        self,
        selection_criteria: Mapping[str, Any] | None = None,
        field_names: Sequence[str] | None = None,
    ) -> list[dict[str, Any]]:
        """Список клиентов агентского аккаунта (``agencyclients.get``)."""
        params = {
            "SelectionCriteria": dict(selection_criteria or {}),
            "FieldNames": list(field_names or DEFAULT_AGENCY_CLIENT_FIELDS),
        }
        result = self.call("agencyclients", "get", params)
        return [dict(item) for item in (result or {}).get("Clients") or []]

    def get_campaigns(
        self,
        selection_criteria: Mapping[str, Any] | None = None,
        field_names: Sequence[str] | None = None,
        *,
        limit: int = 1000,
        max_pages: int = 200,
    ) -> list[dict[str, Any]]:
        """Все кампании аккаунта с пагинацией по ``Page``."""
        return self._paginated_get(
            "campaigns",
            "get",
            "Campaigns",
            selection_criteria,
            field_names or DEFAULT_CAMPAIGN_FIELDS,
            limit=limit,
            max_pages=max_pages,
        )

    def get_ad_groups(
        self,
        selection_criteria: Mapping[str, Any] | None = None,
        field_names: Sequence[str] | None = None,
        *,
        limit: int = 1000,
        max_pages: int = 500,
    ) -> list[dict[str, Any]]:
        """Все группы объявлений с пагинацией по ``Page``."""
        return self._paginated_get(
            "adgroups",
            "get",
            "AdGroups",
            selection_criteria,
            field_names or DEFAULT_AD_GROUP_FIELDS,
            limit=limit,
            max_pages=max_pages,
        )

    def get_ads(
        self,
        selection_criteria: Mapping[str, Any] | None = None,
        field_names: Sequence[str] | None = None,
        *,
        limit: int = 1000,
        max_pages: int = 500,
    ) -> list[dict[str, Any]]:
        """Все объявления с пагинацией по ``Page``."""
        return self._paginated_get(
            "ads",
            "get",
            "Ads",
            selection_criteria,
            field_names or DEFAULT_AD_FIELDS,
            limit=limit,
            max_pages=max_pages,
        )

    def _paginated_get(
        self,
        service: str,
        method: str,
        result_key: str,
        selection_criteria: Mapping[str, Any] | None,
        field_names: Sequence[str],
        *,
        limit: int,
        max_pages: int,
    ) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        offset = 0
        for _ in range(max_pages):
            params = {
                "SelectionCriteria": dict(selection_criteria or {}),
                "FieldNames": list(field_names),
                "Page": {"Limit": limit, "Offset": offset},
            }
            result = self.call(service, method, params)
            batch = (result or {}).get(result_key) or []
            items.extend(dict(item) for item in batch)
            if not batch:
                break
            limited_by = (result or {}).get("LimitedBy")
            if limited_by is None or len(batch) < limit:
                break
            offset += len(batch)
        return items

    # ---------------------------------------------------------------- reports

    def _report_headers(self, processing_mode: str | None = None) -> dict[str, str]:
        mode = processing_mode or self.processing_mode
        return self._headers(
            {
                "processingMode": mode,
                "skipReportHeader": "true" if self.skip_report_header else "false",
                "skipReportSummary": "true" if self.skip_report_summary else "false",
                "skipColumnHeader": "true" if self.skip_column_header else "false",
                "returnMoneyInMicros": "false",
            }
        )

    @staticmethod
    def _extract_retry_in(payload: Mapping[str, Any]) -> float | None:
        for key in ("retry_in", "retryIn", "retry_after", "retryAfter"):
            if payload.get(key) is not None:
                try:
                    return max(float(payload[key]), 0.0)
                except (TypeError, ValueError):
                    return None
        nested = payload.get("job") or payload.get("report") or payload.get("status")
        if isinstance(nested, Mapping):
            return DirectApiClient._extract_retry_in(nested)
        return None

    @staticmethod
    def _extract_job_status(payload: Mapping[str, Any]) -> str:
        for key in ("status", "state"):
            value = payload.get(key)
            if isinstance(value, str):
                return value.lower()
        for container in ("job", "report", "meta"):
            nested = payload.get(container)
            if isinstance(nested, Mapping):
                status = DirectApiClient._extract_job_status(nested)
                if status:
                    return status
        return ""

    @staticmethod
    def _extract_inline_report(payload: Mapping[str, Any]) -> str | None:
        """Возвращает готовый табличный текст, если он уже в JSON-ответе."""
        for key in ("data", "report", "rows", "text"):
            value = payload.get(key)
            if isinstance(value, str) and value.strip():
                return value
        return None

    @staticmethod
    def _parse_json_payload(text: str) -> dict[str, Any] | None:
        stripped = text.lstrip("\ufeff").strip()
        if not stripped.startswith("{"):
            return None
        try:
            data = json.loads(stripped)
        except (ValueError, json.JSONDecodeError):
            return None
        return data if isinstance(data, dict) else None

    def get_report(
        self,
        definition: Mapping[str, Any],
        *,
        processing_mode: str | None = None,
        max_wait_seconds: float | None = None,
    ) -> ReportResult:
        """Запрашивает отчёт Reports и ждёт его готовности (поллинг).

        ``definition`` — параметры отчёта (``SelectionCriteria``, ``FieldNames``,
        ``ReportName``, ``ReportType``, ``DateRangeType``, ``Format`` и т. д.).
        Если сервис отвечает ``retry_in`` (или статусом ``pending``/``processing``
        с ``jobId``), запрос повторяется после паузы до готовности либо до
        истечения ``max_wait_seconds``. Готовый TSV разбирается в :class:`ReportResult`.
        """
        params = dict(definition)
        params.setdefault("Format", "TSV")
        payload = {"params": params}
        url = f"{self.base_url}/reports"
        headers = self._report_headers(processing_mode)
        max_wait = float(max_wait_seconds) if max_wait_seconds is not None else self.max_report_wait_seconds
        started = time.monotonic()
        transient_failures = 0
        attempts = max(0, self.max_retries) + 1

        while True:
            elapsed = time.monotonic() - started
            if elapsed > max_wait:
                raise DirectApiError(
                    "Отчёт Директа не сформирован за отведённое время. Повторите запрос позже.",
                    code=506,
                    retryable=True,
                )
            try:
                response = self._client.post(url, json=payload, headers=headers)
            except httpx.HTTPError as exc:
                transient_failures += 1
                if transient_failures >= attempts:
                    raise DirectApiError(
                        f"Не удалось соединиться с API Директа: {exc}. Проверьте подключение к интернету.",
                        retryable=True,
                    ) from exc
                self._sleep_before_retry(transient_failures - 1)
                continue

            status = response.status_code
            if status == 429 or status >= 500:
                err = self._error_from_http(response)
                transient_failures += 1
                if transient_failures >= attempts or (time.monotonic() - started) > max_wait:
                    raise err
                self._sleep_before_retry(transient_failures - 1, response)
                continue

            if status == 401 or status == 403:
                raise self._error_from_http(response)

            text = response.text or ""
            json_payload = self._parse_json_payload(text)

            if json_payload is not None:
                if isinstance(json_payload.get("error"), dict):
                    err = self._build_api_error(json_payload["error"], http_status=status)
                    if err.retryable:
                        transient_failures += 1
                        if transient_failures >= attempts or (time.monotonic() - started) > max_wait:
                            raise err
                        retry_in = self._extract_retry_in(json_payload)
                        self._sleep_retry(retry_in, transient_failures - 1, response)
                        continue
                    raise err

                job_status = self._extract_job_status(json_payload)
                retry_in = self._extract_retry_in(json_payload)
                inline_report = self._extract_inline_report(json_payload)
                done_statuses = {"done", "ready", "finished", "completed", "success"}
                pending_statuses = {"pending", "queued", "processing", "in_progress", "running", "waiting", "created"}

                if job_status in done_statuses and inline_report is not None:
                    return parse_report(inline_report)
                if job_status in done_statuses and not retry_in:
                    rows = json_payload.get("rows")
                    columns = json_payload.get("columns") or json_payload.get("headers") or []
                    if isinstance(rows, list):
                        parsed_rows = [{str(k): str(v) for k, v in dict(row).items()} for row in rows]
                        return ReportResult(columns=list(columns), rows=parsed_rows)
                if inline_report is not None and not job_status and retry_in is None:
                    return parse_report(inline_report)
                if retry_in is not None or job_status in pending_statuses or "jobId" in json_payload or "job_id" in json_payload:
                    wait = retry_in if retry_in is not None else self._backoff_delay(transient_failures)
                    if time.monotonic() - started + wait > max_wait:
                        raise DirectApiError(
                            "Отчёт Директа не сформирован за отведённое время. Повторите запрос позже.",
                            code=506,
                            retryable=True,
                        )
                    if wait > 0:
                        self._sleep(wait)
                    transient_failures = 0
                    continue
                raise DirectApiError(
                    "Неожиданный ответ сервиса отчётов Директа: не удалось определить статус отчёта."
                )

            if status >= 400:
                raise self._error_from_http(response)
            if not text.strip():
                transient_failures += 1
                if transient_failures >= attempts:
                    raise DirectApiError("Сервис отчётов Директа вернул пустой ответ.")
                self._sleep_before_retry(transient_failures - 1, response)
                continue
            return parse_report(text)

    def _sleep_retry(self, retry_in: float | None, attempt: int, response: httpx.Response | None) -> None:
        delay = retry_in if retry_in is not None else self._backoff_delay(attempt, response)
        delay = min(max(delay, 0.0), self.max_backoff_seconds)
        if delay > 0:
            self._sleep(delay)

    @staticmethod
    def parse_report(text: str) -> ReportResult:
        """Удобный доступ к :func:`parse_report` через класс клиента."""
        return parse_report(text)
