"""Retry policy, on both clients.

* network errors (including timeouts) and HTTP 408, 429, 500, 502, 503, 504
  are retried; other statuses are not;
* default ``max_retries`` is 2 (3 attempts), configurable;
* the wait is ``Retry-After`` (delta-seconds or HTTP-date) when sent, else
  full-jitter exponential backoff (base 0.5 s, cap 8 s);
* a ``Retry-After`` above ``max_retry_after`` (default 60 s) is not waited out:
  the error is raised at once with ``retry_after`` set;
* every wait goes through the client's ``sleep`` hook.

Each test runs on ``Client`` and ``AsyncClient`` through the ``run`` fixture,
which records sleeps instead of sleeping.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from email.utils import formatdate
from typing import Any

import httpx
import pytest

from conftest import load, make_async_client, make_client
from cs2sh import (
    ApiError,
    NotFoundError,
    RateLimitError,
    ServerError,
    TransportError,
    ValidationError,
)

P_HEALTH = "/health"
P_PRICES_LATEST = "/v1/prices/latest"


class Runner:
    """Runs one call on a sync or async client and records its sleeps."""

    def __init__(self, kind: str) -> None:
        self.kind = kind
        self.sleeps: list[float] = []

    def call(self, fn: Callable[[Any], Any], **client_kwargs: Any) -> Any:
        if self.kind == "sync":
            with make_client(sleep=self.sleeps.append, **client_kwargs) as c:
                return fn(c)

        async def record(seconds: float) -> None:
            self.sleeps.append(seconds)

        async def go() -> Any:
            async with make_async_client(sleep=record, **client_kwargs) as c:
                return await fn(c)

        return asyncio.run(go())


@pytest.fixture(params=["sync", "async"])
def run(request: pytest.FixtureRequest) -> Runner:
    return Runner(request.param)


def _error(status: int, headers: dict[str, str] | None = None) -> httpx.Response:
    return httpx.Response(
        status, headers=headers or {}, json={"error": "x", "message": f"status {status}"}
    )


def _health_ok() -> httpx.Response:
    return httpx.Response(200, json=load("health.json"))


@pytest.mark.parametrize("status", [408, 429, 500, 502, 503, 504])
def test_retryable_status_is_retried(mock_api, run, status) -> None:
    route = mock_api.get(P_HEALTH).mock(side_effect=[_error(status), _health_ok()])
    resp = run.call(lambda c: c.health())
    assert resp.status == "up"
    assert route.call_count == 2
    assert len(run.sleeps) == 1


@pytest.mark.parametrize(
    ("status", "exc_class"),
    [(400, ValidationError), (404, NotFoundError), (401, ApiError), (403, ApiError)],
)
def test_other_status_is_not_retried(mock_api, run, status, exc_class) -> None:
    route = mock_api.get(P_HEALTH).mock(side_effect=[_error(status), _health_ok()])
    with pytest.raises(exc_class):
        run.call(lambda c: c.health())
    assert route.call_count == 1
    assert run.sleeps == []


def test_default_is_two_retries(mock_api, run) -> None:
    route = mock_api.get(P_HEALTH).mock(return_value=_error(503))
    with pytest.raises(ServerError) as ei:
        run.call(lambda c: c.health())
    assert route.call_count == 3
    assert len(run.sleeps) == 2
    assert ei.value.status == 503


@pytest.mark.parametrize("max_retries", [0, 1, 4])
def test_max_retries_is_configurable(mock_api, run, max_retries) -> None:
    route = mock_api.get(P_HEALTH).mock(return_value=_error(500))
    with pytest.raises(ServerError):
        run.call(lambda c: c.health(), max_retries=max_retries)
    assert route.call_count == max_retries + 1
    assert len(run.sleeps) == max_retries


def test_backoff_without_retry_after(mock_api, run, monkeypatch) -> None:
    monkeypatch.setattr("cs2sh._transport.random.random", lambda: 0.5)
    mock_api.get(P_HEALTH).mock(return_value=_error(502))
    with pytest.raises(ServerError):
        run.call(lambda c: c.health(), max_retries=4)
    # full jitter of min(8, 0.5 * 2**attempt), with random() pinned to 0.5
    assert run.sleeps == [0.25, 0.5, 1.0, 2.0]


def test_backoff_is_full_jitter_below_cap(mock_api, run) -> None:
    mock_api.get(P_HEALTH).mock(return_value=_error(500))
    with pytest.raises(ServerError):
        run.call(lambda c: c.health(), max_retries=6)
    ceilings = [0.5, 1.0, 2.0, 4.0, 8.0, 8.0]
    assert len(run.sleeps) == len(ceilings)
    assert all(0 <= s <= cap for s, cap in zip(run.sleeps, ceilings))


def test_retry_after_seconds_is_the_wait(mock_api, run) -> None:
    route = mock_api.get(P_HEALTH).mock(
        side_effect=[_error(429, {"Retry-After": "7"}), _health_ok()]
    )
    run.call(lambda c: c.health())
    assert route.call_count == 2
    assert run.sleeps == [7.0]


def test_retry_after_http_date_is_the_wait(mock_api, run) -> None:
    when = formatdate(timeval=time.time() + 20, usegmt=True)
    mock_api.get(P_HEALTH).mock(side_effect=[_error(503, {"Retry-After": when}), _health_ok()])
    run.call(lambda c: c.health())
    assert len(run.sleeps) == 1
    assert 18.0 <= run.sleeps[0] <= 21.0


def test_unparsable_retry_after_falls_back_to_backoff(mock_api, run, monkeypatch) -> None:
    monkeypatch.setattr("cs2sh._transport.random.random", lambda: 0.5)
    mock_api.get(P_HEALTH).mock(side_effect=[_error(503, {"Retry-After": "soon"}), _health_ok()])
    run.call(lambda c: c.health())
    assert run.sleeps == [0.25]


def test_retry_after_above_cap_raises_at_once(mock_api, run) -> None:
    route = mock_api.get(P_HEALTH).mock(
        side_effect=[_error(429, {"Retry-After": "120"}), _health_ok()]
    )
    with pytest.raises(RateLimitError) as ei:
        run.call(lambda c: c.health())
    assert route.call_count == 1
    assert run.sleeps == []
    assert ei.value.retry_after == 120.0


def test_retry_after_at_cap_is_waited(mock_api, run) -> None:
    mock_api.get(P_HEALTH).mock(side_effect=[_error(429, {"Retry-After": "60"}), _health_ok()])
    run.call(lambda c: c.health())
    assert run.sleeps == [60.0]


def test_retry_after_cap_is_configurable(mock_api, run) -> None:
    mock_api.get(P_HEALTH).mock(side_effect=[_error(503, {"Retry-After": "120"}), _health_ok()])
    run.call(lambda c: c.health(), max_retry_after=300)
    assert run.sleeps == [120.0]


def test_exhausted_retries_raise_with_retry_after(mock_api, run) -> None:
    route = mock_api.get(P_HEALTH).mock(return_value=_error(429, {"Retry-After": "2"}))
    with pytest.raises(RateLimitError) as ei:
        run.call(lambda c: c.health(), max_retries=1)
    assert route.call_count == 2
    assert run.sleeps == [2.0]
    assert ei.value.retry_after == 2.0


@pytest.mark.parametrize(
    "exc",
    [
        httpx.ConnectError("refused"),
        httpx.ReadTimeout("slow"),
        httpx.ConnectTimeout("slow"),
        httpx.RemoteProtocolError("reset"),
    ],
)
def test_network_errors_and_timeouts_are_retried(mock_api, run, exc) -> None:
    route = mock_api.get(P_HEALTH).mock(side_effect=[exc, _health_ok()])
    resp = run.call(lambda c: c.health())
    assert resp.status == "up"
    assert route.call_count == 2
    assert len(run.sleeps) == 1


def test_timeout_exhaustion_raises_transport_error(mock_api, run) -> None:
    route = mock_api.get(P_HEALTH).mock(side_effect=httpx.ReadTimeout("slow"))
    with pytest.raises(TransportError) as ei:
        run.call(lambda c: c.health())
    assert route.call_count == 3
    assert isinstance(ei.value.__cause__, httpx.ReadTimeout)
    assert "ReadTimeout" in ei.value.message


def test_post_chunk_is_retried_in_place(mock_api, run) -> None:
    """A retried chunk resends the same body; the merge sees one response."""
    bodies: list[bytes] = []
    responses = iter(
        [
            _error(503),
            httpx.Response(
                200,
                json={
                    "response_time": "t",
                    "currency": "USD",
                    "items": {"A": {"market_hash_name": "A"}},
                },
            ),
        ]
    )

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(request.content)
        return next(responses)

    mock_api.post(P_PRICES_LATEST).mock(side_effect=handler)
    resp = run.call(lambda c: c.prices.latest(["A"]))
    assert list(resp.items) == ["A"]
    assert len(bodies) == 2
    assert bodies[0] == bodies[1]
