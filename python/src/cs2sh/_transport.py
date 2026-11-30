"""HTTP transport: headers, parsing, retries, timeouts, and pacing.

``execute_sync`` and ``execute_async`` run the same attempt loop. Every
decision in it is a plain function here, so the two loops differ only by
``await``:

* :func:`send_error` turns an httpx exception into a :class:`TransportError`;
* :func:`handle_response` turns a status, headers and body into a
  :class:`RawResponse` or an :class:`ApiError`;
* :func:`retry_delay_for` says how long to wait before the next attempt, or
  ``None`` to raise the error now.

The response is streamed so its status is known before the body is read: a 2xx
body that fails to decompress or is not JSON is a :class:`TransportError` and is
not retried, while a network failure while reading the body is retried.

Every wait (retry delays and ``requests_per_second`` pacing) goes through the
client's ``sleep`` callable, and ``Retry-After`` HTTP-dates count from the
client's ``clock``, so a caller can record or fake both.
"""

from __future__ import annotations

import asyncio
import json
import math
import random
import re
import threading
import time
from collections.abc import Awaitable, Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Optional, cast

import httpx

from . import _spec
from ._base import ResponseMeta
from .config import (
    BACKOFF_BASE,
    BACKOFF_MAX,
    RETRYABLE_STATUS,
    USER_AGENT,
    ClientConfig,
    require_api_key,
)
from .errors import (
    ApiError,
    AuthenticationError,
    NotFoundError,
    PermissionDeniedError,
    RateLimitError,
    ServerError,
    TransportError,
    ValidationError,
)

_ERROR_CLASSES: dict[str, type[ApiError]] = {
    "validation": ValidationError,
    "auth": AuthenticationError,
    "forbidden": PermissionDeniedError,
    "not_found": NotFoundError,
    "rate_limited": RateLimitError,
    "server": ServerError,
}

_STATUS_ERRORS: dict[int, type[ApiError]] = {
    status: _ERROR_CLASSES[kind] for status, kind in _spec.ERROR_CLASSES.items()
}

_DELTA_SECONDS = re.compile(r"[0-9]+")
_HEADER_INT = re.compile(r"[0-9]+")
_HEADER_NUMBER = re.compile(r"[0-9]+(?:\.[0-9]+)?")
# The three HTTP-date forms of RFC 9110 section 5.6.7, read without the locale.
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_MONTH = "(" + "|".join(_MONTHS) + ")"
_TIME = r"([0-9]{2}):([0-9]{2}):([0-9]{2})"
_DAY = "(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun)"
_LONG_DAY = "(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday)"
_IMF_FIXDATE = re.compile(_DAY + r", ([0-9]{2}) " + _MONTH + r" ([0-9]{4}) " + _TIME + " GMT")
_RFC_850 = re.compile(_LONG_DAY + r", ([0-9]{2})-" + _MONTH + r"-([0-9]{2}) " + _TIME + " GMT")
_ASCTIME = re.compile(_DAY + " " + _MONTH + r" ( [0-9]|[0-9]{2}) " + _TIME + r" ([0-9]{4})")


def _http_date(text: str, now: float) -> Optional[float]:
    """Epoch seconds of an RFC 9110 HTTP-date, or ``None`` for anything else."""
    if match := _IMF_FIXDATE.fullmatch(text):
        day, month, year, hh, mm, ss = match.groups()
    elif match := _RFC_850.fullmatch(text):
        day, month, short, hh, mm, ss = match.groups()
        # A two-digit year more than 50 years ahead is read as the past century.
        full = 2000 + int(short)
        if full > time.gmtime(now).tm_year + 50:
            full -= 100
        year = str(full)
    elif match := _ASCTIME.fullmatch(text):
        month, day, hh, mm, ss, year = match.groups()
    else:
        return None
    try:
        when = datetime(
            int(year),
            _MONTHS.index(month) + 1,
            int(day),
            int(hh),
            int(mm),
            int(ss),
            tzinfo=timezone.utc,
        )
    except ValueError:
        return None
    return when.timestamp()


@dataclass(frozen=True)
class RawResponse:
    """A parsed 2xx body and the meta of the response that carried it."""

    body: dict[str, Any]
    meta: ResponseMeta


def build_url(base_url: str, path: str) -> str:
    return base_url.rstrip("/") + path


def build_headers(config: ClientConfig, *, auth: bool, json_body: bool) -> dict[str, str]:
    """Request headers. A call that needs a key and has none raises ``UsageError``."""
    headers: dict[str, str] = {
        "Accept-Encoding": _spec.ACCEPT_ENCODING,
        "Accept": "application/json",
        "User-Agent": USER_AGENT,
    }
    if auth:
        headers[_spec.AUTH_HEADER] = f"{_spec.AUTH_SCHEME} {require_api_key(config.api_key)}"
    if json_body:
        headers["Content-Type"] = "application/json"
    return headers


def encode_body(json_body: Optional[dict[str, Any]]) -> Optional[bytes]:
    """The JSON body exactly as the engine built it (unset keys are already gone)."""
    if json_body is None:
        return None
    return json.dumps(json_body, separators=(",", ":")).encode("utf-8")


