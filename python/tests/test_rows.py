"""``to_rows``, ``to_csv`` and ``rows_to_csv`` (rules R29-R31).

The conformance ``rows-*`` cases pin whole CSV lines against real fixtures.
These tests cover the Python surface around them: every row holds every
column of the IR rows table in order, the walk's edge cases (sorting, empty
collections, unknown fields), the cell rules, and the explicit-columns writer.
Expected columns come from ``spec/ir.json``, not from the SDK, so a generated
table that drifts from the IR fails.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from conftest import load
from cs2sh import (
    BuffMarketHistoryResponse,
    CSFloatSalesResponse,
    FXResponse,
    HealthResponse,
    HistoryResponse,
    LatestPricesResponse,
    UsageError,
    YoupinSalesResponse,
    _spec,
    rows_to_csv,
    to_csv,
    to_rows,
)

IR: dict[str, Any] = json.loads(
    (Path(__file__).resolve().parents[2] / "spec" / "ir.json").read_text(encoding="utf-8")
)


def ir_columns(type_name: str) -> list[str]:
    return [column["name"] for column in IR["rows"][type_name]["columns"]]


def latest(items: dict[str, Any], **top: Any) -> LatestPricesResponse:
    body = {"response_time": "2026-11-30T12:00:00Z", "currency": "USD", "items": items, **top}
    return LatestPricesResponse.model_validate(body)


# --------------------------------------------------------------------------- #
# The table                                                                    #
# --------------------------------------------------------------------------- #


def test_generated_table_matches_the_ir() -> None:
    assert sorted(model.__name__ for model in _spec.ROWS) == sorted(IR["rows"])
    for model, table in _spec.ROWS.items():
        assert [column.name for column in table.columns] == ir_columns(model.__name__)


@pytest.mark.parametrize(
    ("fixture", "model"),
    [
        ("latest-prices.json", LatestPricesResponse),
        ("history-1d.json", HistoryResponse),
        ("sales-csfloat.json", CSFloatSalesResponse),
        ("sales-youpin.json", YoupinSalesResponse),
    ],
)
def test_every_row_has_every_column_in_order(fixture: str, model: Any) -> None:
    rows = to_rows(model.model_validate(load(fixture)))
    assert rows
    columns = ir_columns(model.__name__)
    assert all(list(row) == columns for row in rows)


def test_to_csv_matches_rows_to_csv_of_to_rows() -> None:
    resp = HistoryResponse.model_validate(load("history-1d.json"))
    assert to_csv(resp) == rows_to_csv(ir_columns("HistoryResponse"), to_rows(resp))


# --------------------------------------------------------------------------- #
# The walk                                                                     #
# --------------------------------------------------------------------------- #


def test_items_and_variants_sort_by_code_point() -> None:
    entry = {"buff": {"ask": 1.0}, "variants": {"b": {"version": "b"}, "B": {"version": "B"}}}
    resp = latest({"★ Knife": {}, "Zeta": {}, "alpha": entry, "AK": {}})
    keys = [(row["market_hash_name"], row["variant"]) for row in to_rows(resp)]
    assert keys == [
        ("AK", ""),
        ("Zeta", ""),
        ("alpha", ""),
        ("alpha", "B"),
        ("alpha", "b"),
        ("★ Knife", ""),
    ]


def test_unknown_wire_fields_never_become_columns() -> None:
    resp = latest({"AK": {"brand_new": 1, "buff": {"ask": 2.5, "new_price": 9}}}, extra=True)
    (row,) = to_rows(resp)
    assert list(row) == ir_columns("LatestPricesResponse")
    assert row["buff_ask"] == 2.5


def test_empty_first_level_gives_no_rows_and_deeper_gives_a_null_row() -> None:
    body = {
        "response_time": "2026-11-30T12:00:00Z",
        "currency": "USD",
        "start": "2026-11-28T00:00:00Z",
        "end": "2026-11-29T00:00:00Z",
        "interval": "1d",
        "items": {
            "A": {"buckets": []},
            "B": {"buckets": [{"bucket_id": "base", "bucket_type": "base", "data": []}]},
        },
    }
    rows = to_rows(BuffMarketHistoryResponse.model_validate(body))
    assert len(rows) == 1
    (row,) = rows
    assert (row["market_hash_name"], row["bucket_id"]) == ("B", "base")
    assert row["bucket"] is None and row["close_ask"] is None


def test_no_rows_still_writes_the_header() -> None:
    resp = latest({})
    assert to_rows(resp) == []
    header = ",".join(ir_columns("LatestPricesResponse"))
    assert to_csv(resp) == header + "\r\n"


@pytest.mark.parametrize(
    ("fixture", "model"), [("fx.json", FXResponse), ("health.json", HealthResponse)]
)
def test_unsupported_response_is_a_usage_error(fixture: str, model: Any) -> None:
    resp = model.model_validate(load(fixture))
    for flatten in (to_rows, to_csv):
        with pytest.raises(UsageError, match=model.__name__):
            flatten(resp)


def test_a_mapping_is_not_a_response() -> None:
    with pytest.raises(UsageError):
        to_rows(load("latest-prices.json"))
    with pytest.raises(ValueError):  # UsageError is a ValueError
        to_rows(load("latest-prices.json"))


# --------------------------------------------------------------------------- #
# Cells (R31)                                                                  #
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("value", "text"),
    [
        (None, ""),
        (True, "true"),
        (False, "false"),
        (0, "0"),
        (1057744043233132544, "1057744043233132544"),
        (142.0, "142"),
        (-0.0, "0"),
        (1e-7, "0.0000001"),
        (1e21, "1000000000000000000000"),
        (0.1 + 0.2, "0.30000000000000004"),
        (-12.5, "-12.5"),
        ("plain", "plain"),
        ("a,b", '"a,b"'),
        ('say "hi"', '"say ""hi"""'),
        ("line\nbreak", '"line\nbreak"'),
        ("cr\rhere", '"cr\rhere"'),
    ],
)
def test_cell_text(value: Any, text: str) -> None:
    assert rows_to_csv(["v"], [{"v": value}]) == f"v\r\n{text}\r\n"


def test_a_non_scalar_cell_is_a_type_error() -> None:
    with pytest.raises(TypeError, match="scalar"):
        rows_to_csv(["v"], [{"v": [1, 2]}])


# --------------------------------------------------------------------------- #
# rows_to_csv: explicit columns                                                #
# --------------------------------------------------------------------------- #


def test_rows_to_csv_uses_the_given_columns_only() -> None:
    rows = [{"a": 1, "b": 2, "ignored": 9}, {"b": 4}]
    assert rows_to_csv(["b", "a"], rows) == "b,a\r\n2,1\r\n4,\r\n"


def test_rows_to_csv_of_no_rows_is_the_header() -> None:
    assert rows_to_csv(["a", "b,c"], []) == 'a,"b,c"\r\n'
