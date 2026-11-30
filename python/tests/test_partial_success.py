"""Partial-success semantics.

A ``200`` carrying a non-empty ``errors[]`` is NOT a failure: the response is
returned with its ``items`` and ``errors`` both populated. Only the terminal
cases raise:

* all-invalid -> ``400 validation_error`` whose ``details.errors`` lists the
  per-item failures; and
* all-missing -> ``404 not_found``.
"""

from __future__ import annotations

import httpx
import pytest

from conftest import load
from cs2sh import NotFoundError, ValidationError

AWP = "AWP | Asiimov (Field-Tested)"
P_PRICES_LATEST = "/v1/prices/latest"


def test_200_with_errors_is_not_raised(mock_api, client) -> None:
    item_blob = load("latest-prices.json")["items"][AWP]
    mock_api.post(P_PRICES_LATEST).mock(
        return_value=httpx.Response(
            200,
            json={
                "response_time": "t",
                "currency": "USD",
                "items": {AWP: item_blob},
                "errors": [
                    {
                        "item": "Totally Fake Item",
                        "code": "unknown_item",
                        "message": "item not found in item mapping",
                    },
                    {
                        "item": "Real But Missing",
                        "code": "not_in_cache",
                        "message": "item exists but not in latest cache; try /history",
                    },
                ],
            },
        )
    )

    resp = client.prices.latest([AWP, "Totally Fake Item", "Real But Missing"])

    # The good item came back...
    assert AWP in resp.items
    assert resp.items[AWP].buff is not None
    # ...alongside the per-item errors, in request order, no exception raised.
    assert resp.errors is not None
    assert len(resp.errors) == 2
    assert resp.errors[0].item == "Totally Fake Item"
    assert resp.errors[0].code == "unknown_item"
    assert resp.errors[1].code == "not_in_cache"


def test_no_errors_key_yields_none_or_empty(mock_api, client) -> None:
    item_blob = load("latest-prices.json")["items"][AWP]
    mock_api.post(P_PRICES_LATEST).mock(
        return_value=httpx.Response(
            200,
            json={"response_time": "t", "currency": "USD", "items": {AWP: item_blob}},
        )
    )
    resp = client.prices.latest([AWP])
    assert AWP in resp.items
    assert not resp.errors  # None or empty list, never raises


def test_all_invalid_raises_400_with_details_errors(mock_api, client) -> None:
    mock_api.post(P_PRICES_LATEST).mock(
        return_value=httpx.Response(
            400,
            json={
                "error": "validation_error",
                "message": "all requested items are invalid",
                "details": {
                    "errors": [
                        {
                            "item": "",
                            "code": "invalid_format",
                            "message": "item name cannot be empty",
                        },
                        {
                            "item": "Nope",
                            "code": "unknown_item",
                            "message": "item not found in item mapping",
                        },
                    ]
                },
            },
        )
    )

    with pytest.raises(ValidationError) as ei:
        client.prices.latest(["bad-one", "Nope"])

    err = ei.value
    assert err.status == 400
    assert err.message == "all requested items are invalid"
    assert err.details is not None
    detail_errors = err.details["errors"]
    assert [d["code"] for d in detail_errors] == ["invalid_format", "unknown_item"]


def test_all_missing_raises_404(mock_api, client) -> None:
    mock_api.post(P_PRICES_LATEST).mock(
        return_value=httpx.Response(
            404,
            json={
                "error": "not_found",
                "message": "no requested items found in latest cache; try /history",
            },
        )
    )

    with pytest.raises(NotFoundError) as ei:
        client.prices.latest(["Real But Missing"])
    assert ei.value.status == 404
    assert "latest cache" in ei.value.message
