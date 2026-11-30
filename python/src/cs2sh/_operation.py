"""What an operation is, and the pure functions that shape its requests.

``_spec.py`` (generated) holds one :class:`Operation` per IR operation, and one
:class:`RowTable` per response type the row flattener accepts. The engine
(``_engine.py``, and its generated async twin) sends the operations; every
decision that does not need I/O lives here as a plain function, so the sync and
async engines share it:

* :func:`build_payload` turns keyword arguments into the request body or query
  values (unset dropped, ``cursor`` sent alone, body constants added);
* :func:`encode_query` renders GET query values;
* :func:`next_cursor` and :func:`page_rows` read a page;
* :func:`follow_target` validates a ``live.follow`` query.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Generic, Optional, TypeVar

from pydantic import BaseModel

from ._base import _Response
from .errors import UsageError

__all__ = [
    "Chunking",
    "Operation",
    "Pagination",
    "RowColumn",
    "RowLevel",
    "RowTable",
    "build_payload",
    "encode_query",
    "follow_target",
    "next_cursor",
    "page_rows",
    "wire_get",
]

_R = TypeVar("_R", bound=_Response)


@dataclass(frozen=True)
class Chunking:
    """How a POST item list is split and merged (IR ``chunking``)."""

    items_field: str
    size: int
    missing_code: str
    invalid_code: str
    merge: str
    base_series_field: Optional[str]


@dataclass(frozen=True)
class Pagination:
    """How a paginated operation continues (IR ``pagination``)."""

    cursor_field: str
    next_cursor_path: tuple[str, ...]
    rows_path: Optional[tuple[str, ...]]
    continuation: str


@dataclass(frozen=True)
class RowColumn:
    """One column of a row table (IR ``rows.<type>.columns``, rules R29-R30).

    ``source`` is the IR ``from``: ``key`` (the item key), ``variant`` (the
    variant key, ``""`` for the base entry), ``response`` (the value at
    ``path`` in the response), ``level`` (the value at ``path`` in level
    ``level``'s object; level 0 is the entry) or ``level_key`` (the field name
    a ``fields`` level gave at ``level``).
    """

    name: str
    source: str
    path: tuple[str, ...] = ()
    level: int = 0


@dataclass(frozen=True)
class RowLevel:
    """One level below an entry (IR ``rows.<type>.levels``).

    An ``array`` level gives one child per element of ``field``; a ``fields``
    level gives one child per name in ``keys`` whose value under ``field`` is
    present and not null, and the name is the ``key_column`` column.
    """

    kind: str
    field: str
    key_column: Optional[str] = None
    keys: tuple[str, ...] = ()


@dataclass(frozen=True)
class RowTable:
    """How one response type flattens to rows (IR ``rows.<type>``).

    ``root`` is ``items`` (one entry per ``items`` key, plus its ``variants``
    entries when ``variants`` is true) or ``response`` (the response itself is
    the one entry).
    """

    root: str
    variants: bool
    levels: tuple[RowLevel, ...]
    columns: tuple[RowColumn, ...]


@dataclass(frozen=True, eq=False)
class Operation(Generic[_R]):
    """One IR operation, as the runtime needs it."""

    id: str
    method: str
    path: str
    response: type[_R]
    auth: bool
    params_in: Optional[str]
    #: Parameters typed as arrays: a bare ``str`` there is a caller mistake.
    list_params: frozenset[str]
    #: GET query parameters sent as one comma-joined key.
    csv_params: frozenset[str]
    body_constants: Mapping[str, Any]
    chunking: Optional[Chunking]
    pagination: Optional[Pagination]
    status: str


def _unset(value: Any) -> bool:
    return value is None or (isinstance(value, (list, tuple)) and not value)


def _jsonable(value: Any) -> Any:
    """Sequences (other than ``str``) become lists so the body encodes as JSON arrays."""
    if isinstance(value, (str, bytes, Mapping)):
        return value
    if isinstance(value, Sequence):
        return list(value)
    return value


def build_payload(
    op: Operation[Any], params: Mapping[str, Any], *, drop_unset: bool = True
) -> dict[str, Any]:
    """The body (or query values) for one call of ``op``.

    Unset parameters (``None``, or an empty list) are left out, so the server
    applies its own defaults; ``drop_unset=False`` keeps a ready-made body (a
    ``live.follow`` query) exactly as given. A bare ``str`` where a list is
    expected raises ``TypeError``, since iterating it would send characters.
    When the operation continues with ``cursor`` alone and ``cursor`` is set,
    the payload is ``{cursor}`` alone; otherwise the operation's body constants
    (``raw_response: false`` on a structured live call) are added.
    """
    values: dict[str, Any] = {}
    for key, value in params.items():
        if key in op.list_params and isinstance(value, str):
            raise TypeError(f"{key} must be a list of strings, not a single str")
        if drop_unset and _unset(value):
            continue
        values[key] = _jsonable(value)
    pagination = op.pagination
    if pagination is not None and pagination.continuation == "cursor_only":
        cursor = values.get(pagination.cursor_field)
        if cursor is not None:
            return {pagination.cursor_field: cursor}
    return {**values, **op.body_constants}


def encode_query(op: Operation[Any], payload: Mapping[str, Any]) -> dict[str, str]:
    """GET query values: a csv parameter is one comma-joined key, each other one value."""
    query: dict[str, str] = {}
    for key, value in payload.items():
        if key in op.csv_params:
            query[key] = ",".join(str(item) for item in value)
        elif isinstance(value, bool):
            query[key] = "true" if value else "false"
        elif isinstance(value, (list, tuple, Mapping)):
            raise TypeError(f"query parameter {key} takes one value")
        else:
            query[key] = str(value)
    return query


def wire_get(value: Any, key: str) -> Any:
    """The field named ``key`` on the wire, from a model or a mapping; ``None`` when absent."""
    if isinstance(value, BaseModel):
        for name, field in type(value).model_fields.items():
            if (field.alias or name) == key:
                return getattr(value, name)
        extra = value.model_extra or {}
        return extra.get(key)
    if isinstance(value, Mapping):
        return value.get(key)
    return None


def _walk(value: Any, path: Sequence[str]) -> Any:
    for key in path:
        value = wire_get(value, key)
        if value is None:
            return None
    return value


def next_cursor(op: Operation[Any], page: Any) -> Optional[str]:
    """The page's ``next_cursor``, or ``None`` on the last page."""
    assert op.pagination is not None
    cursor = _walk(page, op.pagination.next_cursor_path)
    return cursor if isinstance(cursor, str) and cursor else None


def page_rows(op: Operation[Any], page: Any) -> list[Any]:
    """The rows at the operation's ``rows_path`` on one page (empty when absent)."""
    assert op.pagination is not None and op.pagination.rows_path is not None
    rows = _walk(page, op.pagination.rows_path)
    return list(rows) if isinstance(rows, list) else []


def follow_target(query: Any) -> tuple[str, Mapping[str, Any]]:
    """``(path, body)`` of a ``live.follow`` query: a ``LiveFollowQuery`` or a mapping."""
    path = wire_get(query, "path")
    body = wire_get(query, "body")
    if body is None:
        body = {}
    if not isinstance(path, str) or not isinstance(body, Mapping):
        raise UsageError("live.follow takes a query with a string path and an object body")
    return path, body
