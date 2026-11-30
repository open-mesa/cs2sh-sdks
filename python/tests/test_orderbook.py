"""Order-book math helpers against steam-latest.json.

Hand-computed expectations for AWP | Asiimov (Field-Tested):
top = { ask: 172.84, bid: 164.91 } -> mid 168.875, spread 7.93,
spread_pct 7.93 / 168.875 * 100 ~= 4.69578. Ask ladder head is
(172.84 x2, 176 x1, ...) -> cost_to_buy(3) = 2*172.84 + 176 = 521.68; bid
ladder head is (164.91 x2, 164.88 x2, 164.65 x2, ...) -> proceeds_to_sell(5)
= 2*164.91 + 2*164.88 + 164.65 = 824.23. Within 0.1% of best:
asks <= 173.01284 -> 2 units, bids >= 164.74509 -> 4 units.
"""

from __future__ import annotations

import pytest

from conftest import load
from cs2sh import (
    DepthWithin,
    LadderFill,
    SteamOrderbookDepth,
    SteamOrderbookItem,
    SteamOrderbookLatestResponse,
    SteamOrderbookTop,
    cost_to_buy,
    depth_within,
    mid,
    proceeds_to_sell,
    spread,
    spread_pct,
)

AWP = "AWP | Asiimov (Field-Tested)"


def _awp() -> SteamOrderbookItem:
    resp = SteamOrderbookLatestResponse.model_validate(load("steam-latest.json"))
    return resp.items[AWP]


def test_mid_spread_and_pct_from_fixture() -> None:
    top = _awp().top
    assert top is not None
    assert mid(top) == 168.875
    assert spread(top) == pytest.approx(7.93)
    assert spread_pct(top) == pytest.approx(4.69578, abs=1e-4)


def test_missing_side_returns_none() -> None:
    # The spec requires both sides; the helpers still guard a hand-built top.
    ask_only = SteamOrderbookTop.model_construct(ask=10.0, ask_volume=1, bid=None, bid_volume=None)
    assert mid(ask_only) is None
    assert spread(ask_only) is None
    assert spread_pct(ask_only) is None

    bid_only = SteamOrderbookTop.model_construct(ask=None, ask_volume=None, bid=10.0, bid_volume=1)
    assert mid(bid_only) is None
    assert spread(bid_only) is None
    assert spread_pct(bid_only) is None


def test_spread_pct_none_when_mid_is_zero() -> None:
    top = SteamOrderbookTop.model_validate(
        {"ask": 1.0, "ask_volume": 1, "bid": -1.0, "bid_volume": 1}
    )
    assert mid(top) == 0
    assert spread_pct(top) is None


def test_cost_to_buy_walks_ask_ladder() -> None:
    depth = _awp().depth
    assert depth is not None
    fill = cost_to_buy(depth, 3)
    assert fill.filled == 3
    assert fill.total == pytest.approx(521.68)
    assert fill.avg_price == pytest.approx(173.89333, abs=1e-4)


def test_proceeds_to_sell_walks_bid_ladder() -> None:
    depth = _awp().depth
    assert depth is not None
    fill = proceeds_to_sell(depth, 5)
    assert fill.filled == 5
    assert fill.total == pytest.approx(824.23)
    assert fill.avg_price == pytest.approx(164.846, abs=1e-3)


def test_depth_within_fraction_band() -> None:
    depth = _awp().depth
    assert depth is not None
    assert depth_within(depth, 0.001) == DepthWithin(asks=2, bids=4)


def _depth(asks: dict, bids: dict) -> SteamOrderbookDepth:
    return SteamOrderbookDepth.model_validate(
        {
            "ask_levels": len(asks["prices"]),
            "bid_levels": len(bids["prices"]),
            "asks": asks,
            "bids": bids,
        }
    )


def test_partial_fill_when_book_exhausts() -> None:
    depth = _depth({"prices": [1.0, 2.0], "volumes": [1, 1]}, {"prices": [], "volumes": []})
    fill = cost_to_buy(depth, 5)
    assert fill == LadderFill(total=3.0, filled=2, avg_price=1.5)


def test_zero_qty_and_empty_book() -> None:
    depth = _depth({"prices": [1.0], "volumes": [3]}, {"prices": [], "volumes": []})
    assert cost_to_buy(depth, 0) == LadderFill(total=0.0, filled=0, avg_price=None)
    assert cost_to_buy(depth, -2) == LadderFill(total=0.0, filled=0, avg_price=None)
    # Empty bid side: nothing to sell into.
    assert proceeds_to_sell(depth, 3) == LadderFill(total=0.0, filled=0, avg_price=None)
    assert depth_within(depth, 0.05).bids == 0


def test_misaligned_columnar_arrays_are_guarded() -> None:
    # volumes shorter than prices: the walk only uses aligned pairs.
    depth = _depth({"prices": [1.0, 2.0, 3.0], "volumes": [1]}, {"prices": [], "volumes": []})
    fill = cost_to_buy(depth, 5)
    assert fill == LadderFill(total=1.0, filled=1, avg_price=1.0)
    assert depth_within(depth, 10.0).asks == 1
