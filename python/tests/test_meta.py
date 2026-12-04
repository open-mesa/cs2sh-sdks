"""Response ``.meta`` on every endpoint, on both clients.

``meta`` carries the HTTP status, ``X-Request-ID``, and the rate-limit headers
(``X-RateLimit-*`` and the live demo ``X-Live-Demo-*``). It is a private
attribute: never in ``model_dump()``, JSON, or the repr. A merged chunked
response carries the meta of its last successful chunk.
"""

from __future__ import annotations

import asyncio
import inspect
import json
from pathlib import Path
from typing import Any, Optional

import httpx
import pytest

import cs2sh
from conftest import load, make_async_client, make_client
from cs2sh import LatestPricesResponse, PermissionDeniedError, ResponseMeta
from cs2sh._base import _Response
from cs2sh._spec import OPERATIONS
from cs2sh._transport import meta_from_headers

ITEM = "AK-47 | Redline (Field-Tested)"
START = "2026-01-01"

#: Required keyword arguments, by name, for calling any operation.
REQUIRED_ARGS: dict[str, Any] = {"items": [ITEM], "start": START, "interval": "1d"}

#: A captured body per operation where one exists; the rest get a minimal valid body.
IR = json.loads((Path(__file__).resolve().parents[2] / "spec" / "ir.json").read_text())
FIXTURE_FOR: dict[str, str] = {}
for _name, _op in sorted(IR["fixtures"].items()):
    FIXTURE_FOR.setdefault(_op, _name)

META_HEADERS = {
    "X-Request-ID": "req-123",
    "X-RateLimit-Limit": "0.5",
    "X-RateLimit-Remaining": "4",
    "X-RateLimit-Reset": "12",
    "X-Live-Demo-Limit": "20",
    "X-Live-Demo-Remaining": "17",
}

EXPECTED_META = ResponseMeta(
    status=200,
    request_id="req-123",
    rate_limit_limit=0.5,
    rate_limit_remaining=4,
    rate_limit_reset=12,
    live_demo_limit=20,
    live_demo_remaining=17,
)


def _invoke(client: Any, op_id: str) -> Any:
    target = client
    for part in op_id.split("."):
        target = getattr(target, part)
    signature = inspect.signature(target)
    kwargs = {
        name: REQUIRED_ARGS[name]
        for name, param in signature.parameters.items()
        if param.default is inspect.Parameter.empty
    }
    return target(**kwargs)


def _call(kind: str, op_id: str, sleeps: list[float]) -> Any:
    if kind == "sync":
        with make_client(sleep=sleeps.append) as c:
            return _invoke(c, op_id)

    async def record(seconds: float) -> None:
        sleeps.append(seconds)

    async def go() -> Any:
        async with make_async_client(sleep=record) as c:
            return await _invoke(c, op_id)

    return asyncio.run(go())


@pytest.mark.parametrize("kind", ["sync", "async"])
@pytest.mark.parametrize("op_id", sorted(OPERATIONS))
def test_every_operation_retries_and_carries_meta(mock_api, kind, op_id) -> None:
    """Every IR operation, on both clients: callable, a 503 is retried, and the
    parsed response carries the meta of the 200 that answered."""
    op = OPERATIONS[op_id]
    fixture = FIXTURE_FOR.get(op_id)
    body = load(fixture) if fixture else {}  # missing fields take their defaults
    route = mock_api.route(method=op.method, path=op.path).mock(
        side_effect=[
            httpx.Response(
                503,
                headers={"Retry-After": "0", "X-Request-ID": "req-failed"},
                json={"error": "service_unavailable", "message": "warming up"},
            ),
            httpx.Response(200, headers=META_HEADERS, json=body),
        ]
    )
    sleeps: list[float] = []

    resp = _call(kind, op_id, sleeps)

    assert route.call_count == 2
    assert sleeps == [0.0]
    assert isinstance(resp, op.response)
    assert resp.meta == EXPECTED_META


def test_operation_table_matches_the_ir() -> None:
    assert sorted(OPERATIONS) == sorted(op["id"] for op in IR["operations"])
    assert len(OPERATIONS) == 60


def test_every_operation_response_has_meta() -> None:
    for op in OPERATIONS.values():
        assert issubclass(op.response, _Response), op.id
        assert getattr(cs2sh, op.response.__name__) is op.response
    assert not issubclass(cs2sh.ErrorResponse, _Response)


