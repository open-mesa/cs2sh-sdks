"""``currency`` and ``sources`` request parameters, and currency-bearing responses.

``currency`` goes in the POST body, or the query on the three GET latest routes
plus ``GET /v1/prices/latest``. ``sources`` on latest prices is a body array on
POST and one comma-joined query key on GET. Unset (or empty ``sources``) is
never sent, so the server applies its own defaults.
"""

from __future__ import annotations

import json
from typing import Any, Callable

import httpx
import pytest

from conftest import envelope, load, make_async_client, make_client
from cs2sh import ArchiveSteamResponse, Client, LatestPricesResponse, SchemaResponse

AWP = "AWP | Asiimov (Field-Tested)"
EMPTY_200 = envelope(currency="EUR")

# (route, call with currency="EUR", expected body without "items")
POST_CASES: list[tuple[str, Callable[[Client], Any], dict[str, Any]]] = [
    (
        "/v1/prices/latest",
        lambda c: c.prices.latest([AWP], currency="EUR"),
        {"currency": "EUR"},
    ),
    (
        "/v1/prices/history",
        lambda c: c.prices.history([AWP], start="2026-11-01", currency="EUR"),
        {"start": "2026-11-01", "currency": "EUR"},
    ),
    (
        "/v1/market/buff/history",
        lambda c: c.market.buff.history([AWP], start="2026-11-01", currency="EUR"),
        {"start": "2026-11-01", "currency": "EUR"},
    ),
    (
        "/v1/market/steam/history",
        lambda c: c.market.steam.history([AWP], start="2026-11-01", interval="1d", currency="EUR"),
        {"start": "2026-11-01", "interval": "1d", "currency": "EUR"},
    ),
    (
        "/v1/market/csfloat/history",
        lambda c: c.market.csfloat.history([AWP], currency="EUR"),
        {"currency": "EUR"},
    ),
    (
        "/v1/archive/history",
        lambda c: c.archive.history([AWP], start="2026-11-01", currency="EUR"),
        {"start": "2026-11-01", "currency": "EUR"},
    ),
    (
        "/v1/archive/csfloat",
        lambda c: c.archive.csfloat([AWP], currency="EUR"),
        {"currency": "EUR"},
    ),
    (
        "/v1/archive/steam",
        lambda c: c.archive.steam([AWP], start="2026-11-01", interval="1d", currency="EUR"),
        {"start": "2026-11-01", "interval": "1d", "currency": "EUR"},
    ),
    ("/v1/archive/buff", lambda c: c.archive.buff([AWP], currency="EUR"), {"currency": "EUR"}),
    ("/v1/archive/youpin", lambda c: c.archive.youpin([AWP], currency="EUR"), {"currency": "EUR"}),
]

# (route, the bound GET method; called with and without currency)
GET_CASES: list[tuple[str, Callable[[Client], Any]]] = [
    ("/v1/prices/latest", lambda c: c.prices.latest_all),
    ("/v1/market/buff/latest", lambda c: c.market.buff.latest),
    ("/v1/market/steam/latest", lambda c: c.market.steam.latest),
    ("/v1/market/csfloat/latest", lambda c: c.market.csfloat.latest),
]


@pytest.mark.parametrize(("path", "call", "expected"), POST_CASES)
def test_post_sends_currency_in_body(mock_api, client, path, call, expected) -> None:
    route = mock_api.post(path).mock(return_value=httpx.Response(200, json=EMPTY_200))
    call(client)
    req = route.calls.last.request
    assert json.loads(req.content) == {**expected, "items": [AWP]}
    assert req.url.query == b""  # POST parameters never go in the URL


@pytest.mark.parametrize(("path", "method"), GET_CASES)
def test_get_sends_currency_as_query(mock_api, client, path, method) -> None:
    route = mock_api.get(path).mock(return_value=httpx.Response(200, json=EMPTY_200))
    resp = method(client)(currency="EUR")
    req = route.calls.last.request
    assert req.url.query == b"currency=EUR"
    assert req.content == b""
    assert resp.currency == "EUR"


@pytest.mark.parametrize(("path", "method"), GET_CASES)
def test_get_without_currency_has_no_query(mock_api, client, path, method) -> None:
    route = mock_api.get(path).mock(return_value=httpx.Response(200, json=EMPTY_200))
    method(client)()
    assert route.calls.last.request.url.query == b""
    assert "?" not in str(route.calls.last.request.url)


def test_latest_all_sources_are_one_comma_joined_key(mock_api, client) -> None:
    route = mock_api.get("/v1/prices/latest").mock(return_value=httpx.Response(200, json=EMPTY_200))
    client.prices.latest_all(sources=["buff", "steam"], currency="GBP")
    url = route.calls.last.request.url
    # One ``sources`` key (the server rejects a repeated key), deterministic order.
    assert url.params.multi_items() == [("currency", "GBP"), ("sources", "buff,steam")]


def test_latest_post_sends_sources_array(mock_api, client) -> None:
    route = mock_api.post("/v1/prices/latest").mock(
        return_value=httpx.Response(200, json=EMPTY_200)
    )
    client.prices.latest([AWP], sources=("buff", "csfloat"))
    assert json.loads(route.calls.last.request.content) == {
        "sources": ["buff", "csfloat"],
        "items": [AWP],
    }


