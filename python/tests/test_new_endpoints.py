"""FX, CSFloat buy-order books, and the BUFF / Youpin archives.

Routing and request shape for each new call (sync and async), fixture parsing
bound to raw JSON keys, and each chunked endpoint's all-missing code when a 404
omits ``details.errors``.
"""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from conftest import assert_at, envelope, gzip_response, load, make_async_client, make_client
from cs2sh import (
    ArchiveBuffResponse,
    ArchiveYoupinResponse,
    ArchiveYoupinSeries,
    CSFloatBuyOrdersHistoryResponse,
    CSFloatBuyOrdersLatestResponse,
    FXResponse,
)
from cs2sh._operation import wire_get

AWP = "AWP | Asiimov (Field-Tested)"
M9 = "★ M9 Bayonet | Doppler (Factory New)"
AK_CH = "AK-47 | Case Hardened (Field-Tested)"

P_FX = "/v1/fx"
P_CSFLOAT_LATEST = "/v1/market/csfloat/latest"
P_CSFLOAT_HISTORY = "/v1/market/csfloat/history"
P_ARCHIVE_BUFF = "/v1/archive/buff"
P_ARCHIVE_YOUPIN = "/v1/archive/youpin"


# --------------------------------------------------------------------------- #
# GET /v1/fx                                                                   #
# --------------------------------------------------------------------------- #


def test_fx_get_parses_rates(mock_api, client) -> None:
    raw = load("fx.json")
    route = mock_api.get(P_FX).mock(return_value=gzip_response(raw))

    resp = client.fx()

    req = route.calls.last.request
    assert req.method == "GET"
    assert req.url.query == b""
    assert req.headers.get("Authorization") == "Bearer cs2_test"
    assert isinstance(resp, FXResponse)
    assert_at(resp.base, raw, "base")
    assert_at(resp.updated_at, raw, "updated_at")
    assert_at(resp.collected_at, raw, "collected_at")
    assert resp.fresh is raw["fresh"]
    assert resp.rates == raw["rates"]
    assert resp.rates["USD"] == 1


async def test_async_fx(mock_api) -> None:
    raw = load("fx.json")
    mock_api.get(P_FX).mock(return_value=gzip_response(raw))
    async with make_async_client() as c:
        resp = await c.fx()
    assert resp.rates == raw["rates"]


# --------------------------------------------------------------------------- #
# GET /v1/market/csfloat/latest                                                #
# --------------------------------------------------------------------------- #


def test_csfloat_latest_parses_books(mock_api, client) -> None:
    raw = load("market-csfloat-latest.json")
    route = mock_api.get(P_CSFLOAT_LATEST).mock(return_value=gzip_response(raw))

    resp = client.market.csfloat.latest()

    assert route.calls.last.request.url.query == b""
    assert isinstance(resp, CSFloatBuyOrdersLatestResponse)
    assert set(resp.items) == set(raw["items"])
    for name, item in resp.items.items():
        raw_item = raw["items"][name]
        assert item.top_generic_bid == raw_item.get("top_generic_bid")
        assert item.orders is not None
        assert len(item.orders) == len(raw_item["orders"])
        for order, raw_order in zip(item.orders, raw_item["orders"]):
            assert order.price == raw_order["price"]
            assert order.quantity == raw_order.get("quantity")
            assert order.kind == raw_order["kind"]
            # ``conditions`` round-trips exactly, including ``{}`` on generic orders.
            assert (
                order.conditions.model_dump(by_alias=True, exclude_none=True)
                == (raw_order["conditions"])
            )

    variant = resp.items[M9].variants["Black Pearl"]  # type: ignore[index]
    raw_variant = raw["items"][M9]["variants"]["Black Pearl"]
    assert_at(variant.version, raw_variant, "version")
    assert_at(variant.top_generic_bid, raw_variant, "top_generic_bid")
    assert len(variant.orders) == len(raw_variant["orders"])


