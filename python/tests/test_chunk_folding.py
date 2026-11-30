"""Chunk error-folding: a failing chunk must not discard sibling chunks' data.

Regression coverage for the chunk data-loss guards. Before the fix,
auto-chunking a >100-item POST raised (and threw away the good chunks' items) if
ANY chunk came back all-invalid (400) or all-missing (404). Now those two cases
are *foldable*: their per-item errors are merged into ``errors[]`` while the
surviving chunks' items are still returned. Every other error stays fatal.

The invariant: with a single chunk (<=100 items) an all-invalid 400 / all-missing
404 STILL raises (zero chunks succeeded) - only the mixed multi-chunk case
changed from "raise + lose data" to "merge".
"""

from __future__ import annotations

import json

import httpx
import pytest

from conftest import envelope, make_client
from cs2sh import (
    LatestPricesResponse,
    NotFoundError,
    PermissionDeniedError,
    TransportError,
    ValidationError,
)

P_PRICES_LATEST = "/v1/prices/latest"


def _items_of(request: httpx.Request) -> list[str]:
    return list(json.loads(request.content)["items"])


def _ok_chunk(items: list[str], *, errors: list[dict] | None = None) -> httpx.Response:
    """A 200 latest-shaped response echoing ``items`` (+ optional partial errors)."""
    body: dict = {
        "response_time": "t",
        "currency": "USD",
        "items": {name: {"market_hash_name": name} for name in items},
    }
    if errors is not None:
        body["errors"] = errors
    return httpx.Response(200, json=body)


def _all_invalid_400(items: list[str], *, with_details: bool = True) -> httpx.Response:
    body: dict = {"error": "validation_error", "message": "all requested items are invalid"}
    if with_details:
        body["details"] = {
            "errors": [
                {"item": name, "code": "unknown_item", "message": "item not found in item mapping"}
                for name in items
            ]
        }
    return httpx.Response(400, json=body)


def _all_missing_404(items: list[str], *, with_details: bool = True) -> httpx.Response:
    body: dict = {
        "error": "not_found",
        "message": "no requested items found in latest cache; try /history",
    }
    if with_details:
        body["details"] = {
            "errors": [
                {
                    "item": name,
                    "code": "not_in_cache",
                    "message": "item exists but not in latest cache; try /history",
                }
                for name in items
            ]
        }
    return httpx.Response(404, json=body)


def _make_150() -> list[str]:
    """150 names => chunk 1 = Item 0..99, chunk 2 = Item 100..149."""
    return [f"Item {i}" for i in range(150)]


def _is_chunk1(items: list[str]) -> bool:
    return "Item 0" in items


# --------------------------------------------------------------------------- #
# (a) chunk 2 all-invalid 400 -> merge chunk 1 items + chunk 2 item-errors     #
# --------------------------------------------------------------------------- #


def test_a_chunk2_all_invalid_400_folds_not_raises(mock_api) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        items = _items_of(request)
        return _ok_chunk(items) if _is_chunk1(items) else _all_invalid_400(items)

    route = mock_api.post(P_PRICES_LATEST).mock(side_effect=handler)
    items = _make_150()

    with make_client() as c:
        resp = c.prices.latest(items)  # must NOT raise

    assert route.call_count == 2
    # Chunk 1's 100 good items survived.
    assert len(resp.items) == 100
    assert all(f"Item {i}" in resp.items for i in range(100))
    # Chunk 2's 50 invalid items became folded per-item errors.
    assert resp.errors is not None
    assert len(resp.errors) == 50
    assert {e.item for e in resp.errors} == {f"Item {i}" for i in range(100, 150)}
    assert all(e.code == "unknown_item" for e in resp.errors)


# --------------------------------------------------------------------------- #
# (b) chunk 2 all-missing 404 -> merge chunk 1 items + chunk 2 item-errors     #
# --------------------------------------------------------------------------- #


