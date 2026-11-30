"""Public clients: :class:`Client` (sync) and :class:`AsyncClient`.

Each inherits its generated root namespace (``_namespaces._Root`` /
``_async_namespaces._AsyncRoot``), which binds every namespace (``prices``,
``market``, ``archive``, ``liquidity``, ``sales``, ``live``) and holds the
top-level ``schema()``, ``fx()``, ``health()`` and ``account()`` calls. The
clients own the single internal seam ``_request(...)`` that the runtime calls;
``_request`` delegates to the transport retry loop. Nothing else touches
``httpx``.
"""

from __future__ import annotations

import asyncio
import copy
import dataclasses
import time
from collections.abc import Awaitable, Mapping
from types import TracebackType
from typing import Any, Callable, Optional

import httpx

from ._async_namespaces import _AsyncRoot
from ._namespaces import _Root
from ._transport import (
    AsyncRateLimiter,
    RawResponse,
    SyncRateLimiter,
    execute_async,
    execute_sync,
)
from .config import (
    DEFAULT_BASE_URL,
    DEFAULT_MAX_RETRIES,
    DEFAULT_MAX_RETRY_AFTER,
    DEFAULT_TIMEOUT,
    ClientConfig,
    resolve_api_key,
)


def _options(
    config: ClientConfig, timeout: Optional[float], max_retries: Optional[int]
) -> ClientConfig:
    changes: dict[str, Any] = {}
    if timeout is not None:
        changes["timeout"] = timeout
    if max_retries is not None:
        changes["max_retries"] = max_retries
    return dataclasses.replace(config, **changes)


class Client(_Root):
    """Synchronous client for the cs2.sh public data API.

    Args:
        api_key: API key (``cs2_...`` paid or ``demo_...`` trial). When omitted,
            it is read from the ``CS2SH_API_KEY`` environment variable. If
            neither is set the client is keyless: only :meth:`health` is
            usable, and the first authenticated call raises
            :class:`~cs2sh.errors.UsageError` before any request is sent.
        base_url: API base URL; defaults to ``https://api.cs2.sh``. A trailing
            slash is stripped.
        timeout: seconds httpx may wait on each phase (connect, read, write,
            pool) of one attempt. Default 30.
        max_retries: retries after the first attempt, default 2. Network
            errors, timeouts, and HTTP 408, 429, 500, 502, 503, 504 are
            retried, on every endpoint. The wait is the response's
            ``Retry-After`` when sent, else full-jitter exponential backoff
            (base 0.5 s, cap 8 s).
        max_retry_after: the longest ``Retry-After`` (seconds) the client waits
            out, default 60. A longer one raises at once with the error's
            ``retry_after`` set.
        requests_per_second: opt-in min-interval pacing applied before every
            physical send, including retries. ``None`` (default) disables it.
        http_client: an optional pre-built ``httpx.Client`` (for custom pools,
            proxies, or test mounts). When supplied it is **not** closed by this
            client.
        sleep: called with the seconds to wait before each retry and each paced
            send. Defaults to :func:`time.sleep`; pass a recorder to observe or
            skip waits.
        clock: returns the current time in epoch seconds; ``Retry-After``
            HTTP-dates count from it. Defaults to :func:`time.time`.

    Usable as a context manager::

        with Client(api_key="cs2_...") as client:
            prices = client.prices.latest(["AK-47 | Redline (Field-Tested)"])
    """

    def __init__(
        self,
        api_key: Optional[str] = None,
        *,
        base_url: str = DEFAULT_BASE_URL,
        timeout: float = DEFAULT_TIMEOUT,
        max_retries: int = DEFAULT_MAX_RETRIES,
        max_retry_after: float = DEFAULT_MAX_RETRY_AFTER,
        requests_per_second: Optional[float] = None,
        http_client: Optional[httpx.Client] = None,
        sleep: Optional[Callable[[float], None]] = None,
        clock: Optional[Callable[[], float]] = None,
    ) -> None:
        self._config = ClientConfig(
            api_key=resolve_api_key(api_key),
            base_url=base_url.rstrip("/"),
            max_retries=max_retries,
            timeout=timeout,
            max_retry_after=max_retry_after,
            requests_per_second=requests_per_second,
        )
        self._limiter: Optional[SyncRateLimiter] = (
            SyncRateLimiter(requests_per_second)
            if requests_per_second is not None and requests_per_second > 0
            else None
        )
        self._sleep: Callable[[float], None] = sleep if sleep is not None else time.sleep
        self._clock: Callable[[], float] = clock if clock is not None else time.time
        self._http: httpx.Client = http_client if http_client is not None else httpx.Client()
        self._owns_http = http_client is None
        self._bind_resources()

    def _bind_resources(self) -> None:
        _Root.__init__(self, self)

    @property
    def config(self) -> ClientConfig:
        """The resolved, immutable configuration."""
        return self._config

    def with_options(
        self, *, timeout: Optional[float] = None, max_retries: Optional[int] = None
    ) -> Client:
        """A copy of this client with ``timeout`` and/or ``max_retries`` changed.

        Options left as ``None`` keep this client's value. The copy shares this
        client's connection pool, pacing, and ``sleep``; closing it is a no-op,
        and closing this client closes the pool for every copy::

            client.with_options(timeout=120).schema()
        """
        clone = copy.copy(self)
        clone._config = _options(self._config, timeout, max_retries)
        clone._owns_http = False
        clone._bind_resources()
        return clone

    def _request(
        self,
        method: str,
        path: str,
        *,
        json_body: Optional[dict[str, Any]] = None,
        params: Optional[Mapping[str, str]] = None,
        auth: bool = True,
    ) -> RawResponse:
        """Internal seam the runtime calls: the parsed body and its meta."""
        return execute_sync(
            self._http,
            self._config,
            method,
            path,
            json_body=json_body,
            params=params,
            auth=auth,
            limiter=self._limiter,
            sleep=self._sleep,
            clock=self._clock,
        )

    def close(self) -> None:
        """Close the underlying httpx client (only if this client created it)."""
        if self._owns_http:
            self._http.close()

    def __enter__(self) -> Client:
        return self

    def __exit__(
        self,
        exc_type: Optional[type[BaseException]],
        exc: Optional[BaseException],
        traceback: Optional[TracebackType],
    ) -> None:
        self.close()