def test_csfloat_conditions_parse_camelcase_keys_and_keep_unknown() -> None:
    from cs2sh import CSFloatBuyOrder

    raw: dict[str, Any] = {
        "price": 12.5,
        "kind": "mixed",
        "conditions": {
            "stickers": [{"sId": 101, "s": 2}, {"sId": 7}],
            "keychains": [{"sId": 55}],
            "min_keychain_pattern": 10,
            "max_keychain_pattern": 20,
            "future_rule": {"x": 1},
        },
    }
    order = CSFloatBuyOrder.model_validate(raw)

    stickers = order.conditions.stickers
    assert stickers is not None
    assert [(s.sId, s.s) for s in stickers] == [(101, 2), (7, None)]
    assert order.conditions.keychains is not None
    assert order.conditions.keychains[0].sId == 55
    assert order.conditions.min_keychain_pattern == 10
    assert order.quantity is None
    # Unrecognized CSFloat rule keys on a mixed order are preserved verbatim.
    assert order.conditions.model_dump(by_alias=True, exclude_none=True) == raw["conditions"]


async def test_async_csfloat_latest(mock_api) -> None:
    raw = load("market-csfloat-latest.json")
    mock_api.get(P_CSFLOAT_LATEST).mock(return_value=gzip_response(raw))
    async with make_async_client() as c:
        resp = await c.market.csfloat.latest()
    assert set(resp.items) == set(raw["items"])


# --------------------------------------------------------------------------- #
# POST /v1/market/csfloat/history                                              #
# --------------------------------------------------------------------------- #


def test_csfloat_history_body_and_parse(mock_api, client) -> None:
    raw = load("market-csfloat-history-1d.json")
    route = mock_api.post(P_CSFLOAT_HISTORY).mock(return_value=gzip_response(raw))

    resp = client.market.csfloat.history([AK_CH, M9], start="2026-11-28", interval="1d")

    assert json.loads(route.calls.last.request.content) == {
        "start": "2026-11-28",
        "interval": "1d",
        "items": [AK_CH, M9],
    }
    assert isinstance(resp, CSFloatBuyOrdersHistoryResponse)
    assert_at(resp.interval, raw, "interval")
    item = resp.items[M9]
    raw_item = raw["items"][M9]
    assert item.count == raw_item["count"] == len(item.data)
    point, raw_point = item.data[0], raw_item["data"][0]
    assert_at(point.bucket, raw_point, "bucket")
    assert_at(point.top_generic_bid, raw_point, "top_generic_bid")
    assert len(point.orders) == len(raw_point["orders"])
    assert item.variants is not None
    assert set(item.variants) == set(raw_item["variants"])


def test_csfloat_history_start_is_optional(mock_api, client) -> None:
    route = mock_api.post(P_CSFLOAT_HISTORY).mock(return_value=httpx.Response(200, json=envelope()))
    client.market.csfloat.history([AWP])
    assert json.loads(route.calls.last.request.content) == {"items": [AWP]}


# --------------------------------------------------------------------------- #
# POST /v1/archive/buff and /v1/archive/youpin                                 #
# --------------------------------------------------------------------------- #


def test_archive_buff_body_and_parse(mock_api, client) -> None:
    raw = load("archive-buff.json")
    route = mock_api.post(P_ARCHIVE_BUFF).mock(return_value=gzip_response(raw))

    resp = client.archive.buff([AWP, M9], start="2026-11-20", end="2026-11-30")

    assert json.loads(route.calls.last.request.content) == {
        "start": "2026-11-20",
        "end": "2026-11-30",
        "items": [AWP, M9],
    }
    assert isinstance(resp, ArchiveBuffResponse)
    item, raw_item = resp.items[AWP], raw["items"][AWP]
    assert item.count == raw_item["count"] == len(item.data)
    first, raw_first = item.data[0], raw_item["data"][0]
    assert first.time == raw_first["time"]
    assert first.sale_price == raw_first["sale_price"]
    assert first.total_supply == raw_first["total_supply"]
    # Supply-only rows carry a null sale price; it stays None.
    nulls = [
        point
        for variant in (resp.items[M9].variants or {}).values()
        for point in variant.data
        if point.sale_price is None
    ]
    assert nulls, "fixture should contain a supply-only (null sale_price) row"
    assert all(point.total_supply is not None for point in nulls)


