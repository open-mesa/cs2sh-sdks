from __future__ import annotations

# The runtime every generated namespace method calls (sync).
#
# ``_async_engine.py`` is GENERATED from this file by
# ``uv run python tools/gen_async.py``; edit only this file, then regenerate.
# The generator renames each class with an ``Async`` prefix, makes every method
# that reaches ``_request`` a coroutine (or, when it yields, an async
# generator), awaits those calls, and turns a ``for`` over an async generator
# into ``async for``.
#
# The generated namespaces (``_namespaces.py``) pass an ``Operation`` from the
# generated ``_spec.py`` and the call's keyword arguments. Nothing here knows an
# endpoint by name. The only seam to the network is:
#
#     client._request(method, path, *, json_body=None, params=None, auth=True)
#         -> RawResponse(body: dict, meta: ResponseMeta)
from collections.abc import Iterator, Mapping
from typing import TYPE_CHECKING, Any, Optional, TypeVar

from ._base import ResponseMeta, _Response, parse_response
from ._chunk import folded_item_errors, iter_chunks, merge_chunks, normalize_items
from ._operation import (
    Chunking,
    Operation,
    build_payload,
    encode_query,
    follow_target,
    next_cursor,
    page_rows,
)
from ._transport import RawResponse
from .errors import ApiError, TransportError, UsageError

if TYPE_CHECKING:
    from .client import Client

_R = TypeVar("_R", bound=_Response)


class _Namespace:
    """Base of every generated namespace: executes ``Operation`` values."""

    def __init__(self, client: Client) -> None:
        self._client = client

    def _send(self, op: Operation[Any], payload: dict[str, Any]) -> RawResponse:
        """One request (with the transport's retries) for an already-built payload."""
        if op.params_in == "query":
            query = encode_query(op, payload)
            return self._client._request(op.method, op.path, params=query, auth=op.auth)
        if op.method == "GET":
            return self._client._request(op.method, op.path, auth=op.auth)
        return self._client._request(op.method, op.path, json_body=payload, auth=op.auth)

    def _call(self, op: Operation[_R], params: Mapping[str, Any]) -> _R:
        """One call: chunked when the operation chunks, else one request."""
        if op.chunking is not None:
            return self._chunked(op, op.chunking, params)
        raw = self._send(op, build_payload(op, params))
        return parse_response(op.response, raw.body, raw.meta)

    def _chunked(self, op: Operation[_R], chunking: Chunking, params: Mapping[str, Any]) -> _R:
        """Normalize the items, POST them in chunks one after another, fold, merge.

        The merged response and any ``err.partial`` carry the meta of the last
        chunk that returned 2xx. When no chunk succeeds and one folded, the
        first folded chunk's error is raised with no partial.
        """
        items = normalize_items(params.get(chunking.items_field))
        rest = {key: value for key, value in params.items() if key != chunking.items_field}
        base = build_payload(op, rest)
        parts: list[dict[str, Any]] = []
        errors: list[Any] = []
        meta = ResponseMeta()
        first_folded: Optional[ApiError] = None
        for chunk in iter_chunks(items, chunking.size):
            try:
                raw = self._send(op, {**base, chunking.items_field: chunk})
                # A 2xx body that does not fit the model is this chunk's
                # failure (R12): later chunks are not sent and the earlier
                # ones survive as the partial.
                parse_response(op.response, raw.body, raw.meta)
            except ApiError as err:
                folded = folded_item_errors(err, chunk, chunking)
                if folded is not None:
                    if first_folded is None:
                        first_folded = err
                    errors.extend(folded)
                    continue
                if parts:
                    try:
                        merged = merge_chunks(parts, errors, chunking)
                        err.partial = parse_response(op.response, merged, meta)
                    except TransportError:
                        err.partial = None
                raise
            parts.append(raw.body)
            meta = raw.meta
            chunk_errors = raw.body.get("errors")
            if isinstance(chunk_errors, list):
                errors.extend(chunk_errors)
        if not parts:
            assert first_folded is not None  # items is non-empty, so a chunk ran and folded
            raise first_folded
        return parse_response(op.response, merge_chunks(parts, errors, chunking), meta)

    def _pages(self, op: Operation[_R], params: Mapping[str, Any]) -> Iterator[_R]:
        """The first page, then each ``next_cursor`` sent alone, lazily, with no sleep."""
        assert op.pagination is not None
        page = self._call(op, params)
        while True:
            yield page
            cursor = next_cursor(op, page)
            if cursor is None:
                return
            page = self._call(op, {op.pagination.cursor_field: cursor})

    def _iter(self, op: Operation[Any], params: Mapping[str, Any]) -> Iterator[Any]:
        """The rows at the operation's ``rows_path`` of every page, lazily."""
        for page in self._pages(op, params):
            for row in page_rows(op, page):  # noqa: UP028 - async generators cannot `yield from`
                yield row

    def _follow(self, table: Mapping[str, Operation[Any]], query: Any) -> Any:
        """``live.follow``: send a ready-made ``{path, body}`` to a live path.

        On a data path the body is sent as given plus the operation's body
        constants, or as ``{cursor}`` alone when it holds ``cursor`` (R25); on
        an ``/options`` path it is sent unchanged (R27). A path not in ``table``
        raises ``UsageError`` before any request.
        """
        path, body = follow_target(query)
        op = table.get(path)
        if op is None:
            raise UsageError(f"live.follow: {path!r} is not a live data or options path")
        if path.endswith("/options"):
            payload = dict(body)
        else:
            payload = build_payload(op, body, drop_unset=False)
        raw = self._send(op, payload)
        return parse_response(op.response, raw.body, raw.meta)