def test_b_chunk2_all_missing_404_folds_not_raises(mock_api) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        items = _items_of(request)
        return _ok_chunk(items) if _is_chunk1(items) else _all_missing_404(items)

    route = mock_api.post(P_PRICES_LATEST).mock(side_effect=handler)

    with make_client() as c:
        resp = c.prices.latest(_make_150())

    assert route.call_count == 2
    assert len(resp.items) == 100
    assert resp.errors is not None
    assert len(resp.errors) == 50
    assert all(e.code == "not_in_cache" for e in resp.errors)
    assert {e.item for e in resp.errors} == {f"Item {i}" for i in range(100, 150)}


def test_b_all_missing_404_without_details_synthesizes_missing_code(mock_api) -> None:
    """A foldable 404 lacking details.errors synthesizes one ItemError per item
    using the endpoint's missing code (latest -> not_in_cache)."""

    def handler(request: httpx.Request) -> httpx.Response:
        items = _items_of(request)
        if _is_chunk1(items):
            return _ok_chunk(items)
        return _all_missing_404(items, with_details=False)

    mock_api.post(P_PRICES_LATEST).mock(side_effect=handler)

    with make_client() as c:
        resp = c.prices.latest(_make_150())

    assert len(resp.items) == 100
    assert resp.errors is not None
    assert len(resp.errors) == 50  # synthesized, one per chunk-2 item
    assert all(e.code == "not_in_cache" for e in resp.errors)
    assert all(e.message.startswith("no requested items found") for e in resp.errors)
    assert {e.item for e in resp.errors} == {f"Item {i}" for i in range(100, 150)}


# --------------------------------------------------------------------------- #
# (c) chunk 2 -> 403 (non-foldable) -> raises                                  #
# --------------------------------------------------------------------------- #


def test_c_chunk2_403_is_non_foldable_and_raises(mock_api) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        items = _items_of(request)
        if _is_chunk1(items):
            return _ok_chunk(items)
        return httpx.Response(
            403,
            json={"error": "forbidden", "message": "outside your plan"},
        )

    mock_api.post(P_PRICES_LATEST).mock(side_effect=handler)

    with make_client() as c:
        with pytest.raises(PermissionDeniedError):
            c.prices.latest(_make_150())


def test_c_non_all_invalid_400_is_non_foldable_and_raises(mock_api) -> None:
    """A 400 that is NOT 'all requested items are invalid' (e.g. bad interval)
    is fatal even when a sibling chunk succeeded."""

    def handler(request: httpx.Request) -> httpx.Response:
        items = _items_of(request)
        if _is_chunk1(items):
            return _ok_chunk(items)
        return httpx.Response(
            400,
            json={"error": "validation_error", "message": "interval must be one of 5m,30m,1h,1d"},
        )

    mock_api.post(P_PRICES_LATEST).mock(side_effect=handler)

    with make_client() as c:
        with pytest.raises(ValidationError) as ei:
            c.prices.latest(_make_150())
    assert "interval" in ei.value.message


def test_c_non_foldable_error_carries_partial_after_success(mock_api) -> None:
    """A non-foldable mid-batch error attaches the merged partial response
    (chunk 1's items) to the raised error as ``.partial``."""

    def handler(request: httpx.Request) -> httpx.Response:
        items = _items_of(request)
        if _is_chunk1(items):
            return _ok_chunk(
                items,
                errors=[{"item": "Item 5", "code": "not_in_cache", "message": "partial"}],
            )
        return httpx.Response(403, json={"error": "forbidden", "message": "outside your plan"})

    mock_api.post(P_PRICES_LATEST).mock(side_effect=handler)

    with make_client() as c:
        with pytest.raises(PermissionDeniedError) as ei:
            c.prices.latest(_make_150())

    partial = ei.value.partial
    assert isinstance(partial, LatestPricesResponse)
    assert len(partial.items) == 100
    assert all(f"Item {i}" in partial.items for i in range(100))
    # The successful chunk's own partial errors are folded in too.
    assert partial.errors is not None
    assert [e.item for e in partial.errors] == ["Item 5"]


def test_c_partial_is_none_without_prior_success(mock_api) -> None:
    """A non-foldable error on the FIRST chunk leaves ``.partial`` as None."""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, json={"error": "forbidden", "message": "outside your plan"})

    route = mock_api.post(P_PRICES_LATEST).mock(side_effect=handler)

    with make_client() as c:
        with pytest.raises(PermissionDeniedError) as ei:
            c.prices.latest(_make_150())

    assert ei.value.partial is None
    assert route.call_count == 1  # sequential: chunk 2 never issued


