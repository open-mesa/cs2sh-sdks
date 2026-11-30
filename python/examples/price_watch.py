#!/usr/bin/env python3
from __future__ import annotations

import os
import time
from typing import Union

from _runtime import watch_iterations

from cs2sh import (
    Client,
    Item,
    LatestPricesResponse,
    PriceEntry,
    Source,
    Variant,
    best_ask_entry,
)

WATCHLIST = [
    "AK-47 | Redline (Field-Tested)",
    "AWP | Asiimov (Field-Tested)",
    "M4A1-S | Hyper Beast (Field-Tested)",
    "USP-S | Kill Confirmed (Minimal Wear)",
]
COMPARE_SOURCES: tuple[Source, ...] = ("csfloat", "youpin", "buff")
PriceCarrier = Union[Item, Variant]  # runtime alias: `|` needs Python 3.10


def _best_ask_entry_from(item: PriceCarrier) -> PriceEntry | None:
    best: PriceEntry | None = None
    for src in COMPARE_SOURCES:
        entry = best_ask_entry(item, src)
        if entry is not None and (best is None or entry.price < best.price):
            best = entry
    return best


def _snapshot(resp: LatestPricesResponse) -> dict[str, PriceEntry | None]:
    """Each watched item's best ask (across COMPARE_SOURCES), keyed by name."""
    return {name: _best_ask_entry_from(item) for name, item in resp.items.items()}


def _print_changes(prev: dict[str, PriceEntry | None], cur: dict[str, PriceEntry | None]) -> int:
    changes = 0
    for name in sorted(cur.keys() - prev.keys()):
        print(f"+ {name}")
        changes += 1
    for name in sorted(prev.keys() - cur.keys()):
        print(f"- {name}")
        changes += 1
    for name in sorted(cur.keys() & prev.keys()):
        before, after = prev[name], cur[name]
        if (before and (before.source, before.price)) == (after and (after.source, after.price)):
            continue
        changes += 1
        if after is None:
            print(f"~ {name}  (no ask)")
        else:
            print(f"~ {name}  {after.price:.2f} via {after.source}  at {after.collected_at}")
    return changes


def main() -> None:
    if not os.environ.get("CS2SH_API_KEY"):
        print("set CS2SH_API_KEY to run this example")
        return
    interval = float(os.environ.get("CS2SH_WATCH_INTERVAL", "60"))
    max_iterations = watch_iterations()
    with Client() as client:
        resp = client.prices.latest(WATCHLIST)
        prev = _snapshot(resp)
        suffix = f" for {max_iterations} poll(s)" if max_iterations else " (Ctrl-C to stop)"
        print(f"watching {len(WATCHLIST)} items in {resp.currency} every {interval:g}s{suffix}")
        try:
            iteration = 0
            while max_iterations is None or iteration < max_iterations:
                time.sleep(interval)
                current = _snapshot(client.prices.latest(WATCHLIST))
                if not _print_changes(prev, current):
                    print("no changes")
                prev = current
                iteration += 1
        except KeyboardInterrupt:
            print("\nstopped")


if __name__ == "__main__":
    main()