def test_empty_sources_means_unset(mock_api, client) -> None:
    get_route = mock_api.get("/v1/prices/latest").mock(
        return_value=httpx.Response(200, json=EMPTY_200)
    )
    post_route = mock_api.post("/v1/prices/latest").mock(
        return_value=httpx.Response(200, json=EMPTY_200)
    )
    client.prices.latest_all(sources=[])
    client.prices.latest([AWP], sources=[])
    assert get_route.calls.last.request.url.query == b""
    assert json.loads(post_route.calls.last.request.content) == {"items": [AWP]}


def test_currency_is_replicated_into_every_chunk(mock_api, client) -> None:
    def echo(request: httpx.Request) -> httpx.Response:
        items = json.loads(request.content)["items"]
        return httpx.Response(
            200, json=envelope(currency="JPY", items={n: {"market_hash_name": n} for n in items})
        )

    route = mock_api.post("/v1/prices/latest").mock(side_effect=echo)
    resp = client.prices.latest([f"Item {i}" for i in range(150)], currency="JPY")
    bodies = [json.loads(call.request.content) for call in route.calls]
    assert [b["currency"] for b in bodies] == ["JPY", "JPY"]
    assert resp.currency == "JPY"
    assert len(resp.items) == 150


async def test_async_currency_query_and_body(mock_api) -> None:
    get_route = mock_api.get("/v1/market/csfloat/latest").mock(
        return_value=httpx.Response(200, json=EMPTY_200)
    )
    post_route = mock_api.post("/v1/archive/youpin").mock(
        return_value=httpx.Response(200, json=EMPTY_200)
    )
    async with make_async_client() as c:
        await c.market.csfloat.latest(currency="EUR")
        await c.archive.youpin([AWP], start="2026-11-01", currency="EUR")
    assert get_route.calls.last.request.url.query == b"currency=EUR"
    assert json.loads(post_route.calls.last.request.content) == {
        "start": "2026-11-01",
        "currency": "EUR",
        "items": [AWP],
    }


async def test_async_latest_all_query(mock_api) -> None:
    route = mock_api.get("/v1/prices/latest").mock(return_value=httpx.Response(200, json=EMPTY_200))
    async with make_async_client() as c:
        await c.prices.latest_all(sources=["youpin"], currency="CNY")
    assert route.calls.last.request.url.params.multi_items() == [
        ("currency", "CNY"),
        ("sources", "youpin"),
    ]


# --------------------------------------------------------------------------- #
# Response models                                                              #
# --------------------------------------------------------------------------- #


def test_eur_response_keeps_currency_and_prices_unconverted() -> None:
    raw = load("latest-prices-eur.json")
    resp = LatestPricesResponse.model_validate(raw)
    assert resp.currency == "EUR"
    assert resp.items[AWP].buff is not None
    assert resp.items[AWP].buff.ask == raw["items"][AWP]["buff"]["ask"]


def test_partial_latest_fixture_keeps_errors_and_items() -> None:
    raw = load("latest-prices-partial.json")
    resp = LatestPricesResponse.model_validate(raw)
    assert resp.errors is not None
    assert [(e.item, e.code) for e in resp.errors] == [
        (e["item"], e["code"]) for e in raw["errors"]
    ]
    assert set(resp.items) == set(raw["items"])


def test_unsupported_source_item_error_code_parses() -> None:
    resp = LatestPricesResponse.model_validate(
        envelope(errors=[{"item": AWP, "code": "unsupported_source", "message": "m"}])
    )
    assert resp.errors is not None
    assert resp.errors[0].code == "unsupported_source"


def test_archive_steam_raw_price() -> None:
    raw = load("archive-steam-1d.json")
    resp = ArchiveSteamResponse.model_validate(raw)
    item = resp.items[AWP]
    raw_bucket = raw["items"][AWP]["data"][0]
    assert item.data[0].raw_price == raw_bucket["raw_price"]
    assert item.data[0].price == raw_bucket["price"]
    assert "raw_price" not in (item.data[0].model_extra or {})


def test_schema_wear_float_range() -> None:
    raw = load("schema.json")
    resp = SchemaResponse.model_validate(raw)
    with_range = {
        name: entry["wear_float_range"]
        for name, entry in raw["items"].items()
        if "wear_float_range" in entry
    }
    assert with_range, "schema fixture should carry wear_float_range"
    for name, want in with_range.items():
        got = resp.items[name].wear_float_range
        assert got is not None
        assert (got.min, got.max) == (want["min"], want["max"])
        assert "wear_float_range" not in (resp.items[name].model_extra or {})


async def test_sync_and_async_clients_expose_the_same_calls() -> None:
    groups = ["prices", "liquidity", "archive", "market.buff", "market.steam", "market.csfloat"]
    groups += ["sales", "live", "live.csfloat", "live.steam", "live.youpin"]
    with make_client() as sync:
        async with make_async_client() as aio:
            for group in groups:
                s_obj, a_obj = sync, aio
                for part in group.split("."):
                    s_obj, a_obj = getattr(s_obj, part), getattr(a_obj, part)
                public = {n for n in dir(s_obj) if not n.startswith("_")}
                assert public == {n for n in dir(a_obj) if not n.startswith("_")}, group
            for name in ("fx", "schema", "health", "account"):
                assert callable(getattr(sync, name)) and callable(getattr(aio, name))