# --------------------------------------------------------------------------- #
# (d) single all-invalid chunk still raises (zero chunks succeeded)            #
# --------------------------------------------------------------------------- #


def test_d_single_chunk_all_invalid_still_raises(mock_api) -> None:
    items = [f"Item {i}" for i in range(50)]  # one chunk
    route = mock_api.post(P_PRICES_LATEST).mock(
        side_effect=lambda req: _all_invalid_400(_items_of(req))
    )

    with make_client() as c:
        with pytest.raises(ValidationError):
            c.prices.latest(items)
    assert route.call_count == 1


def test_d_all_chunks_fail_raises_first_chunk_error(mock_api) -> None:
    """When every chunk is foldable-failed, the FIRST chunk's error is raised."""

    def handler(request: httpx.Request) -> httpx.Response:
        items = _items_of(request)
        # chunk 1 -> 404, chunk 2 -> 400; first error (404) must surface.
        return _all_missing_404(items) if _is_chunk1(items) else _all_invalid_400(items)

    mock_api.post(P_PRICES_LATEST).mock(side_effect=handler)

    with make_client() as c:
        with pytest.raises(NotFoundError):
            c.prices.latest(_make_150())


# --------------------------------------------------------------------------- #
# (e) merged errors[] preserves request order across success + folded chunks  #
# --------------------------------------------------------------------------- #


def test_e_merged_errors_preserve_request_order(mock_api) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        items = _items_of(request)
        if _is_chunk1(items):
            # success chunk carrying its own partial error first.
            return _ok_chunk(
                items,
                errors=[{"item": "Item 5", "code": "not_in_cache", "message": "partial"}],
            )
        # foldable chunk with two ordered detail errors.
        return httpx.Response(
            400,
            json={
                "error": "validation_error",
                "message": "all requested items are invalid",
                "details": {
                    "errors": [
                        {"item": "Item 100", "code": "unknown_item", "message": "x"},
                        {"item": "Item 149", "code": "invalid_format", "message": "y"},
                    ]
                },
            },
        )

    mock_api.post(P_PRICES_LATEST).mock(side_effect=handler)

    with make_client() as c:
        resp = c.prices.latest(_make_150())

    assert resp.errors is not None
    # success-chunk error first, then the folded chunk-2 errors, in order.
    assert [e.item for e in resp.errors] == ["Item 5", "Item 100", "Item 149"]
    assert len(resp.items) == 100


# --------------------------------------------------------------------------- #
# (f) the all-invalid fallback matches the server's full message              #
# --------------------------------------------------------------------------- #


def test_f_all_invalid_400_without_details_folds_on_wire_message(mock_api) -> None:
    """The server appends guidance after "all requested items are invalid"; a
    400 carrying that message but no details.errors still folds."""
    wire_message = (
        "all requested items are invalid. Names must match market_hash_name exactly "
        "(see GET /v1/schema). Per-item reasons are in details.errors."
    )

    def handler(request: httpx.Request) -> httpx.Response:
        items = _items_of(request)
        if _is_chunk1(items):
            return _ok_chunk(items)
        return httpx.Response(400, json={"error": "validation_error", "message": wire_message})

    mock_api.post(P_PRICES_LATEST).mock(side_effect=handler)

    with make_client() as c:
        resp = c.prices.latest(_make_150())

    assert len(resp.items) == 100
    assert resp.errors is not None
    assert len(resp.errors) == 50
    assert {e.code for e in resp.errors} == {"invalid_format"}


# --------------------------------------------------------------------------- #
# (g) a variant request comes back under its base key; chunks must not clobber #
# --------------------------------------------------------------------------- #

M9 = "★ M9 Bayonet | Doppler (Factory New)"
M9_P1 = f"{M9} | Phase 1"
M9_P2 = f"{M9} | Phase 2"
P_ARCHIVE_BUFF = "/v1/archive/buff"


