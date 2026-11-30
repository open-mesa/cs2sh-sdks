#!/usr/bin/env python3
from __future__ import annotations

import os

from _runtime import output_path

from cs2sh import Client, PermissionDeniedError, rows_to_csv

WATCHLIST = [
    "AK-47 | Redline (Field-Tested)",
    "AWP | Asiimov (Field-Tested)",
    "M4A1-S | Hyper Beast (Field-Tested)",
    "USP-S | Kill Confirmed (Minimal Wear)",
]
CSV_PATH = "liquidity.csv"


def _print_table(headers: list[str], rows: list[list[str]]) -> None:
    widths = [len(h) for h in headers]
    for row in rows:
        for i, cell in enumerate(row):
            widths[i] = max(widths[i], len(cell))
    sep = ["-" * w for w in widths]
    for cells in [headers, sep, *rows]:
        print("  ".join(cells[i].ljust(widths[i]) for i in range(len(cells))))


def main() -> None:
    if not os.environ.get("CS2SH_API_KEY"):
        print("set CS2SH_API_KEY to run this example")
        return
    with Client() as client:
        try:
            resp = client.liquidity.items()
        except PermissionDeniedError as exc:
            print(f"liquidity.items needs a Scale/Enterprise key: {exc}")
            return

    print(f"run_date = {resp.run_date}")
    rows: list[dict[str, str]] = []
    for mhn in WATCHLIST:
        item = resp.items.get(mhn)
        liquidity = (item.liquidity if item else None) or "-"
        est = (item.estimated_sale_time if item else None) or "-"
        rows.append({"item": mhn, "liquidity": liquidity, "estimated_sale_time": est})

    columns = ["item", "liquidity", "estimated_sale_time"]
    _print_table(
        columns,
        [[r["item"], r["liquidity"], r["estimated_sale_time"]] for r in rows],
    )

    out = output_path(CSV_PATH)
    out.write_text(rows_to_csv(columns, rows), encoding="utf-8")
    print(f"\nwrote {out}  ({len(rows)} rows)")


if __name__ == "__main__":
    main()
