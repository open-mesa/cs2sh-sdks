#!/usr/bin/env python3
from __future__ import annotations

import os
from typing import Any

from _runtime import output_path

from cs2sh import Client, rows_to_csv

CSV_PATH = "schema_knives.csv"
COLUMNS = [
    "market_hash_name",
    "weapon",
    "finish",
    "wear",
    "paint_index",
    "buff_id",
    "youpin_id",
]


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
        resp = client.schema()

    print(f"schema_version = {resp.schema_version}")
    print(f"generated_at   = {resp.generated_at}")
    print(f"items          = {resp.counts.items}")
    print(f"collections    = {resp.counts.collections}")
    print()

    by_category = sorted(resp.counts.by_category.items(), key=lambda kv: kv[1], reverse=True)
    _print_table(["category", "items"], [[name, str(count)] for name, count in by_category])

    knives = [
        item
        for item in resp.items.values()
        if item.category == "skin"
        and item.market_hash_name.startswith("★")
        and item.is_tradable
        and item.ids is not None
        and (item.ids.buff is not None or item.ids.youpin is not None)
    ]
    knives.sort(key=lambda item: item.market_hash_name)

    rows: list[dict[str, Any]] = []
    for item in knives:
        ids = item.ids
        rows.append(
            {
                "market_hash_name": item.market_hash_name,
                "weapon": item.weapon or "",
                "finish": item.finish or "",
                "wear": item.wear or "",
                "paint_index": item.paint_index,
                "buff_id": None if ids is None else ids.buff,
                "youpin_id": None if ids is None else ids.youpin,
            }
        )

    out = output_path(CSV_PATH)
    out.write_text(rows_to_csv(COLUMNS, rows), encoding="utf-8")
    print(f"\nwrote {out}")


if __name__ == "__main__":
    main()
