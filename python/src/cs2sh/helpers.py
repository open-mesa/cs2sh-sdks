"""Pure helper functions over the cs2.sh response models.

The Python, TypeScript, and Go clients expose the same conveniences:

* :func:`best_ask` / :func:`best_bid` (and the ``_entry`` forms) over an
  :class:`~cs2sh.models.Item` or :class:`~cs2sh.models.Variant`;
* :func:`get_variant` for variants;
* :func:`to_rows` and :func:`to_csv`, the row flattener and CSV writer driven
  by the generated rows table (``_spec.ROWS``, conformance rules R29-R31), and
  :func:`rows_to_csv` for rows with explicit columns
  (``cs2sh.pandas.to_dataframe`` builds on the same table).

Every helper tolerates absent source objects and null fields without raising.
Prices pass through unchanged in the response's ``currency``.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Optional, Union, get_args

from . import _spec
from ._operation import RowLevel, RowTable
from .enums import Source
from .errors import UsageError
from .models import Item, Variant

__all__ = [
    "PriceEntry",
    "best_ask",
    "best_bid",
    "best_ask_entry",
    "best_bid_entry",
    "get_variant",
    "to_rows",
    "to_csv",
    "rows_to_csv",
]

#: Objects that carry the latest per-source price blocks.
_PriceCarrier = Union[Item, Variant]

#: The price sources in their spec order (ties resolve to the earlier one).
_SOURCES: tuple[str, ...] = get_args(Source)

#: CS.MONEY Trade quotes use trade balance. Include them only on explicit request.
_CASH_SOURCES = tuple(name for name in _SOURCES if name != "csmoney_trade")
_BID_SOURCES: tuple[str, ...] = tuple(
    name for name in _SOURCES if name not in ("skinport", "lisskins")
)


@dataclass
class PriceEntry:
    """The winning source's price with its freshness timestamps.

    Returned by :func:`best_ask_entry` / :func:`best_bid_entry`: ``source`` is
    the winning source name, ``price`` its ask or bid, and ``updated_at`` /
    ``collected_at`` that source's timestamps.
    """

    source: str
    price: float
    updated_at: Optional[str]
    collected_at: Optional[str]


def _entry(item: _PriceCarrier, source: str, side: str) -> Optional[PriceEntry]:
    src = getattr(item, source, None)
    price = getattr(src, side, None) if src is not None else None
    if price is None:
        return None
    return PriceEntry(
        source, price, getattr(src, "updated_at", None), getattr(src, "collected_at", None)
    )


def best_ask_entry(item: _PriceCarrier, source: Optional[Source] = None) -> Optional[PriceEntry]:
    """The lowest non-null ``ask`` as a :class:`PriceEntry`.

    With ``source`` given, that source's ask (or ``None`` when the source or
    its ask is absent). Otherwise the lowest ask excluding trade balance. Ties
    resolve to the first source in spec order. ``None`` when no ask exists.
    """
    if source is not None:
        return _entry(item, source, "ask")
    best: Optional[PriceEntry] = None
    for name in _CASH_SOURCES:
        entry = _entry(item, name, "ask")
        if entry is not None and (best is None or entry.price < best.price):
            best = entry
    return best


def best_bid_entry(item: _PriceCarrier, source: Optional[Source] = None) -> Optional[PriceEntry]:
    """The highest non-null ``bid`` as a :class:`PriceEntry`.

    Skinport and LIS-SKINS have no bids. CS.MONEY Instant Sell is a cash bid.
    Pass ``csmoney_trade`` explicitly for trade credit.
    Ties resolve to the first source in spec order. ``None`` when no bid exists.
    """
    if source is not None:
        return _entry(item, source, "bid") if source in _BID_SOURCES else None
    best: Optional[PriceEntry] = None
    for name in _BID_SOURCES:
        if name == "csmoney_trade":
            continue
        entry = _entry(item, name, "bid")
        if entry is not None and (best is None or entry.price > best.price):
            best = entry
    return best


def best_ask(item: _PriceCarrier, source: Optional[Source] = None) -> Optional[float]:
    """The lowest non-null ``ask`` (see :func:`best_ask_entry`)."""
    entry = best_ask_entry(item, source)
    return entry.price if entry is not None else None


def best_bid(item: _PriceCarrier, source: Optional[Source] = None) -> Optional[float]:
    """The highest non-null ``bid`` (see :func:`best_bid_entry`)."""
    entry = best_bid_entry(item, source)
    return entry.price if entry is not None else None


def get_variant(item: Item, code: str) -> Optional[Variant]:
    """The variant whose stable ``version`` code equals ``code``, else ``None``.

    Matches on the ``version`` code, not ``display_name``.
    """
    for variant in (item.variants or {}).values():
        if variant.version == code:
            return variant
    return None


# --------------------------------------------------------------------------- #
# Rows and CSV (R29-R31)                                                       #
# --------------------------------------------------------------------------- #

#: One row's chain below its entry: (object, field name) per level.
_Chain = list[tuple[Any, Optional[str]]]


def _table(response: Any) -> RowTable:
    table = _spec.ROWS.get(type(response))
    if table is None:
        supported = ", ".join(sorted(model.__name__ for model in _spec.ROWS))
        raise UsageError(
            f"to_rows does not support {type(response).__name__}; it supports {supported}"
        )
    return table


def _get(value: Any, path: Sequence[str]) -> Any:
    """The value at ``path`` (wire names) in decoded JSON; ``None`` when any step is absent."""
    for key in path:
        if not isinstance(value, dict):
            return None
        value = value.get(key)
    return value


def _chains(entry: Any, levels: Sequence[RowLevel], depth: int) -> list[_Chain]:
    """Every chain of children from ``depth`` down (R30).

    An empty or missing collection at the first level gives no chain; at a
    deeper level it gives one chain padded with ``(None, None)``.
    """
    if depth == len(levels):
        return [[]]
    level = levels[depth]
    holder = entry.get(level.field) if isinstance(entry, dict) else None
    children: _Chain = []
    if level.kind == "array":
        if isinstance(holder, list):
            children = [(element, None) for element in holder]
    elif isinstance(holder, dict):
        children = [(holder[key], key) for key in level.keys if holder.get(key) is not None]
    if not children:
        return [] if depth == 0 else [[(None, None)] * (len(levels) - depth)]
    return [
        [(child, key), *rest]
        for child, key in children
        for rest in _chains(child, levels, depth + 1)
    ]


def _flatten(response: Any) -> tuple[list[str], list[list[Any]]]:
    """(column names, rows as value lists) for a response in the rows table."""
    table = _table(response)
    wire: dict[str, Any] = response.model_dump(by_alias=True, exclude_unset=True)
    entries: list[tuple[Optional[str], Optional[str], Any]] = []
    if table.root == "items":
        items = wire.get("items")
        items = items if isinstance(items, dict) else {}
        for key in sorted(items):  # str order is Unicode code point order
            entry = items[key]
            entries.append((key, "", entry))
            variants = entry.get("variants") if table.variants and isinstance(entry, dict) else None
            if isinstance(variants, dict):
                entries += [(key, name, variants[name]) for name in sorted(variants)]
    else:
        entries.append((None, None, wire))

    rows: list[list[Any]] = []
    for key, variant, entry in entries:
        for chain in _chains(entry, table.levels, 0):
            objects = [entry, *(obj for obj, _ in chain)]
            names = [None, *(name for _, name in chain)]
            row: list[Any] = []
            for column in table.columns:
                source = column.source
                if source == "key":
                    row.append(key)
                elif source == "variant":
                    row.append(variant)
                elif source == "response":
                    row.append(_get(wire, column.path))
                elif source == "level_key":
                    row.append(names[column.level])
                else:
                    row.append(_get(objects[column.level], column.path))
            rows.append(row)
    return [column.name for column in table.columns], rows


def to_rows(response: Any) -> list[dict[str, Any]]:
    """Flatten a response into rows with the generated rows table (R29, R30).

    Supported: the responses in ``_spec.ROWS`` (latest prices and history, the
    BUFF, Steam and CSFloat book latest and history, the five archives,
    liquidity items, schema, and the CSFloat and Youpin sales pages). Anything
    else raises :class:`~cs2sh.errors.UsageError`.

    Every row is a dict holding every column of the table, in order (a missing
    value is ``None``). Items are sorted by key, each base entry (``variant``
    ``""``) before its variants, also sorted. Each entry gives one row per
    point of its series (one row per bucket and point for nested series); an
    entry without a series is one row.
    """
    columns, rows = _flatten(response)
    return [dict(zip(columns, row)) for row in rows]


def _cell(value: Any) -> str:
    """R31 cell text, quoted when it holds a comma, a double quote, CR or LF."""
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
            text = "0"  # -0 too
        else:
            # repr gives the shortest round-trip digits; write an exponent form out
            # in plain notation, then drop a trailing ".0".
            text = repr(value)
            if "e" in text:
                text = format(Decimal(text), "f")
            if text.endswith(".0"):
                text = text[:-2]
    elif isinstance(value, str):
        text = value
    else:
        raise TypeError(f"a CSV cell must be a scalar, not {type(value).__name__}")
    if any(ch in text for ch in ',"\r\n'):
        text = '"' + text.replace('"', '""') + '"'
    return text


def _csv(columns: Sequence[str], rows: Iterable[Sequence[Any]]) -> str:
    lines = [",".join(_cell(name) for name in columns)]
    lines += [",".join(_cell(value) for value in row) for row in rows]
    return "\r\n".join(lines) + "\r\n"


def to_csv(response: Any) -> str:
    """The response's rows as CSV (R31): the table's header, then one line per row.

    Every line ends with CRLF, and a response with no rows gives the header
    line alone. Cells: ``None`` is empty, booleans are ``true``/``false``,
    integers keep every digit, other numbers are their shortest round-trip
    decimal without an exponent or a trailing ``.0``; a cell holding a comma,
    a double quote, CR or LF is quoted with its quotes doubled. An unsupported
    response raises :class:`~cs2sh.errors.UsageError`, as :func:`to_rows` does.
    """
    columns, rows = _flatten(response)
    return _csv(columns, rows)


def rows_to_csv(columns: Sequence[str], rows: Iterable[Mapping[str, Any]]) -> str:
    """CSV of hand-built (or merged) rows under explicit ``columns``.

    The cells and line ends follow :func:`to_csv`. Each row gives its value for
    every column, in ``columns`` order; a column the row lacks is an empty cell
    and keys outside ``columns`` are left out. No rows gives the header alone.
    """
    names = list(columns)
    return _csv(names, ([row.get(name) for name in names] for row in rows))
