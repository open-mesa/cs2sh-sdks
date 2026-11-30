#!/usr/bin/env python3
from __future__ import annotations

import os
from typing import Any, Union

from _runtime import output_path

from cs2sh import (
    Client,
    Item,
    PermissionDeniedError,
    Source,
    Variant,
    VersionCode,
    best_ask,
    best_bid,
    get_variant,
    rows_to_csv,
)

BASE_ITEM = "★ Karambit | Doppler (Factory New)"
RUBY_CODE: VersionCode = "ruby"  # stable version code, NOT the display_name "Ruby"
CSV_PATH = "doppler_phases.csv"
COLUMNS = ["version", "display_name", "best_ask", "best_bid"]
COMPARE_SOURCES: tuple[Source, ...] = ("csfloat", "youpin", "buff")
PriceCarrier = Union[Item, Variant]  # runtime alias: `|` needs Python 3.10


def _best_ask_from(item: PriceCarrier) -> float | None:
    prices = [price for src in COMPARE_SOURCES if (price := best_ask(item, src)) is not None]
    return min(prices) if prices else None


def _best_bid_from(item: PriceCarrier) -> float | None:
    prices = [price for src in COMPARE_SOURCES if (price := best_bid(item, src)) is not None]
    return max(prices) if prices else None


def _price(x: float | None) -> str:
    return f"{x:.2f}" if x is not None else "-"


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
    with Client() as client:
        try:
            resp = client.prices.latest([BASE_ITEM])
        except PermissionDeniedError as exc:
            print(f"prices.latest was rejected for this key: {exc}")
            return

    item = resp.items.get(BASE_ITEM)
    if item is None:
        print(f"no latest data for {BASE_ITEM!r}")
        return

    variants = item.variants or {}
    print(f"{item.market_hash_name}  ({len(variants)} variants)")
    if not variants:
        print("no priced Doppler phases for this item")
        return

    records: list[dict[str, Any]] = []
    for variant in variants.values():
        records.append(
            {
                "version": variant.version,
                "display_name": variant.display_name,
                "best_ask": _best_ask_from(variant),
                "best_bid": _best_bid_from(variant),
            }
        )

    _print_table(
        COLUMNS,
        [
            [r["version"], r["display_name"], _price(r["best_ask"]), _price(r["best_bid"])]
            for r in records
        ],
    )

    ruby = get_variant(item, RUBY_CODE)
    if ruby is None:
        print(f"\n{RUBY_CODE}: not present on this item")
    else:
        name = ruby.display_name or RUBY_CODE
        print(f"\n{name} ({RUBY_CODE}): present  best_ask={_price(_best_ask_from(ruby))}")

    out = output_path(CSV_PATH)
    out.write_text(rows_to_csv(COLUMNS, records), encoding="utf-8")
    print(f"\nwrote {out}  ({len(records)} rows)")


if __name__ == "__main__":
    main()
