"""Transport behavior: routing, headers, body shaping, retries, lifecycle.

Covers:

* GET (``prices.latest_all``) vs POST (``prices.latest``) routing;
* required headers (Authorization Bearer, Accept-Encoding gzip, Accept) and
  POST ``Content-Type``; GET carries no body and no Content-Type;
* POST bodies drop ``None`` optionals so server defaults apply;
* gzip ``Content-Encoding`` responses are transparently decompressed;
* retry on 429 / transient network error (full retry policy: test_retries.py);
* context-manager closes an owned http client but never an injected one;
* ``health()`` sends no Authorization (it is the only unauthenticated route).
"""

from __future__ import annotations

import json

import httpx
import pytest

from conftest import BASE_URL, gzip_response, json_path, load, make_client
from cs2sh import Client, UsageError

AWP = "AWP | Asiimov (Field-Tested)"
REDLINE = "AK-47 | Redline (Field-Tested)"

P_PRICES_LATEST = "/v1/prices/latest"
P_PRICES_HISTORY = "/v1/prices/history"
P_SCHEMA = "/v1/schema"
P_HEALTH = "/health"


# --------------------------------------------------------------------------- #
# GET vs POST routing                                                          #
# --------------------------------------------------------------------------- #


def test_prices_latest_all_issues_get(mock_api, client) -> None:
    route = mock_api.get(P_PRICES_LATEST).mock(
        return_value=httpx.Response(200, json=load("latest-prices.json"))
    )
    resp = client.prices.latest_all()

    assert route.called
    req = route.calls.last.request
    assert req.method == "GET"
    assert req.content == b""  # no body on a GET dump
    assert req.url.query == b""  # unset params never reach the URL
    assert resp.currency == "USD"
    assert len(resp.items) == 3


def test_prices_latest_requires_items(client) -> None:
    """``latest`` is the POST call; the all-items GET is ``latest_all``."""
    with pytest.raises(TypeError):
        client.prices.latest()  # type: ignore[call-arg]


def test_prices_latest_empty_list_raises(mock_api, client) -> None:
    """A PROVIDED empty items list raises before any I/O - never the GET dump."""
    get_route = mock_api.get(P_PRICES_LATEST).mock(
        return_value=httpx.Response(200, json=load("latest-prices.json"))
    )
    post_route = mock_api.post(P_PRICES_LATEST).mock(
        return_value=httpx.Response(200, json=load("latest-prices.json"))
    )
    with pytest.raises(ValueError, match="at least one non-empty"):
        client.prices.latest([])
    assert not get_route.called
    assert not post_route.called


def test_prices_latest_with_items_issues_post(mock_api, client) -> None:
    item_blob = load("latest-prices.json")["items"][AWP]
    route = mock_api.post(P_PRICES_LATEST).mock(
        return_value=httpx.Response(
            200,
            json={"response_time": "t", "currency": "USD", "items": {AWP: item_blob}},
        )
    )
    resp = client.prices.latest([AWP])

    req = route.calls.last.request
    assert req.method == "POST"
    assert json.loads(req.content) == {"items": [AWP]}
    assert AWP in resp.items


# --------------------------------------------------------------------------- #
# Headers                                                                      #
# --------------------------------------------------------------------------- #


def test_v1_request_headers(mock_api, client) -> None:
    route = mock_api.get(P_PRICES_LATEST).mock(
        return_value=httpx.Response(200, json=load("latest-prices.json"))
    )
    client.prices.latest_all()

    headers = route.calls.last.request.headers
    assert headers.get("Authorization") == "Bearer cs2_test"
    assert headers.get("Accept-Encoding") == "gzip"
    assert headers.get("Accept") == "application/json"
    # A GET carries no JSON body, hence no Content-Type.
    assert "content-type" not in headers


def test_post_sends_json_content_type(mock_api, client) -> None:
    route = mock_api.post(P_PRICES_LATEST).mock(
        return_value=httpx.Response(
            200, json={"response_time": "t", "currency": "USD", "items": {}}
        )
    )
    client.prices.latest([AWP])
    assert route.calls.last.request.headers.get("Content-Type") == "application/json"


def test_health_sends_no_authorization(mock_api, client) -> None:
    route = mock_api.get(P_HEALTH).mock(return_value=httpx.Response(200, json=load("health.json")))
    resp = client.health()

    headers = route.calls.last.request.headers
    assert "authorization" not in headers
    # Even unauthenticated, the SDK still advertises gzip support.
    assert headers.get("Accept-Encoding") == "gzip"
    assert resp.status == "up"


def test_schema_sends_auth_and_issues_get(mock_api, client) -> None:
    route = mock_api.get(P_SCHEMA).mock(return_value=httpx.Response(200, json=load("schema.json")))
    resp = client.schema()

    req = route.calls.last.request
    assert req.method == "GET"
    assert req.content == b""  # no body on the catalog GET
    # Unlike /health, /v1/schema IS authenticated (all plans incl. DEMO).
    assert req.headers.get("Authorization") == "Bearer cs2_test"
    assert req.headers.get("Accept-Encoding") == "gzip"
    assert req.url.query == b""  # any query string would be a 400
    assert resp.schema_version == "v3"


# --------------------------------------------------------------------------- #
# Body shaping: None-drop vs full body                                         #
# --------------------------------------------------------------------------- #


def test_post_body_drops_none_optionals(mock_api, client) -> None:
    route = mock_api.post(P_PRICES_HISTORY).mock(
        return_value=httpx.Response(
            200,
            json={
                "response_time": "t",
                "currency": "USD",
                "start": "2026-01-01",
                "end": "2026-01-01",
                "interval": "5m",
                "items": {},
            },
        )
    )
    client.prices.history(items=[REDLINE], start="2026-01-01")

    body = json.loads(route.calls.last.request.content)
    assert body == {"start": "2026-01-01", "items": [REDLINE]}
    assert "end" not in body
    assert "sources" not in body
    assert "interval" not in body