class AsyncClient(_AsyncRoot):
    """Asynchronous client mirroring :class:`Client`.

    Takes the same options as :class:`Client`, except that ``http_client`` is
    an ``httpx.AsyncClient`` and ``sleep`` is a coroutine function (default
    :func:`asyncio.sleep`). Chunked calls send their chunks one after another,
    as :class:`Client` does. As with :class:`Client`, ``api_key`` may be
    omitted: a keyless client can only call :meth:`health`, and the first
    authenticated call raises :class:`~cs2sh.errors.UsageError` before any
    request is sent.

    Usable as an async context manager::

        async with AsyncClient(api_key="cs2_...") as client:
            prices = await client.prices.latest(["AK-47 | Redline (Field-Tested)"])
    """

    def __init__(
        self,
        api_key: Optional[str] = None,
        *,
        base_url: str = DEFAULT_BASE_URL,
        timeout: float = DEFAULT_TIMEOUT,
        max_retries: int = DEFAULT_MAX_RETRIES,
        max_retry_after: float = DEFAULT_MAX_RETRY_AFTER,
        requests_per_second: Optional[float] = None,
        http_client: Optional[httpx.AsyncClient] = None,
        sleep: Optional[Callable[[float], Awaitable[None]]] = None,
        clock: Optional[Callable[[], float]] = None,
    ) -> None:
        self._config = ClientConfig(
            api_key=resolve_api_key(api_key),
            base_url=base_url.rstrip("/"),
            max_retries=max_retries,
            timeout=timeout,
            max_retry_after=max_retry_after,
            requests_per_second=requests_per_second,
        )
        self._limiter: Optional[AsyncRateLimiter] = (
            AsyncRateLimiter(requests_per_second)
            if requests_per_second is not None and requests_per_second > 0
            else None
        )
        self._sleep: Callable[[float], Awaitable[None]] = (
            sleep if sleep is not None else asyncio.sleep
        )
        self._clock: Callable[[], float] = clock if clock is not None else time.time
        self._http: httpx.AsyncClient = (
            http_client if http_client is not None else httpx.AsyncClient()
        )
        self._owns_http = http_client is None
        self._bind_resources()

    def _bind_resources(self) -> None:
        _AsyncRoot.__init__(self, self)

    @property
    def config(self) -> ClientConfig:
        """The resolved, immutable configuration."""
        return self._config

    def with_options(
        self, *, timeout: Optional[float] = None, max_retries: Optional[int] = None
    ) -> AsyncClient:
        """A copy of this client with ``timeout`` and/or ``max_retries`` changed.

        Same contract as :meth:`Client.with_options`: the copy shares the
        connection pool, pacing, and ``sleep``, and closing it is a no-op.
        """
        clone = copy.copy(self)
        clone._config = _options(self._config, timeout, max_retries)
        clone._owns_http = False
        clone._bind_resources()
        return clone

    async def _request(
        self,
        method: str,
        path: str,
        *,
        json_body: Optional[dict[str, Any]] = None,
        params: Optional[Mapping[str, str]] = None,
        auth: bool = True,
    ) -> RawResponse:
        """Internal seam the async runtime calls: the parsed body and its meta."""
        return await execute_async(
            self._http,
            self._config,
            method,
            path,
            json_body=json_body,
            params=params,
            auth=auth,
            limiter=self._limiter,
            sleep=self._sleep,
            clock=self._clock,
        )

    async def aclose(self) -> None:
        """Close the underlying httpx client (only if this client created it)."""
        if self._owns_http:
            await self._http.aclose()

    async def __aenter__(self) -> AsyncClient:
        return self

    async def __aexit__(
        self,
        exc_type: Optional[type[BaseException]],
        exc: Optional[BaseException],
        traceback: Optional[TracebackType],
    ) -> None:
        await self.aclose()
