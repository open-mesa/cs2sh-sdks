"""AsyncClient mirrors the sync client.

A representative subset: GET/POST routing, gzip decompression, partial success,
error mapping, unauthenticated health, and sequential chunk sends merged in
order. Runs under pytest-asyncio auto mode (configured in pyproject).
"""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from conftest import BASE_URL, envelope, gzip_response, json_path, load, make_async_client
from cs2sh import (
    ApiError,
    AsyncClient,
    AuthenticationError,
    LatestPricesResponse,
    PermissionDeniedError,
    TransportError,
    UsageError,
)

AWP = "AWP | Asiimov (Field-Tested)"
P_PRICES_LATEST = "/v1/prices/latest"
P_SCHEMA = "/v1/schema"
P_HEALTH = "/health"


def _echo_latest(request: httpx.Request) -> httpx.Response:
    items = json.loads(request.content)["items"]
    return httpx.Response(
        200,
        json={
            "response_time": "t",
            "currency": "USD",
            "items": {name: {"market_hash_name": name} for name in items},
            "errors": [{"item": items[0], "code": "not_in_cache", "message": "first of chunk"}],
        },
    )


async def test_async_latest_get(mock_api, async_client) -> None:
    route = mock_api.get(P_PRICES_LATEST).mock(
        return_value=httpx.Response(200, json=load("latest-prices.json"))
    )
    resp = await async_client.prices.latest_all()

    assert route.calls.last.request.method == "GET"
    assert resp.currency == "USD"
    assert len(resp.items) == 3


async def test_async_latest_post_body_and_headers(mock_api, async_client) -> None:
    item_blob = load("latest-prices.json")["items"][AWP]
    route = mock_api.post(P_PRICES_LATEST).mock(
        return_value=httpx.Response(
            200, json={"response_time": "t", "currency": "USD", "items": {AWP: item_blob}}
        )
    )
    resp = await async_client.prices.latest([AWP])

    req = route.calls.last.request
    assert req.method == "POST"
    assert req.headers.get("Authorization") == "Bearer cs2_test"
    assert req.headers.get("Content-Type") == "application/json"
    assert json.loads(req.content) == {"items": [AWP]}
    assert AWP in resp.items


async def test_async_health_no_auth(mock_api, async_client) -> None:
    route = mock_api.get(P_HEALTH).mock(return_value=httpx.Response(200, json=load("health.json")))
    resp = await async_client.health()

    assert "authorization" not in route.calls.last.request.headers
    assert resp.status == "up"


async def test_async_schema(mock_api, async_client) -> None:
    route = mock_api.get(P_SCHEMA).mock(return_value=httpx.Response(200, json=load("schema.json")))
    resp = await async_client.schema()

    assert route.calls.last.request.method == "GET"
    assert resp.schema_version == "v3"
    assert len(resp.items) == 6


async def test_async_gzip_decompressed(mock_api, async_client) -> None:
    raw = load("latest-prices.json")
    mock_api.get(P_PRICES_LATEST).mock(return_value=gzip_response(raw))
    resp = await async_client.prices.latest_all()
    assert len(resp.items) == len(raw["items"])
    assert resp.items[AWP].buff is not None
    assert resp.items[AWP].buff.ask == json_path(raw, f"items.{AWP}.buff.ask")


async def test_async_partial_success_not_raised(mock_api, async_client) -> None:
    item_blob = load("latest-prices.json")["items"][AWP]
    mock_api.post(P_PRICES_LATEST).mock(
        return_value=httpx.Response(
            200,
            json={
                "response_time": "t",
                "currency": "USD",
                "items": {AWP: item_blob},
                "errors": [{"item": "Nope", "code": "unknown_item", "message": "not mapped"}],
            },
        )
    )
    resp = await async_client.prices.latest([AWP, "Nope"])
    assert AWP in resp.items
    assert resp.errors is not None
    assert resp.errors[0].code == "unknown_item"


async def test_async_error_mapping(mock_api) -> None:
    mock_api.get(P_HEALTH).mock(
        return_value=httpx.Response(
            401, json={"error": "unauthorized", "message": "invalid or expired API key"}
        )
    )
    async with make_async_client(max_retries=0) as c:
        with pytest.raises(AuthenticationError) as ei:
            await c.health()
    assert ei.value.status == 401
    assert ei.value.code == "unauthorized"


async def test_async_retry_then_success(mock_api) -> None:
    route = mock_api.get(P_HEALTH).mock(
        side_effect=[
            httpx.Response(
                429,
                headers={"Retry-After": "0"},
                json={"error": "rate_limited", "message": "rate limited"},
            ),
            httpx.Response(200, json=load("health.json")),
        ]
    )
    async with make_async_client(max_retries=2) as c:
        resp = await c.health()
    assert route.call_count == 2
    assert resp.status == "up"