def test_meta_is_not_serialized(mock_api) -> None:
    raw = load("fx.json")
    mock_api.get("/v1/fx").mock(return_value=httpx.Response(200, headers=META_HEADERS, json=raw))
    with make_client() as c:
        resp = c.fx()

    assert resp.meta.request_id == "req-123"
    dumped = resp.model_dump(by_alias=True)
    assert "meta" not in dumped
    assert "_meta" not in dumped
    assert dumped == raw
    as_json = json.loads(resp.model_dump_json(by_alias=True))
    assert as_json == raw
    assert "req-123" not in repr(resp)


def test_meta_defaults_when_headers_absent(mock_api) -> None:
    mock_api.get("/health").mock(return_value=httpx.Response(200, json=load("health.json")))
    with make_client() as c:
        resp = c.health()
    assert resp.meta == ResponseMeta(status=200)


def test_hand_built_model_has_empty_meta() -> None:
    resp = LatestPricesResponse.model_validate(load("latest-prices.json"))
    assert resp.meta == ResponseMeta()
    assert resp.meta.status == 0


@pytest.mark.parametrize(
    ("headers", "expected"),
    [
        ({"x-request-id": " abc "}, ResponseMeta(status=201, request_id="abc")),
        ({"X-Request-ID": ""}, ResponseMeta(status=201)),
        ({"X-RateLimit-Limit": "60"}, ResponseMeta(status=201, rate_limit_limit=60.0)),
        (
            {"X-RateLimit-Remaining": "many", "X-RateLimit-Reset": "1.5"},
            ResponseMeta(status=201),
        ),
        ({"X-Live-Demo-Remaining": "0"}, ResponseMeta(status=201, live_demo_remaining=0)),
    ],
)
def test_meta_from_headers(headers, expected) -> None:
    assert meta_from_headers(201, httpx.Headers(headers)) == expected


def _chunk_handler(fail_chunk: Optional[int] = None, fold_last: bool = False) -> Any:
    """Echo items; each chunk's response carries X-Request-ID ``chunk-<n>``."""

    def handler(request: httpx.Request) -> httpx.Response:
        items = json.loads(request.content)["items"]
        index = int(items[0].split()[1]) // 100
        headers = {"X-Request-ID": f"chunk-{index}", "X-RateLimit-Remaining": str(10 - index)}
        if index == fail_chunk:
            return httpx.Response(
                403, headers=headers, json={"error": "forbidden", "message": "plan"}
            )
        if fold_last and index == 2:
            return httpx.Response(
                404,
                headers=headers,
                json={
                    "error": "not_found",
                    "message": "no requested items found",
                    "details": {
                        "errors": [
                            {"item": name, "code": "not_in_cache", "message": "x"} for name in items
                        ]
                    },
                },
            )
        return httpx.Response(
            200,
            headers=headers,
            json={
                "response_time": "2026-11-30T12:00:00Z",
                "currency": "USD",
                "items": {name: {"market_hash_name": name} for name in items},
            },
        )

    return handler


ITEMS_250 = [f"Item {i}" for i in range(250)]


def test_merged_response_carries_last_chunk_meta(mock_api) -> None:
    mock_api.post("/v1/prices/latest").mock(side_effect=_chunk_handler())
    with make_client() as c:
        resp = c.prices.latest(ITEMS_250)
    assert len(resp.items) == 250
    assert resp.meta == ResponseMeta(status=200, request_id="chunk-2", rate_limit_remaining=8)


async def test_async_merged_response_carries_last_chunk_meta(mock_api) -> None:
    mock_api.post("/v1/prices/latest").mock(side_effect=_chunk_handler())
    async with make_async_client() as c:
        resp = await c.prices.latest(ITEMS_250)
    assert resp.meta.request_id == "chunk-2"


def test_folded_last_chunk_keeps_last_successful_meta(mock_api) -> None:
    mock_api.post("/v1/prices/latest").mock(side_effect=_chunk_handler(fold_last=True))
    with make_client() as c:
        resp = c.prices.latest(ITEMS_250)
    assert len(resp.items) == 200
    assert resp.errors is not None and len(resp.errors) == 50
    assert resp.meta.request_id == "chunk-1"
    assert resp.meta.status == 200


def test_partial_carries_last_successful_chunk_meta(mock_api) -> None:
    mock_api.post("/v1/prices/latest").mock(side_effect=_chunk_handler(fail_chunk=2))
    with make_client() as c:
        with pytest.raises(PermissionDeniedError) as ei:
            c.prices.latest(ITEMS_250)
    partial = ei.value.partial
    assert isinstance(partial, LatestPricesResponse)
    assert len(partial.items) == 200
    assert partial.meta.request_id == "chunk-1"
    assert ei.value.request_id == "chunk-2"
