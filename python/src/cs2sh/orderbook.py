"""Order-book math over the Steam orderbook models.

Pure helpers over :class:`~cs2sh.models.SteamOrderbookTop` and
:class:`~cs2sh.models.SteamOrderbookDepth`, so they work on both latest items
and history points. Results are in the response's ``currency``.
"""

from __future__ import annotations

from dataclasses import dataclass
from math import floor
from typing import Optional

from .models import SteamOrderbookDepth, SteamOrderbookDepthSide, SteamOrderbookTop

__all__ = [
    "DepthWithin",
    "LadderFill",
    "mid",
    "spread",
    "spread_pct",
    "depth_within",
    "cost_to_buy",
    "proceeds_to_sell",
]


def mid(top: SteamOrderbookTop) -> Optional[float]:
    """Midpoint ``(ask + bid) / 2``; ``None`` when either side is missing."""
    if top.ask is None or top.bid is None:
        return None
    return (top.ask + top.bid) / 2


def spread(top: SteamOrderbookTop) -> Optional[float]:
    """Bid/ask spread ``ask - bid``; ``None`` when either side is missing."""
    if top.ask is None or top.bid is None:
        return None
    return top.ask - top.bid


def spread_pct(top: SteamOrderbookTop) -> Optional[float]:
    """Spread as a percentage of the midpoint (``spread / mid * 100``).

    ``None`` when either side is missing or the midpoint is 0.
    """
    midpoint = mid(top)
    gap = spread(top)
    if midpoint is None or gap is None or midpoint == 0:
        return None
    return gap / midpoint * 100


@dataclass
class DepthWithin:
    """Per-side level-quantity sums within a band around the best price."""

    asks: int
    bids: int


def depth_within(depth: SteamOrderbookDepth, pct: float) -> DepthWithin:
    """Sum level quantities within ``pct`` of each side's best price.

    ``pct`` is a FRACTION (``0.05`` = 5%): asks at ``<= best_ask * (1 + pct)``
    and bids at ``>= best_bid * (1 - pct)`` are counted. An empty side sums
    to 0.
    """
    asks = 0
    if depth.asks.prices:
        limit = depth.asks.prices[0] * (1 + pct)
        for price, volume in zip(depth.asks.prices, depth.asks.volumes):
            if price <= limit:
                asks += volume
    bids = 0
    if depth.bids.prices:
        limit = depth.bids.prices[0] * (1 - pct)
        for price, volume in zip(depth.bids.prices, depth.bids.volumes):
            if price >= limit:
                bids += volume
    return DepthWithin(asks=asks, bids=bids)


@dataclass
class LadderFill:
    """Result of a ladder walk: total cash, units filled, and VWAP.

    ``filled < qty`` when the book exhausted before the requested quantity;
    ``avg_price`` is ``None`` when ``filled`` is 0.
    """

    total: float
    filled: int
    avg_price: Optional[float]


def _walk(side: SteamOrderbookDepthSide, qty: int) -> LadderFill:
    want = int(floor(max(qty, 0)))
    total = 0.0
    filled = 0
    for price, volume in zip(side.prices, side.volumes):
        if filled >= want:
            break
        take = min(volume, want - filled)
        if take <= 0:
            continue
        total += take * price
        filled += take
    avg_price = total / filled if filled else None
    return LadderFill(total=total, filled=filled, avg_price=avg_price)


def cost_to_buy(depth: SteamOrderbookDepth, qty: int) -> LadderFill:
    """Walk the ask ladder (ascending) buying ``qty`` units.

    Partial fill when the book exhausts; ``qty <= 0`` yields a zero fill.
    """
    return _walk(depth.asks, qty)


def proceeds_to_sell(depth: SteamOrderbookDepth, qty: int) -> LadderFill:
    """Walk the bid ladder (descending) selling ``qty`` units.

    Partial fill when the book exhausts; ``qty <= 0`` yields a zero fill.
    """
    return _walk(depth.bids, qty)