def backoff_delay(attempt: int) -> float:
    """Full-jitter exponential backoff: uniform in ``[0, min(8, 0.5 * 2**attempt))``."""
    ceiling: float = min(BACKOFF_BASE * (2**attempt), BACKOFF_MAX)
    return ceiling * random.random()


def parse_retry_after(value: Optional[str], *, now: float) -> Optional[int]:
    """Whole seconds to wait from a ``Retry-After`` header value.

    Delta-seconds must be a non-negative integer. An HTTP-date counts from
    ``now`` (epoch seconds) and is rounded up; a date in the past is ``0``.
    Anything else, a decimal included, is ``None``.
    """
    if value is None:
        return None
    text = value.strip()
    if not text:
        return None
    if _DELTA_SECONDS.fullmatch(text):
        return int(text)
    when = _http_date(text, now)
    if when is None:
        return None
    return max(0, math.ceil(when - now))


def _header_int(headers: Mapping[str, str], name: str) -> Optional[int]:
    raw = headers.get(name)
    if raw is None:
        return None
    text = raw.strip()
    return int(text) if _HEADER_INT.fullmatch(text) else None


def _header_float(headers: Mapping[str, str], name: str) -> Optional[float]:
    raw = headers.get(name)
    if raw is None:
        return None
    text = raw.strip()
    return float(text) if _HEADER_NUMBER.fullmatch(text) else None


def meta_from_headers(status: int, headers: Mapping[str, str]) -> ResponseMeta:
    """Response meta from a status and case-insensitive headers.

    ``X-RateLimit-Limit`` is requests per minute and may be fractional; the
    other headers are integers. A missing or malformed header is ``None``.
    """
    names = _spec.META_HEADERS
    request_id = (headers.get(names["request_id"]) or "").strip()
    return ResponseMeta(
        status=status,
        request_id=request_id or None,
        rate_limit_limit=_header_float(headers, names["rate_limit_limit"]),
        rate_limit_remaining=_header_int(headers, names["rate_limit_remaining"]),
        rate_limit_reset=_header_int(headers, names["rate_limit_reset"]),
        live_demo_limit=_header_int(headers, names["live_demo_limit"]),
        live_demo_remaining=_header_int(headers, names["live_demo_remaining"]),
    )


def map_error(status: int, body: Any, headers: Mapping[str, str], *, now: float) -> ApiError:
    """Build the typed error for an HTTP status >= 400.

    ``code`` is the body's ``error`` or ``None``; ``retry_after`` comes from the
    ``Retry-After`` header only.
    """
    code: Optional[str] = None
    message = f"HTTP {status}"
    request_id: Optional[str] = None
    details: Any = None

    if isinstance(body, dict):
        raw_code = body.get("error")
        if isinstance(raw_code, str) and raw_code:
            code = raw_code
        raw_message = body.get("message")
        if isinstance(raw_message, str) and raw_message:
            message = raw_message
        raw_request_id = body.get("request_id")
        if isinstance(raw_request_id, str) and raw_request_id:
            request_id = raw_request_id
        details = body.get("details")
    if request_id is None:
        request_id = (headers.get(_spec.META_HEADERS["request_id"]) or "").strip() or None

    error_class = _STATUS_ERRORS.get(status)
    if error_class is None:
        error_class = ServerError if 500 <= status <= 599 else ApiError
    return error_class(
        status,
        code,
        message,
        request_id=request_id,
        details=details,
        retry_after=parse_retry_after(headers.get("Retry-After"), now=now),
    )


def parse_success(raw: bytes) -> dict[str, Any]:
    """Parse a 2xx body, which must be a JSON object.

    An empty or non-object body raises :class:`TransportError` rather than
    validating into an empty response.
    """
    try:
        data = json.loads(raw)
    except ValueError as exc:  # JSONDecodeError and UnicodeDecodeError
        raise TransportError(f"{type(exc).__name__}: {exc}") from exc
    if not isinstance(data, dict):
        raise TransportError(f"expected a JSON object, got {type(data).__name__}")
    return cast("dict[str, Any]", data)


def handle_response(
    status: int, headers: Mapping[str, str], content: Optional[bytes], *, now: float
) -> RawResponse:
    """Return the parsed 2xx body with its meta, or raise the mapped error.

    ``content`` is ``None`` when the body failed to decompress: a 2xx then
    raises :class:`TransportError` (not retried), any other status maps by
    status as if the body were not JSON.
    """
    if status >= 400:
        body: Any = None
        if content:
            try:
                body = json.loads(content)
            except ValueError:
                body = None
        raise map_error(status, body, headers, now=now)
    if content is None:
        raise TransportError(f"HTTP {status} body failed to decompress")
    return RawResponse(body=parse_success(content), meta=meta_from_headers(status, headers))


def send_error(exc: httpx.RequestError) -> TransportError:
    return TransportError(f"{type(exc).__name__}: {exc}")