def test_post_body_includes_all_provided_params(mock_api, client) -> None:
    route = mock_api.post(P_PRICES_HISTORY).mock(
        return_value=httpx.Response(
            200,
            json={
                "response_time": "t",
                "currency": "USD",
                "start": "2026-01-01",
                "end": "2026-01-08",
                "interval": "1h",
                "items": {},
            },
        )
    )
    client.prices.history(
        items=[REDLINE],
        start="2026-01-01",
        end="2026-01-08",
        sources=["buff", "csfloat"],
        interval="1h",
    )

    body = json.loads(route.calls.last.request.content)
    assert body == {
        "start": "2026-01-01",
        "end": "2026-01-08",
        "sources": ["buff", "csfloat"],
        "interval": "1h",
        "items": [REDLINE],
    }


# --------------------------------------------------------------------------- #
# gzip decompression                                                           #
# --------------------------------------------------------------------------- #


def test_gzip_encoded_response_is_decompressed(mock_api, client) -> None:
    raw = load("latest-prices.json")
    mock_api.get(P_PRICES_LATEST).mock(return_value=gzip_response(raw))
    resp = client.prices.latest_all()

    assert resp.currency == raw["currency"]
    assert len(resp.items) == len(raw["items"])
    assert resp.items[AWP].buff is not None
    assert resp.items[AWP].buff.ask == json_path(raw, f"items.{AWP}.buff.ask")


# --------------------------------------------------------------------------- #
# Retries                                                                      #
# --------------------------------------------------------------------------- #


def test_retries_on_429_then_succeeds(mock_api) -> None:
    route = mock_api.get(P_PRICES_LATEST).mock(
        side_effect=[
            httpx.Response(
                429,
                headers={"Retry-After": "0"},
                json={"error": "rate_limited", "message": "rate limited"},
            ),
            httpx.Response(200, json=load("latest-prices.json")),
        ]
    )
    with make_client(max_retries=2) as c:
        resp = c.prices.latest_all()

    assert route.call_count == 2
    assert resp.currency == "USD"


def test_retries_on_transient_network_error(mock_api) -> None:
    route = mock_api.get(P_HEALTH).mock(
        side_effect=[
            httpx.ConnectError("boom"),
            httpx.Response(200, json=load("health.json")),
        ]
    )
    with make_client(max_retries=2) as c:
        resp = c.health()

    assert route.call_count == 2
    assert resp.status == "up"


# --------------------------------------------------------------------------- #
# Keyless client (only health() is usable)                                     #
# --------------------------------------------------------------------------- #


def test_keyless_client_health_ok(mock_api, monkeypatch) -> None:
    """Without a key, construction succeeds and health() works (no auth header)."""
    monkeypatch.delenv("CS2SH_API_KEY", raising=False)
    route = mock_api.get(P_HEALTH).mock(return_value=httpx.Response(200, json=load("health.json")))

    with Client(base_url=BASE_URL) as c:
        resp = c.health()

    assert resp.status == "up"
    assert "authorization" not in route.calls.last.request.headers


def test_keyless_client_authed_call_raises_usage_error(mock_api, monkeypatch) -> None:
    """The first authenticated call on a keyless client raises before any I/O."""
    monkeypatch.delenv("CS2SH_API_KEY", raising=False)
    route = mock_api.get(P_PRICES_LATEST).mock(
        return_value=httpx.Response(200, json=load("latest-prices.json"))
    )

    with Client(base_url=BASE_URL) as c:
        with pytest.raises(UsageError, match="No API key provided"):
            c.prices.latest_all()

    assert not route.called


# --------------------------------------------------------------------------- #
# Request pacing (requests_per_second)                                         #
# --------------------------------------------------------------------------- #


def test_sync_requests_per_second_spaces_sends(mock_api) -> None:
    """With pacing on, the second physical send waits ~1/rps seconds."""
    route = mock_api.get(P_HEALTH).mock(return_value=httpx.Response(200, json=load("health.json")))
    sleeps: list[float] = []

    # interval = 1000 s; sleep is the recorder, so wall time never advances.
    with make_client(requests_per_second=0.001, sleep=sleeps.append) as c:
        c.health()
        c.health()

    assert route.call_count == 2
    assert len(sleeps) == 1  # first send goes straight through
    assert 999.0 < sleeps[0] <= 1000.0


def test_sync_no_pacing_by_default(mock_api) -> None:
    route = mock_api.get(P_HEALTH).mock(return_value=httpx.Response(200, json=load("health.json")))
    sleeps: list[float] = []

    with make_client(sleep=sleeps.append) as c:
        c.health()
        c.health()

    assert route.call_count == 2
    assert sleeps == []


# --------------------------------------------------------------------------- #
# Client lifecycle                                                             #
# --------------------------------------------------------------------------- #


def test_context_manager_closes_owned_http(mock_api) -> None:
    mock_api.get(P_HEALTH).mock(return_value=httpx.Response(200, json=load("health.json")))
    with make_client() as c:
        c.health()
        assert c._http.is_closed is False
    assert c._http.is_closed is True


def test_injected_http_client_is_not_closed(mock_api) -> None:
    mock_api.get(P_HEALTH).mock(return_value=httpx.Response(200, json=load("health.json")))
    injected = httpx.Client()
    c = make_client(http_client=injected)
    try:
        c.health()
        c.close()
        assert injected.is_closed is False
    finally:
        injected.close()
