"""Auto-chunking of >100-item POSTs and response merging.

The server caps an ``items`` array at 100 (after trim+dedupe). The SDK splits a
larger list into <=100-item POSTs and merges the parts: ``items`` maps are
unioned and ``errors[]`` is concatenated in request order; scalar envelope
fields are taken from the first chunk and the per-chunk base body is replicated.
"""

from __future__ import annotations

import json

import httpx
import pytest

from conftest import make_client

P_PRICES_LATEST = "/v1/prices/latest"
P_PRICES_HISTORY = "/v1/prices/history"


def _echo_latest(request: httpx.Request) -> httpx.Response:
    """Return a latest-shaped 200 echoing the chunk's items + one error each."""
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


def _echo_history(request: httpx.Request) -> httpx.Response:
    """Return a history-shaped 200 echoing chunk items and the base body."""
    body = json.loads(request.content)
    items = body["items"]
    return httpx.Response(
        200,
        json={
            "response_time": "t",
            "currency": "USD",
            "start": body.get("start"),
            "end": body.get("end"),
            "interval": body.get("interval"),
            "items": {name: {"market_hash_name": name, "count": 0, "data": []} for name in items},
        },
    )


def _sent_sizes(route) -> list[int]:
    return [len(json.loads(call.request.content)["items"]) for call in route.calls]


def test_250_items_split_into_100_100_50_and_merged(mock_api) -> None:
    route = mock_api.post(P_PRICES_LATEST).mock(side_effect=_echo_latest)
    items = [f"Item {i}" for i in range(250)]

    with make_client() as c:
        resp = c.prices.latest(items)

    assert route.call_count == 3
    assert _sent_sizes(route) == [100, 100, 50]

    # Merged items map covers every requested key (chunks are disjoint).
    assert len(resp.items) == 250
    assert all(name in resp.items for name in items)

    # errors[] concatenated in chunk order: first item of each chunk.
    assert resp.errors is not None
    assert [e.item for e in resp.errors] == ["Item 0", "Item 100", "Item 200"]


@pytest.mark.parametrize(
    ("n", "expected_sizes"),
    [
        (1, [1]),
        (99, [99]),
        (100, [100]),
        (101, [100, 1]),
        (200, [100, 100]),
        (250, [100, 100, 50]),
    ],
)
def test_chunk_size_boundaries(mock_api, n, expected_sizes) -> None:
    route = mock_api.post(P_PRICES_LATEST).mock(side_effect=_echo_latest)
    items = [f"Item {i}" for i in range(n)]

    with make_client() as c:
        c.prices.latest(items)

    assert _sent_sizes(route) == expected_sizes


def test_trim_and_dedupe_before_counting(mock_api) -> None:
    route = mock_api.post(P_PRICES_LATEST).mock(side_effect=_echo_latest)
    raw = [
        "AK-47 | Redline (Field-Tested)",
        "AK-47 | Redline (Field-Tested)",  # exact duplicate
        "  AK-47 | Redline (Field-Tested)  ",  # duplicate after trim
        "",  # empty -> dropped
        "   ",  # whitespace -> dropped
        "AWP | Asiimov (Field-Tested)",
    ]

    with make_client() as c:
        c.prices.latest(raw)

    assert route.call_count == 1
    sent = json.loads(route.calls.last.request.content)["items"]
    assert sent == ["AK-47 | Redline (Field-Tested)", "AWP | Asiimov (Field-Tested)"]


def test_dedupe_collapses_oversized_list_below_cap(mock_api) -> None:
    """120 names that dedupe to 60 must fit in a single <=100-item request."""
    route = mock_api.post(P_PRICES_LATEST).mock(side_effect=_echo_latest)
    uniques = [f"Item {i}" for i in range(60)]
    items = uniques + uniques  # 120 entries, 60 unique

    with make_client() as c:
        resp = c.prices.latest(items)

    assert route.call_count == 1
    assert _sent_sizes(route) == [60]
    assert len(resp.items) == 60


def test_all_whitespace_items_raises_before_any_request(mock_api) -> None:
    """A POST/filtered call whose items normalize to empty raises a TYPED
    client-side error with NO network I/O (S2). A provided empty list behaves
    identically - it never falls back to the GET dump."""
    latest_route = mock_api.post(P_PRICES_LATEST).mock(side_effect=_echo_latest)
    history_route = mock_api.post(P_PRICES_HISTORY).mock(side_effect=_echo_history)

    with make_client() as c:
        with pytest.raises(ValueError, match="at least one non-empty"):
            c.prices.latest([])
        with pytest.raises(ValueError, match="at least one non-empty"):
            c.prices.latest(["   ", "", "\t"])
        with pytest.raises(ValueError, match="at least one non-empty"):
            c.prices.history(["  "], start="2026-01-01")
        with pytest.raises(ValueError, match="at least one non-empty"):
            c.archive.history(["", "   "], start="2026-01-01")

    assert not latest_route.called
    assert not history_route.called


def test_mixed_real_and_empty_drops_empties(mock_api) -> None:
    """Empty/whitespace names are dropped; the real names still go out (S2)."""
    route = mock_api.post(P_PRICES_LATEST).mock(side_effect=_echo_latest)
    with make_client() as c:
        resp = c.prices.latest(["", "AK-47 | Redline (Field-Tested)", "   "])

    assert route.call_count == 1
    sent = json.loads(route.calls.last.request.content)["items"]
    assert sent == ["AK-47 | Redline (Field-Tested)"]
    assert "AK-47 | Redline (Field-Tested)" in resp.items


def test_chunking_replicates_base_body_and_scalar_merge(mock_api) -> None:
    route = mock_api.post(P_PRICES_HISTORY).mock(side_effect=_echo_history)
    items = [f"Item {i}" for i in range(150)]

    with make_client() as c:
        resp = c.prices.history(items, start="2026-01-01", end="2026-01-08", interval="1d")

    assert route.call_count == 2
    # The non-items base body is replicated to every chunk.
    for call in route.calls:
        body = json.loads(call.request.content)
        assert body["start"] == "2026-01-01"
        assert body["end"] == "2026-01-08"
        assert body["interval"] == "1d"

    # Scalar envelope fields survive the merge; items unioned.
    assert resp.interval == "1d"
    assert resp.start == "2026-01-01"
    assert len(resp.items) == 150


def test_bare_string_items_raise_before_request(mock_api) -> None:
    """A single str is a Sequence[str]; iterating it would request each character."""
    route = mock_api.post(P_PRICES_LATEST).mock(side_effect=_echo_latest)
    with make_client() as c:
        with pytest.raises(TypeError, match="not a single str"):
            c.prices.latest("AK-47 | Redline (Field-Tested)")
    assert not route.called


def test_bare_string_sources_raise_before_request(mock_api) -> None:
    """A single str is a Sequence[str]; iterating it would send each character."""
    post = mock_api.post(P_PRICES_LATEST).mock(side_effect=_echo_latest)
    get = mock_api.get(P_PRICES_LATEST)
    with make_client() as c:
        with pytest.raises(TypeError, match="not a single str"):
            c.prices.latest(["AK-47 | Redline (Field-Tested)"], sources="buff")  # type: ignore[arg-type]
        with pytest.raises(TypeError, match="not a single str"):
            c.prices.latest_all(sources="buff")  # type: ignore[arg-type]
    assert not post.called
    assert not get.called
