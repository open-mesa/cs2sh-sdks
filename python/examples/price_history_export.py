#!/usr/bin/env python3
from __future__ import annotations

import os
from datetime import date, timedelta
from typing import Any

from _runtime import output_path

from cs2sh import (
    BuffMarketHistoryResponse,
    Client,
    HistoryResponse,
    PermissionDeniedError,
    to_csv,
    to_rows,
)

ITEMS = [
    "AK-47 | Redline (Field-Tested)",
    "AWP | Asiimov (Field-Tested)",
]
PRICES_CSV = "prices_history.csv"
BUFF_CSV = "buff_history.csv"
PARQUET = "prices_history.parquet"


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


def _cell(x: Any) -> str:
    return f"{x:.2f}" if isinstance(x, float) else ("-" if x is None else str(x))


def _export_prices_history(resp: HistoryResponse) -> None:
    rows = to_rows(resp)  # one row per (item, variant, bucket), sources as column groups
    print(f"prices.history: {len(rows)} OHLC rows in {resp.currency}  ({resp.start} -> {resp.end})")
    preview = ["variant", "bucket", "buff_close_ask", "steam_close_ask", "csfloat_close_bid"]
    sample = [*rows[:3], *rows[-3:]] if len(rows) > 6 else rows
    _print_table(preview, [[_cell(r.get(k)) for k in preview] for r in sample])

    out = output_path(PRICES_CSV)
    out.write_text(to_csv(resp), encoding="utf-8")
    print(f"wrote {out}  ({len(rows)} rows)\n")


def _export_buff_history(resp: BuffMarketHistoryResponse) -> None:
    rows = to_rows(resp)  # one row per (item, variant, float/fade bucket, point)
    print(f"market.buff.history: {len(rows)} float/fade bucket rows")
    preview = ["bucket_id", "bucket", "close_ask", "close_avg_ask", "close_bid", "ask_volume"]
    _print_table(preview, [[_cell(r[k]) for k in preview] for r in rows[:3]])

    out = output_path(BUFF_CSV)
    out.write_text(to_csv(resp), encoding="utf-8")
    print(f"wrote {out}  ({len(rows)} rows)\n")


def _write_parquet(resp: HistoryResponse) -> None:
    try:
        from cs2sh.pandas import to_dataframe
    except ImportError:
        print("pandas not installed; skip Parquet (pip install 'cs2sh[pandas]')")
        return
    try:
        df = to_dataframe(resp)
        out = output_path(PARQUET)
        df.to_parquet(out, index=False)  # needs a parquet engine (pyarrow)
        print(f"wrote {out}  ({len(df)} rows)")
    except ImportError:
        print("pyarrow not installed; skip Parquet (pip install pyarrow)")


def main() -> None:
    if not os.environ.get("CS2SH_API_KEY"):
        print("set CS2SH_API_KEY to run this example")
        return
    start = (date.today() - timedelta(days=30)).isoformat()
    with Client() as client:
        try:
            hist = client.prices.history(ITEMS, start=start, interval="1d")
            buff = client.market.buff.history(ITEMS, start=start, interval="1d")
        except PermissionDeniedError as exc:
            print(f"history endpoints need a Scale/Enterprise key: {exc}")
            return

    _export_prices_history(hist)
    _export_buff_history(buff)
    _write_parquet(hist)


if __name__ == "__main__":
    main()