def test_archive_youpin_intervals_map(mock_api, client) -> None:
    raw = load("archive-youpin.json")
    route = mock_api.post(P_ARCHIVE_YOUPIN).mock(return_value=gzip_response(raw))

    resp = client.archive.youpin([AWP, M9])

    assert json.loads(route.calls.last.request.content) == {"items": [AWP, M9]}
    assert isinstance(resp, ArchiveYoupinResponse)
    item, raw_item = resp.items[AWP], raw["items"][AWP]
    assert raw_item["intervals"], "fixture should carry at least one interval"
    for key in raw_item["intervals"]:
        series = wire_get(item.intervals, key)
        assert isinstance(series, ArchiveYoupinSeries)
        assert series.count == raw_item["intervals"][key]["count"] == len(series.data)
        if series.data:
            raw_point = raw_item["intervals"][key]["data"][0]
            assert (series.data[0].bucket, series.data[0].time, series.data[0].price) == (
                raw_point["bucket"],
                raw_point["time"],
                raw_point["price"],
            )
    assert resp.items[M9].variants is not None
    phase = resp.items[M9].variants["Phase 1"]
    for key in raw["items"][M9]["variants"]["Phase 1"]["intervals"]:
        assert isinstance(wire_get(phase.intervals, key), ArchiveYoupinSeries)


def test_archive_youpin_keeps_unknown_interval_key() -> None:
    unknown = {"count": 1, "data": [{"bucket": "b", "time": "t", "price": 1.5}]}
    resp = ArchiveYoupinResponse.model_validate(
        envelope(items={AWP: {"market_hash_name": AWP, "intervals": {"24h": unknown}}})
    )
    intervals = resp.items[AWP].intervals
    assert intervals.h1 is None
    assert intervals.model_extra == {"24h": unknown}
    assert intervals.model_dump(by_alias=True, exclude_none=True) == {"24h": unknown}


async def test_async_archive_buff_and_youpin(mock_api) -> None:
    mock_api.post(P_ARCHIVE_BUFF).mock(return_value=gzip_response(load("archive-buff.json")))
    mock_api.post(P_ARCHIVE_YOUPIN).mock(return_value=gzip_response(load("archive-youpin.json")))
    async with make_async_client() as c:
        buff = await c.archive.buff([AWP])
        youpin = await c.archive.youpin([AWP])
    assert AWP in buff.items
    assert AWP in youpin.items


# --------------------------------------------------------------------------- #
# Chunk folding: each new endpoint's all-missing code                          #
# --------------------------------------------------------------------------- #


def _empty_entry(name: str) -> dict:
    """An item entry every chunked item response accepts (extra keys are kept)."""
    return {"market_hash_name": name, "count": 0, "data": [], "intervals": {}}


def _missing_404_without_details(request: httpx.Request) -> httpx.Response:
    items = json.loads(request.content)["items"]
    if "Item 0" in items:
        return httpx.Response(
            200,
            json=envelope(items={n: _empty_entry(n) for n in items}),
        )
    return httpx.Response(
        404, json={"error": "not_found", "message": "no requested items found in archive"}
    )


@pytest.mark.parametrize(
    ("path", "call", "code"),
    [
        (P_CSFLOAT_HISTORY, lambda c, items: c.market.csfloat.history(items), "not_in_cache"),
        (P_ARCHIVE_BUFF, lambda c, items: c.archive.buff(items), "not_in_archive"),
        (P_ARCHIVE_YOUPIN, lambda c, items: c.archive.youpin(items), "not_in_archive"),
    ],
)
def test_new_chunked_endpoints_fold_with_their_missing_code(mock_api, path, call, code) -> None:
    mock_api.post(path).mock(side_effect=_missing_404_without_details)
    with make_client() as c:
        resp = call(c, [f"Item {i}" for i in range(150)])
    assert len(resp.items) == 100
    assert resp.errors is not None
    assert len(resp.errors) == 50
    assert {e.code for e in resp.errors} == {code}
