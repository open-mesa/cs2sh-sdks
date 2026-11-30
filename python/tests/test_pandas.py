"""Optional pandas helper ``to_dataframe``.

The whole module is skipped when pandas is not installed (the base install must
not depend on it). ``to_dataframe`` builds on the same rows table as
``to_rows``, so the frame must line up with the rows: same row count, same
columns in the same order, same cell values, and the table's columns even when
there are no rows.
"""

from __future__ import annotations

import pytest

pd = pytest.importorskip("pandas")

from conftest import load  # noqa: E402
from cs2sh import (  # noqa: E402  (after importorskip by design)
    CSFloatSalesResponse,
    FXResponse,
    HistoryResponse,
    LatestPricesResponse,
    UsageError,
    to_rows,
)
from cs2sh.pandas import to_dataframe  # noqa: E402


@pytest.mark.parametrize(
    ("fixture", "model"),
    [
        ("latest-prices.json", LatestPricesResponse),
        ("history-1d.json", HistoryResponse),
        ("sales-csfloat.json", CSFloatSalesResponse),
    ],
)
def test_frame_matches_rows(fixture, model) -> None:
    resp = model.model_validate(load(fixture))
    rows = to_rows(resp)
    df = to_dataframe(resp)

    assert isinstance(df, pd.DataFrame)
    assert len(df) == len(rows)
    assert list(df.columns) == list(rows[0])
    first = df.iloc[0]
    for column, value in rows[0].items():
        if value is None:
            assert pd.isna(first[column]), column
        else:
            assert first[column] == value, column


def test_timestamps_stay_strings() -> None:
    df = to_dataframe(HistoryResponse.model_validate(load("history-1d.json")))
    assert isinstance(df["bucket"].iloc[0], str)


def test_empty_response_keeps_the_table_columns() -> None:
    resp = LatestPricesResponse.model_validate({"currency": "USD", "items": {}})
    df = to_dataframe(resp)
    assert len(df) == 0
    assert list(df.columns)[:3] == ["market_hash_name", "variant", "name"]
    assert "buff_ask" in df.columns


def test_unsupported_response_raises_usage_error() -> None:
    with pytest.raises(UsageError):
        to_dataframe(FXResponse.model_validate(load("fx.json")))
