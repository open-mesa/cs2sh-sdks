#!/usr/bin/env python3
"""Page through recent CSFloat sales for one item and write them as CSV.

``sales.csfloat.pages(...)`` yields one response per page and follows
``page.next_cursor`` for you; ``sales.csfloat.iter(...)`` yields the sales
themselves. Each page flattens to rows with ``to_rows``; every row carries
every column, so the first row's keys are the CSV header for all pages.
"""

from __future__ import annotations

import os
from datetime import date, timedelta
from typing import Any

from _runtime import output_path

from cs2sh import Client, NotFoundError, PermissionDeniedError, rows_to_csv, to_rows

ITEM = "AK-47 | Redline (Field-Tested)"
MAX_PAGES = 3
CSV_PATH = "sales_csfloat.csv"


def main() -> None:
    if not os.environ.get("CS2SH_API_KEY"):
        print("set CS2SH_API_KEY to run this example")
        return
    start = (date.today() - timedelta(days=30)).isoformat()
    rows: list[dict[str, Any]] = []
    with Client() as client:
        try:
            for number, page in enumerate(
                client.sales.csfloat.pages(market_hash_name=ITEM, start=start), start=1
            ):
                page_rows = to_rows(page)
                rows.extend(page_rows)
                print(f"page {number}: {len(page_rows)} sales in {page.currency}")
                if number >= MAX_PAGES:
                    break
        except NotFoundError:
            print("POST /v1/sales/csfloat is not deployed on this server yet")
            return
        except PermissionDeniedError as exc:
            print(f"sales.csfloat was rejected for this key: {exc}")
            return

    if not rows:
        print(f"no CSFloat sales for {ITEM!r} since {start}")
        return
    newest = rows[0]
    print(f"newest sale: {newest['price']} at {newest['time']}")
    out = output_path(CSV_PATH)
    out.write_text(rows_to_csv(list(rows[0]), rows), encoding="utf-8")
    print(f"wrote {out}  ({len(rows)} rows)")


if __name__ == "__main__":
    main()
