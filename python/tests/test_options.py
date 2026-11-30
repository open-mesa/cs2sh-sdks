"""Client options: per-attempt timeout, ``with_options`` copies, validation."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from conftest import load, make_async_client, make_client
from cs2sh import ConfigError, ServerError
from cs2sh.config import DEFAULT_MAX_RETRIES, DEFAULT_MAX_RETRY_AFTER, DEFAULT_TIMEOUT

P_HEALTH = "/health"
P_PRICES_LATEST = "/v1/prices/latest"


def _timeout_of(route: Any) -> dict[str, float]:
    return route.calls.last.request.extensions["timeout"]


def _all(seconds: float) -> dict[str, float]:
    return {"connect": seconds, "read": seconds, "write": seconds, "pool": seconds}


def test_defaults() -> None:
    assert DEFAULT_TIMEOUT == 30.0
    assert DEFAULT_MAX_RETRIES == 2
    assert DEFAULT_MAX_RETRY_AFTER == 60.0
    with make_client() as c:
        assert c.config.timeout == 30.0
        assert c.config.max_retries == 2
        assert c.config.max_retry_after == 60.0


def test_default_timeout_is_sent_per_attempt(mock_api) -> None:
    route = mock_api.get(P_HEALTH).mock(return_value=httpx.Response(200, json=load("health.json")))
    with make_client() as c:
        c.health()
    assert _timeout_of(route) == _all(30.0)


def test_client_timeout_is_configurable(mock_api) -> None:
    route = mock_api.get(P_HEALTH).mock(return_value=httpx.Response(200, json=load("health.json")))
    with make_client(timeout=5) as c:
        c.health()
    assert _timeout_of(route) == _all(5.0)


async def test_async_client_timeout_is_configurable(mock_api) -> None:
    route = mock_api.get(P_HEALTH).mock(return_value=httpx.Response(200, json=load("health.json")))
    async with make_async_client(timeout=7.5) as c:
        await c.health()
    assert _timeout_of(route) == _all(7.5)


def test_with_options_overrides_timeout_for_the_copy_only(mock_api) -> None:
    route = mock_api.get(P_HEALTH).mock(return_value=httpx.Response(200, json=load("health.json")))
    with make_client() as c:
        fast = c.with_options(timeout=2)
        fast.health()
        assert _timeout_of(route) == _all(2.0)
        c.health()
        assert _timeout_of(route) == _all(30.0)
        assert fast.config.timeout == 2.0
        assert c.config.timeout == 30.0


def test_with_options_reaches_resources(mock_api) -> None:
    """Resource namespaces on the copy send through the copy, not the original."""
    route = mock_api.get(P_PRICES_LATEST).mock(
        return_value=httpx.Response(200, json=load("latest-prices.json"))
    )
    with make_client() as c:
        c.with_options(timeout=3).prices.latest_all()
        assert _timeout_of(route) == _all(3.0)
        c.prices.latest_all()
        assert _timeout_of(route) == _all(30.0)


def test_with_options_overrides_max_retries(mock_api) -> None:
    route = mock_api.get(P_HEALTH).mock(
        return_value=httpx.Response(503, json={"error": "service_unavailable", "message": "m"})
    )
    sleeps: list[float] = []
    with make_client(sleep=sleeps.append) as c:
        with pytest.raises(ServerError):
            c.with_options(max_retries=0).health()
        assert route.call_count == 1
        with pytest.raises(ServerError):
            c.health()
        assert route.call_count == 1 + 3
    assert len(sleeps) == 2  # the copy kept the original's sleep hook


def test_with_options_shares_the_pool_and_closing_the_copy_is_a_noop(mock_api) -> None:
    mock_api.get(P_HEALTH).mock(return_value=httpx.Response(200, json=load("health.json")))
    c = make_client()
    copy = c.with_options(timeout=1)
    assert copy._http is c._http
    assert copy._limiter is c._limiter
    copy.close()
    assert c._http.is_closed is False
    c.health()
    c.close()
    assert c._http.is_closed is True


def test_with_options_none_keeps_values() -> None:
    with make_client(timeout=9, max_retries=4) as c:
        same = c.with_options()
        assert same.config == c.config
        assert same is not c


@pytest.mark.parametrize("kwargs", [{"timeout": 0}, {"timeout": -1}, {"max_retries": -1}])
def test_with_options_validates(kwargs) -> None:
    with make_client() as c:
        with pytest.raises(ConfigError):
            c.with_options(**kwargs)


async def test_async_with_options(mock_api) -> None:
    route = mock_api.get(P_HEALTH).mock(
        side_effect=[
            httpx.Response(503, json={"error": "service_unavailable", "message": "m"}),
            httpx.Response(200, json=load("health.json")),
        ]
    )
    async with make_async_client() as c:
        copy = c.with_options(timeout=4, max_retries=0)
        assert copy._http is c._http
        with pytest.raises(ServerError):
            await copy.health()
        assert _timeout_of(route) == _all(4.0)
        await copy.aclose()
        assert c._http.is_closed is False
        resp = await c.health()
        assert resp.status == "up"
        assert copy.config.max_retries == 0
        assert c.config.max_retries == 2


@pytest.mark.parametrize(
    "kwargs",
    [
        {"timeout": 0},
        {"timeout": -5},
        {"max_retries": -1},
        {"max_retry_after": -1},
    ],
)
def test_constructor_validates_options(kwargs) -> None:
    with pytest.raises(ConfigError):
        make_client(**kwargs)
    with pytest.raises(ConfigError):
        make_async_client(**kwargs)
