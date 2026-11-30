"""Reference implementation of the generic row flattener and CSV writer.

It applies conformance rules R29-R31 to a decoded JSON response using the IR
`rows` table. check_conformance.py runs it on every `rows` case so a case's
expected CSV lines can never drift from the rules, and a case author can print
the expected lines with:

    uv run --project codegen python codegen/rows_ref.py <ResponseType> <fixture.json> [--head N]

It is dev tooling, never shipped in an SDK.
"""

from __future__ import annotations

import argparse
import json
import sys
from decimal import Decimal
from typing import Any

from common import SDKS, load_ir

MISSING = object()


def _get(value: Any, path: list[str]) -> Any:
    for step in path:
        if not isinstance(value, dict):
            return None
        value = value.get(step)
    return value


def _code_point_key(text: str) -> list[int]:
    return [ord(ch) for ch in text]


def _expand(entry: Any, levels: list[dict], depth: int) -> list[list[tuple[Any, Any]]]:
    """Every chain of (object, key) per level below the entry.

    The first collection level drops an entry whose collection is empty or
    missing; a deeper empty collection gives one chain padded with nulls.
    """
    if depth == len(levels):
        return [[]]
    level = levels[depth]
    holder = entry.get(level["field"]) if isinstance(entry, dict) else None
    children: list[tuple[Any, Any]] = []
    if level["kind"] == "array":
        if isinstance(holder, list):
            children = [(element, None) for element in holder]
    else:  # fields: every present, non-null field of the holder, in IR field order
        if isinstance(holder, dict):
            children = [(holder[key], key) for key in level["keys"] if holder.get(key) is not None]
    if not children:
        if depth == 0:
            return []
        return [[(None, None)] * (len(levels) - depth)]
    chains = []
    for child, key in children:
        for rest in _expand(child, levels, depth + 1):
            chains.append([(child, key)] + rest)
    return chains


def to_rows(spec: dict, response: dict) -> tuple[list[str], list[list[Any]]]:
    columns = [c["name"] for c in spec["columns"]]
    entries: list[tuple[str | None, str | None, Any]] = []
    if spec["root"] == "items":
        items = response.get("items") or {}
        for key in sorted(items, key=_code_point_key):
            entry = items[key]
            entries.append((key, "", entry))
            if spec["variants"]:
                variants = (entry or {}).get("variants") or {}
                for vkey in sorted(variants, key=_code_point_key):
                    entries.append((key, vkey, variants[vkey]))
    else:
        entries.append((None, None, response))

    rows: list[list[Any]] = []
    for key, variant, entry in entries:
        for chain in _expand(entry, spec["levels"], 0):
            objects = [entry] + [obj for obj, _ in chain]
            keys = [None] + [k for _, k in chain]
            row = []
            for column in spec["columns"]:
                source = column["from"]
                if source == "key":
                    row.append(key)
                elif source == "variant":
                    row.append(variant)
                elif source == "response":
                    row.append(_get(response, column["path"]))
                elif source == "level_key":
                    row.append(keys[column["level"]])
                else:
                    row.append(_get(objects[column["level"]], column["path"]))
            rows.append(row)
    return columns, rows


def cell(value: Any) -> str:
    """R31 cell text."""
    if value is None:
        text = ""
    elif value is True:
        text = "true"
    elif value is False:
        text = "false"
    elif isinstance(value, int):
        text = str(value)
    elif isinstance(value, float):
        if value == 0:
            text = "0"
        else:
            text = format(Decimal(repr(value)), "f")
            if "." in text:
                text = text.rstrip("0").rstrip(".")
    elif isinstance(value, str):
        text = value
    else:
        raise TypeError(f"not a scalar: {value!r}")
    if any(ch in text for ch in ',"\r\n'):
        text = '"' + text.replace('"', '""') + '"'
    return text


def to_csv_lines(columns: list[str], rows: list[list[Any]]) -> list[str]:
    """CSV lines without their CRLF terminators (every line ends with CRLF)."""
    return [",".join(cell(c) for c in columns)] + [",".join(cell(v) for v in row) for row in rows]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("response_type")
    parser.add_argument("fixture", help="file name under shared/fixtures")
    parser.add_argument("--head", type=int, default=5)
    args = parser.parse_args()
    ir = load_ir()
    spec = ir["rows"][args.response_type]
    body = json.loads((SDKS / "shared" / "fixtures" / args.fixture).read_text(encoding="utf-8"))
    columns, rows = to_rows(spec, body)
    lines = to_csv_lines(columns, rows)
    print(f"rows: {len(rows)}")
    for index, line in enumerate(lines[: args.head + 1]):
        print(index, json.dumps(line))
    if len(lines) > args.head + 1:
        print(-1, json.dumps(lines[-1]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
