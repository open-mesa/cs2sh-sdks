#!/usr/bin/env python3
from __future__ import annotations

import os
from typing import Union

from cs2sh import Client, Item, Source, Variant, best_ask, best_bid

ITEM = "AK-47 | Redline (Field-Tested)"
COMPARE_SOURCES: tuple[Source, ...] = ("csfloat", "youpin", "buff", "csmoney", "lisskins")
PriceCarrier = Union[Item, Variant]  # runtime alias: `|` needs Python 3.10


def _best_ask_from(item: PriceCarrier) -> float | None:
    prices = [price for src in COMPARE_SOURCES if (price := best_ask(item, src)) is not None]
    return min(prices) if prices else None


def _best_bid_from(item: PriceCarrier) -> float | None:
    prices = [price for src in COMPARE_SOURCES if (price := best_bid(item, src)) is not None]
    return max(prices) if prices else None


def main() -> None:
    if not os.environ.get("CS2SH_API_KEY"):
        print("set CS2SH_API_KEY to run this example")
        return
    with Client() as client:  # api_key is read from CS2SH_API_KEY when omitted
        resp = client.prices.latest([ITEM])
        item = resp.items.get(ITEM)
        if item is None:
            print(f"no latest data for {ITEM!r}")
            return
        print(item.market_hash_name)
        print(f"  best_ask = {_best_ask_from(item)}")
        print(f"  best_bid = {_best_bid_from(item)}")
        for src in COMPARE_SOURCES:
            print(f"  {src:<9} ask = {best_ask(item, src)}")


if __name__ == "__main__":
    main()