def retry_delay_for(err: ApiError, attempt: int, config: ClientConfig) -> Optional[float]:
    """Seconds to wait before retrying after ``err``, or ``None`` to raise it.

    ``attempt`` counts retries already made. Network errors and the statuses in
    ``RETRYABLE_STATUS`` retry until ``config.max_retries`` is spent. The wait
    is the error's ``retry_after`` when the server sent one, else full-jitter
    backoff. A ``retry_after`` above ``config.max_retry_after`` is not waited
    out: the error is raised at once, still carrying ``retry_after``.
    """
    if attempt >= config.max_retries:
        return None
    if isinstance(err, TransportError):
        return backoff_delay(attempt)
    if err.status not in RETRYABLE_STATUS:
        return None
    if err.retry_after is None:
        return backoff_delay(attempt)
    if err.retry_after > config.max_retry_after:
        return None
    return float(err.retry_after)


class SyncRateLimiter:
    """Min-interval gate for physical sends."""

    def __init__(self, requests_per_second: float) -> None:
        self._interval = 1.0 / requests_per_second
        self._lock = threading.Lock()
        self._next_allowed = 0.0

    def wait(self, sleep: Callable[[float], None]) -> None:
        with self._lock:
            now = time.monotonic()
            start = max(now, self._next_allowed)
            self._next_allowed = start + self._interval
            delay = start - now
        if delay > 0:
            sleep(delay)


class AsyncRateLimiter:
    """Async min-interval gate for physical sends."""

    def __init__(self, requests_per_second: float) -> None:
        self._interval = 1.0 / requests_per_second
        self._lock: Optional[asyncio.Lock] = None
        self._next_allowed = 0.0

    async def wait(self, sleep: Callable[[float], Awaitable[None]]) -> None:
        if self._lock is None:
            self._lock = asyncio.Lock()
        loop = asyncio.get_running_loop()
        async with self._lock:
            now = loop.time()
            start = max(now, self._next_allowed)
            self._next_allowed = start + self._interval
            delay = start - now
        if delay > 0:
            await sleep(delay)


def _request(
    http: httpx.Client | httpx.AsyncClient,
    config: ClientConfig,
    method: str,
    path: str,
    json_body: Optional[dict[str, Any]],
    params: Optional[Mapping[str, str]],
    auth: bool,
) -> httpx.Request:
    return http.build_request(
        method,
        build_url(config.base_url, path),
        headers=build_headers(config, auth=auth, json_body=json_body is not None),
        content=encode_body(json_body),
        params=dict(params) if params else None,
        timeout=config.timeout,
    )


def execute_sync(
    http: httpx.Client,
    config: ClientConfig,
    method: str,
    path: str,
    *,
    json_body: Optional[dict[str, Any]] = None,
    params: Optional[Mapping[str, str]] = None,
    auth: bool = True,
    limiter: Optional[SyncRateLimiter] = None,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.time,
) -> RawResponse:
    """Send one request, retrying per :func:`retry_delay_for`."""
    request = _request(http, config, method, path, json_body, params, auth)

    attempt = 0
    while True:
        if limiter is not None:
            limiter.wait(sleep)
        cause: Optional[BaseException] = None
        try:
            response = http.send(request, stream=True)
            try:
                try:
                    content: Optional[bytes] = response.read()
                except httpx.DecodingError:
                    content = None
            finally:
                response.close()
        except httpx.DecodingError as exc:  # decoded before the status was seen
            raise TransportError(f"body failed to decompress: {exc}") from exc
        except httpx.RequestError as exc:
            error: ApiError = send_error(exc)
            cause = exc
        else:
            try:
                return handle_response(response.status_code, response.headers, content, now=clock())
            except TransportError:  # an unusable 2xx body is not retried
                raise
            except ApiError as exc:
                error = exc
        delay = retry_delay_for(error, attempt, config)
        if delay is None:
            raise error from cause
        sleep(delay)
        attempt += 1


async def execute_async(
    http: httpx.AsyncClient,
    config: ClientConfig,
    method: str,
    path: str,
    *,
    json_body: Optional[dict[str, Any]] = None,
    params: Optional[Mapping[str, str]] = None,
    auth: bool = True,
    limiter: Optional[AsyncRateLimiter] = None,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    clock: Callable[[], float] = time.time,
) -> RawResponse:
    """Async :func:`execute_sync`: the same attempt loop, awaited."""
    request = _request(http, config, method, path, json_body, params, auth)

    attempt = 0
    while True:
        if limiter is not None:
            await limiter.wait(sleep)
        cause: Optional[BaseException] = None
        try:
            response = await http.send(request, stream=True)
            try:
                try:
                    content: Optional[bytes] = await response.aread()
                except httpx.DecodingError:
                    content = None
            finally:
                await response.aclose()
        except httpx.DecodingError as exc:  # decoded before the status was seen
            raise TransportError(f"body failed to decompress: {exc}") from exc
        except httpx.RequestError as exc:
            error: ApiError = send_error(exc)
            cause = exc
        else:
            try:
                return handle_response(response.status_code, response.headers, content, now=clock())
            except TransportError:  # an unusable 2xx body is not retried
                raise
            except ApiError as exc:
                error = exc
        delay = retry_delay_for(error, attempt, config)
        if delay is None:
            raise error from cause
        await sleep(delay)
        attempt += 1
