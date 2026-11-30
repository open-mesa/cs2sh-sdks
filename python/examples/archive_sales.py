#!/usr/bin/env python3
from __future__ import annotations

import os
from datetime import date, timedelta
from typing import Any

from _runtime import output_path

from cs2sh import ArchiveSource, Client, PermissionDeniedError, rows_to_csv

ITEM = "AK-47 | Redline (Field-Tested)"
CSV_PATH = "archive_sales.csv"


def _num(x: float | None) -> str:
    if x is None:
        return "-"
    return str(int(x)) if float(x).is_integer() else f"{x:.2f}"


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


def _summary_row(label: str, rows: list[dict[str, Any]]) -> list[str]:
    if not rows:
        return [label, "0", "-", "-", "-", "-", "-"]
    dates = sorted(r["date"] for r in rows if r["date"])
    last = rows[-1]  # each feed's data is ascending by date
    return [
        label,
        str(len(rows)),
        dates[0] if dates else "-",
        dates[-1] if dates else "-",
        _num(last["price"]),
        _num(last["volume"]),
        _num(last["supply"]),
    ]


def main() -> None:
    if not os.environ.get("CS2SH_API_KEY"):
        print("set CS2SH_API_KEY to run this example")
        return
    start = (date.today() - timedelta(days=365)).isoformat()
    agg_sources: list[ArchiveSource] = ["aggregate"]
    with Client() as client:
        try:
            cf = client.archive.csfloat([ITEM], start=start)
            st = client.archive.steam([ITEM], start=start, interval="1d")
            ag = client.archive.history([ITEM], start=start, sources=agg_sources, interval="1d")
        except PermissionDeniedError as exc:
            print(f"archive endpoints need a Scale/Enterprise key: {exc}")
            return

    cf_rows: list[dict[str, Any]] = []
    cf_item = cf.items.get(ITEM)
    for b in cf_item.data if cf_item else []:
        cf_rows.append(
            {
                "date": (b.date or "")[:10],
                "source": "csfloat",
                "price": b.price,
                "volume": b.volume,
                "supply": None,
            }
        )

    st_rows: list[dict[str, Any]] = []
    st_item = st.items.get(ITEM)
    for sb in st_item.data if st_item else []:
        st_rows.append(
            {
                "date": (sb.bucket or "")[:10],
                "source": "steam",
                "price": sb.price,
                "volume": sb.volume,
                "supply": None,
            }
        )

    ag_rows: list[dict[str, Any]] = []
    ag_item = ag.items.get(ITEM)
    for ab in ag_item.data if ag_item else []:
        agg = ab.aggregate
        if agg is None:
            continue
        ag_rows.append(
            {
                "date": (ab.bucket or "")[:10],
                "source": "aggregate",
                "price": agg.ask,
                "volume": agg.hourly_volume,
                "supply": agg.total_supply,
            }
        )

    print(f"{ITEM}")
    _print_table(
        ["feed", "buckets", "from", "to", "last_price", "last_vol", "last_supply"],
        [
            _summary_row("csfloat", cf_rows),
            _summary_row("steam", st_rows),
            _summary_row("aggregate", ag_rows),
        ],
    )

    combined = [*cf_rows, *st_rows, *ag_rows]
    out = output_path(CSV_PATH)
    columns = ["date", "source", "price", "volume", "supply"]
    out.write_text(rows_to_csv(columns, combined), encoding="utf-8")
    print(f"\nwrote {out}  ({len(combined)} rows)")


if __name__ == "__main__":
    main()