async def test_async_chunking_merges_with_order(mock_api, async_client) -> None:
    route = mock_api.post(P_PRICES_LATEST).mock(side_effect=_echo_latest)
    items = [f"Item {i}" for i in range(250)]

    resp = await async_client.prices.latest(items)

    assert route.call_count == 3
    assert len(resp.items) == 250
    assert all(name in resp.items for name in items)
    # Chunks are issued sequentially, so merged errors stay in request order.
    assert resp.errors is not None
    assert [e.item for e in resp.errors] == ["Item 0", "Item 100", "Item 200"]


# --------------------------------------------------------------------------- #
# Async S1 (chunk error folding) + S2 (empty items) mirror the sync path       #
# --------------------------------------------------------------------------- #


async def test_async_foldable_chunk_does_not_lose_data(mock_api, async_client) -> None:
    """Async mirror of S1: chunk 2 all-invalid 400 folds; chunk 1 items survive."""

    def handler(request: httpx.Request) -> httpx.Response:
        items = json.loads(request.content)["items"]
        if "Item 0" in items:  # chunk 1
            return httpx.Response(
                200,
                json={
                    "response_time": "t",
                    "currency": "USD",
                    "items": {name: {"market_hash_name": name} for name in items},
                },
            )
        return httpx.Response(  # chunk 2 all-invalid
            400,
            json={
                "error": "validation_error",
                "message": "all requested items are invalid",
                "details": {
                    "errors": [
                        {"item": name, "code": "unknown_item", "message": "x"} for name in items
                    ]
                },
            },
        )

    mock_api.post(P_PRICES_LATEST).mock(side_effect=handler)
    resp = await async_client.prices.latest([f"Item {i}" for i in range(150)])

    assert len(resp.items) == 100
    assert resp.errors is not None
    assert len(resp.errors) == 50
    assert {e.item for e in resp.errors} == {f"Item {i}" for i in range(100, 150)}


async def test_async_non_foldable_chunk_raises(mock_api, async_client) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        items = json.loads(request.content)["items"]
        if "Item 0" in items:
            return httpx.Response(
                200,
                json=envelope(items={name: {"market_hash_name": name} for name in items}),
            )
        return httpx.Response(403, json={"error": "forbidden", "message": "outside your plan"})

    mock_api.post(P_PRICES_LATEST).mock(side_effect=handler)
    with pytest.raises(PermissionDeniedError):
        await async_client.prices.latest([f"Item {i}" for i in range(150)])


async def test_async_empty_items_raises_before_request(mock_api, async_client) -> None:
    route = mock_api.post(P_PRICES_LATEST).mock(side_effect=_echo_latest)
    get_route = mock_api.get(P_PRICES_LATEST).mock(
        return_value=httpx.Response(200, json=load("latest-prices.json"))
    )
    with pytest.raises(ValueError, match="at least one non-empty"):
        await async_client.prices.latest(["  ", ""])
    with pytest.raises(ValueError, match="at least one non-empty"):
        await async_client.prices.latest([])
    assert not route.called
    assert not get_route.called


# --------------------------------------------------------------------------- #
# Async mirrors: TransportError + keyless client                               #
# --------------------------------------------------------------------------- #


async def test_async_network_error_exhaustion_raises_transport_error(mock_api) -> None:
    route = mock_api.get(P_HEALTH).mock(side_effect=httpx.ConnectError("boom"))

    async with make_async_client(max_retries=1) as c:
        with pytest.raises(TransportError) as ei:
            await c.health()

    err = ei.value
    assert isinstance(err, ApiError)
    assert err.status is None
    assert err.code is None
    assert isinstance(err.__cause__, httpx.ConnectError)
    assert route.call_count == 2  # max_retries + 1


async def test_async_keyless_client_health_ok(mock_api, monkeypatch) -> None:
    monkeypatch.delenv("CS2SH_API_KEY", raising=False)
    route = mock_api.get(P_HEALTH).mock(return_value=httpx.Response(200, json=load("health.json")))

    async with AsyncClient(base_url=BASE_URL) as c:
        resp = await c.health()

    assert resp.status == "up"
    assert "authorization" not in route.calls.last.request.headers


async def test_async_keyless_authed_call_raises_usage_error(mock_api, monkeypatch) -> None:
    monkeypatch.delenv("CS2SH_API_KEY", raising=False)
    route = mock_api.get(P_PRICES_LATEST).mock(
        return_value=httpx.Response(200, json=load("latest-prices.json"))
    )

    async with AsyncClient(base_url=BASE_URL) as c:
        with pytest.raises(UsageError, match="No API key provided"):
            await c.prices.latest_all()

    assert not route.called


# --------------------------------------------------------------------------- #
# Chunks are sent one after another; parallel batching is gone                 #
# --------------------------------------------------------------------------- #


