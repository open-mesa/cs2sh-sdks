"""Smoke test: the public symbols the README and examples use must import.

Guards against export drift: if a public name is renamed or dropped from
``cs2sh`` / ``cs2sh.pandas`` (or the pandas helper module stops importing
cleanly), this fails first. It makes no network calls.
"""

from __future__ import annotations

import cs2sh


def test_top_level_quickstart_symbols_importable() -> None:
    from cs2sh import (
        AsyncClient,
        Client,
        best_ask,
        best_ask_entry,
        best_bid,
        best_bid_entry,
        cost_to_buy,
        depth_within,
        get_variant,
        mid,
        proceeds_to_sell,
        rows_to_csv,
        spread,
        spread_pct,
        to_csv,
        to_rows,
    )

    for obj in (
        Client,
        AsyncClient,
        best_ask,
        best_bid,
        best_ask_entry,
        best_bid_entry,
        get_variant,
        to_rows,
        to_csv,
        rows_to_csv,
        mid,
        spread,
        spread_pct,
        depth_within,
        cost_to_buy,
        proceeds_to_sell,
    ):
        assert callable(obj)


def test_error_and_dataclass_exports_importable() -> None:
    from cs2sh import DepthWithin, LadderFill, PriceEntry, TransportError, UsageError

    for obj in (TransportError, UsageError, PriceEntry, DepthWithin, LadderFill):
        assert isinstance(obj, type)
    assert issubclass(UsageError, ValueError)
    assert not issubclass(UsageError, cs2sh.ApiError)


def test_generated_names_are_exported() -> None:
    for module in (cs2sh.enums, cs2sh.models, cs2sh.params):
        for name in module.__all__:
            assert name in cs2sh.__all__, name
            assert getattr(cs2sh, name) is getattr(module, name)
    assert len(set(cs2sh.__all__)) == len(cs2sh.__all__)


def test_removed_helpers_are_gone() -> None:
    for name in (
        "diff_latest",
        "flatten_latest_prices",
        "history_to_rows",
        "parse_bucket_id",
        "version_display",
        "VERSION_DISPLAY_NAMES",
    ):
        assert not hasattr(cs2sh, name), name
        assert not hasattr(cs2sh.helpers, name), name


def test_pandas_helper_importable() -> None:
    # `cs2sh.pandas` must import cleanly even though only the function needs pandas.
    from cs2sh.pandas import to_dataframe

    assert callable(to_dataframe)