def _variant(display: str, price: float) -> dict:
    return {
        "market_hash_name": M9,
        "name": f"{M9} | {display}",
        "display_name": display,
        "version": display.lower().replace(" ", ""),
        "count": 1,
        "data": [{"time": "2026-11-20T00:00:00Z", "sale_price": price, "total_supply": 9}],
    }


def _archive_handler(request: httpx.Request) -> httpx.Response:
    """Mimics the server: a base request returns the full entry with every
    phase; a phase request returns the base key with an empty base and only
    that phase."""
    entries: dict = {}
    for name in _items_of(request):
        if name == M9:
            entries[M9] = {
                "market_hash_name": M9,
                "count": 1,
                "data": [{"time": "2026-11-20T00:00:00Z", "sale_price": 700.0, "total_supply": 1}],
                "variants": {
                    "Phase 1": _variant("Phase 1", 690.0),
                    "Phase 2": _variant("Phase 2", 900.0),
                },
            }
        elif name in (M9_P1, M9_P2):
            display = name.rsplit(" | ", 1)[1]
            carrier = entries.setdefault(
                M9, {"market_hash_name": M9, "count": 0, "data": [], "variants": {}}
            )
            carrier["variants"][display] = _variant(display, 1.0 if display == "Phase 2" else 2.0)
        else:
            entries[name] = {"market_hash_name": name, "count": 0, "data": []}
    return httpx.Response(200, json=envelope(items=entries))


def _filler(start: int, count: int) -> list[str]:
    return [f"Item {i}" for i in range(start, start + count)]


@pytest.mark.parametrize(
    ("chunk1_name", "chunk2_name", "phase2_price"),
    [(M9, M9_P2, 900.0), (M9_P2, M9, 1.0)],
    ids=["base-first", "phase-first"],
)
def test_g_base_and_phase_in_different_chunks_keep_base_data(
    mock_api, chunk1_name, chunk2_name, phase2_price
) -> None:
    """R10: the real base series survives whichever chunk carries it, variants
    are unioned, and on a shared variant key the earlier chunk's entry wins."""
    mock_api.post(P_ARCHIVE_BUFF).mock(side_effect=_archive_handler)
    items = [*_filler(0, 99), chunk1_name, *_filler(100, 50), chunk2_name]

    with make_client() as c:
        resp = c.archive.buff(items)

    m9 = resp.items[M9]
    assert m9.count == 1
    assert [p.sale_price for p in m9.data] == [700.0]
    assert m9.variants is not None
    assert set(m9.variants) == {"Phase 1", "Phase 2"}
    assert m9.variants["Phase 2"].data[0].sale_price == phase2_price
    assert len(resp.items) == 150  # 149 fillers + M9


def test_g_two_phases_in_different_chunks_are_both_kept(mock_api) -> None:
    mock_api.post(P_ARCHIVE_BUFF).mock(side_effect=_archive_handler)
    items = [*_filler(0, 99), M9_P1, *_filler(100, 50), M9_P2]

    with make_client() as c:
        resp = c.archive.buff(items)

    m9 = resp.items[M9]
    assert m9.count == 0
    assert m9.variants is not None
    assert set(m9.variants) == {"Phase 1", "Phase 2"}


def test_a_chunk_that_does_not_fit_the_model_stops_the_loop(mock_api) -> None:
    """R12: a 2xx chunk whose body fails the model is that chunk's failure.

    Later chunks are not sent, and the earlier chunks survive as the partial.
    """
    items = [f"Item {i:03d}" for i in range(250)]
    sent: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        chunk = _items_of(request)
        sent.append(len(chunk))
        if len(sent) == 2:
            bad = {chunk[0]: {"market_hash_name": 5}}
            body = {"response_time": "t", "currency": "USD", "items": bad}
            return httpx.Response(200, json=body)
        return _ok_chunk(chunk)

    mock_api.post(P_PRICES_LATEST).mock(side_effect=handler)
    with make_client(max_retries=0) as c:
        with pytest.raises(TransportError) as info:
            c.prices.latest(items)
    assert sent == [100, 100]
    partial = info.value.partial
    assert isinstance(partial, LatestPricesResponse)
    assert sorted(partial.items) == items[:100]