def test_async_client_has_no_chunk_concurrency_option() -> None:
    with pytest.raises(TypeError):
        AsyncClient(api_key="cs2_test", base_url=BASE_URL, chunk_concurrency=3)  # type: ignore[call-arg]


async def test_async_chunks_are_sent_sequentially(mock_api, async_client) -> None:
    """Each chunk POST completes before the next starts, in chunk order."""
    in_flight = 0
    max_in_flight = 0
    order: list[str] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal in_flight, max_in_flight
        in_flight += 1
        max_in_flight = max(max_in_flight, in_flight)
        order.append(json.loads(request.content)["items"][0])
        await asyncio.sleep(0.01)
        in_flight -= 1
        return _echo_latest(request)

    mock_api.post(P_PRICES_LATEST).mock(side_effect=handler)
    resp = await async_client.prices.latest([f"Item {i}" for i in range(250)])

    assert max_in_flight == 1
    assert order == ["Item 0", "Item 100", "Item 200"]
    assert len(resp.items) == 250


async def test_async_non_foldable_chunk_attaches_partial(mock_api, async_client) -> None:
    """A non-foldable error on a later chunk stops the call and carries the
    merged earlier chunks as ``.partial``; later chunks are never sent."""
    sent: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        items = json.loads(request.content)["items"]
        sent.append(items[0])
        if "Item 100" in items:
            return httpx.Response(403, json={"error": "forbidden", "message": "outside your plan"})
        return httpx.Response(
            200,
            json={
                "response_time": "t",
                "currency": "USD",
                "items": {name: {"market_hash_name": name} for name in items},
            },
        )

    mock_api.post(P_PRICES_LATEST).mock(side_effect=handler)
    with pytest.raises(PermissionDeniedError) as ei:
        await async_client.prices.latest([f"Item {i}" for i in range(250)])

    assert sent == ["Item 0", "Item 100"]
    partial = ei.value.partial
    assert isinstance(partial, LatestPricesResponse)
    assert len(partial.items) == 100
    assert all(f"Item {i}" in partial.items for i in range(100))


# --------------------------------------------------------------------------- #
# Async request pacing (requests_per_second)                                   #
# --------------------------------------------------------------------------- #


async def test_async_requests_per_second_spaces_sends(mock_api) -> None:
    route = mock_api.get(P_HEALTH).mock(return_value=httpx.Response(200, json=load("health.json")))
    sleeps: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)

    # interval = 1000 s; sleep is the recorder, so the loop clock barely advances.
    async with make_async_client(requests_per_second=0.001, sleep=fake_sleep) as c:
        await c.health()
        await c.health()

    assert route.call_count == 2
    assert len(sleeps) == 1  # first send goes straight through
    assert 999.0 < sleeps[0] <= 1000.0


async def test_async_variant_key_collision_keeps_base_and_phases(mock_api) -> None:
    """Async mirror of the base/phase cross-chunk merge."""
    from test_chunk_folding import M9, M9_P2, P_ARCHIVE_BUFF, _archive_handler, _filler

    mock_api.post(P_ARCHIVE_BUFF).mock(side_effect=_archive_handler)
    # Base first: a plain overwrite would let the phase-only carrier clobber it.
    items = [*_filler(0, 99), M9, *_filler(100, 50), M9_P2]

    async with make_async_client() as c:
        resp = await c.archive.buff(items)

    m9 = resp.items[M9]
    assert m9.count == 1
    assert m9.variants is not None
    assert set(m9.variants) == {"Phase 1", "Phase 2"}
    assert m9.variants["Phase 2"].data[0].sale_price == 900.0


async def test_async_decoding_error_raises_transport_error_without_retry(mock_api) -> None:
    """R14: a 2xx body that fails to decompress is a transport error, not retried."""
    route = mock_api.get(P_HEALTH).mock(
        side_effect=lambda request: httpx.Response(
            200, stream=httpx.ByteStream(b"not gzip"), headers={"Content-Encoding": "gzip"}
        )
    )
    async with make_async_client(max_retries=1) as c:
        with pytest.raises(TransportError, match="decompress"):
            await c.health()
    assert route.call_count == 1


async def test_async_network_error_while_reading_is_retried(mock_api) -> None:
    """R14: a network failure while reading the body is retried."""

    class Broken(httpx.AsyncByteStream):
        async def __aiter__(self):  # type: ignore[override]
            raise httpx.ReadError("connection reset mid-body")
            yield b""  # pragma: no cover

    route = mock_api.get(P_HEALTH).mock(
        side_effect=[
            httpx.Response(200, stream=Broken()),
            httpx.Response(200, json=load("health.json")),
        ]
    )
    sleeps: list[float] = []

    async def record(seconds: float) -> None:
        sleeps.append(seconds)

    async with make_async_client(sleep=record) as c:
        resp = await c.health()
    assert resp.status == "up"
    assert route.call_count == 2
    assert len(sleeps) == 1
