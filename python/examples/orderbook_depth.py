#!/usr/bin/env python3
from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from typing import Any

from _runtime import output_path

from cs2sh import Client, PermissionDeniedError, rows_to_csv

ITEM = "AK-47 | Redline (Field-Tested)"
LEVELS = 10
CSV_PATH = "orderbook.csv"


def _rfc3339(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _print_table(headers: list[str], rows: list[list[str]]) -> None:
    widths = [len(h) for h in headers]
    for row in rows:
        for i, cell in enumerate(row):
            widths[i] = max(widths[i], len(cell))
    sep = ["-" * w for w in widths]
    for cells in [headers, sep, *rows]:
        line = cells[0].ljust(widths[0])
        for i in range(1, len(cells)):
            line += "  " + cells[i].rjust(widths[i])
        print(line)


def main() -> None:
    if not os.environ.get("CS2SH_API_KEY"):
        print("set CS2SH_API_KEY to run this example")
        return
    now = datetime.now(timezone.utc)
    start, end = _rfc3339(now - timedelta(days=2)), _rfc3339(now)
    with Client() as client:
        try:
            resp = client.market.steam.history([ITEM], start=start, end=end, interval="1h")
        except PermissionDeniedError as exc:
            print(f"market.steam.history needs a Scale/Enterprise key: {exc}")
            return

    item = resp.items.get(ITEM)
    if item is None or not item.data:
        print(f"no Steam order book snapshots for {ITEM!r} in the last 2 days")
        return

    snap = item.data[-1]  # most recent bucket in the window
    depth = snap.depth
    if depth is None:
        print(f"latest snapshot ({snap.bucket}) has no depth ladder")
        return

    asks, bids = depth.asks, depth.bids  # asks ascending, bids descending
    best_ask = asks.prices[0] if asks.prices else None
    best_bid = bids.prices[0] if bids.prices else None
    mid = (best_ask + best_bid) / 2 if (best_ask is not None and best_bid is not None) else None
    spread = best_ask - best_bid if (best_ask is not None and best_bid is not None) else None

    print(f"{ITEM}  snapshot={snap.bucket}")
    print(f"  best_bid={best_bid}  best_ask={best_ask}  mid={mid}  spread={spread}\n")

    rows: list[dict[str, Any]] = []
    n_bids = min(LEVELS, len(bids.prices), len(bids.volumes))
    for i in range(n_bids):
        rows.append(
            {"side": "bid", "level": i + 1, "price": bids.prices[i], "volume": bids.volumes[i]}
        )
    n_asks = min(LEVELS, len(asks.prices), len(asks.volumes))
    for i in range(n_asks):
        rows.append(
            {"side": "ask", "level": i + 1, "price": asks.prices[i], "volume": asks.volumes[i]}
        )

    columns = ["side", "level", "price", "volume"]
    _print_table(
        columns,
        [[r["side"], str(r["level"]), f"{r['price']:.2f}", str(r["volume"])] for r in rows],
    )

    out = output_path(CSV_PATH)
    out.write_text(rows_to_csv(columns, rows), encoding="utf-8")
    print(f"\nwrote {out}  ({len(rows)} rows)")


if __name__ == "__main__":
    main()
