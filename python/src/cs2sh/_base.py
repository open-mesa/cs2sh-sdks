"""Hand-written base classes every response model inherits, and response meta.

``models.py`` (generated) defines the data shapes on top of these. Runtime
behavior stays here, not in ``models.py``: a model gets
lenient parsing and compact reprs from :class:`_Model`, and a top-level response
model gets ``.meta`` from :class:`_Response`, with no per-model code.
"""

from __future__ import annotations

from collections.abc import Iterable
from copy import deepcopy
from dataclasses import dataclass
from typing import Any, Optional, TypeVar

from pydantic import BaseModel, ConfigDict, PrivateAttr
from pydantic import ValidationError as _PydanticValidationError

from .errors import TransportError

__all__ = ["ResponseMeta", "parse_response"]

#: The default of a required, non-container response field the wire left out.
#: It is ``None``, typed ``Any`` so a field annotated ``str`` can default to it
#: under mypy strict (``Field(default=None)`` is typed ``None``). Required list
#: and map fields default to an empty container instead.
_ABSENT: Any = None


@dataclass(frozen=True)
class ResponseMeta:
    """HTTP facts about the response a model was parsed from.

    Every header-backed field is ``None`` when the server did not send that
    header or sent a value that does not parse. The rate-limit headers come
    from the live routes; other routes do not send them.

    Attributes:
        status: HTTP status; ``0`` when the model was not built from a client
            call (for example ``Model.model_validate(...)`` by hand).
        request_id: ``X-Request-ID``.
        rate_limit_limit: ``X-RateLimit-Limit``, requests per minute (may be
            fractional).
        rate_limit_remaining: ``X-RateLimit-Remaining``.
        rate_limit_reset: ``X-RateLimit-Reset``, seconds until the allowance
            is full again.
        live_demo_limit: ``X-Live-Demo-Limit``, a demo key's lifetime live
            allowance.
        live_demo_remaining: ``X-Live-Demo-Remaining``.
    """

    status: int = 0
    request_id: Optional[str] = None
    rate_limit_limit: Optional[float] = None
    rate_limit_remaining: Optional[int] = None
    rate_limit_reset: Optional[int] = None
    live_demo_limit: Optional[int] = None
    live_demo_remaining: Optional[int] = None


class _ReprSummary:
    """Stand-in rendered as ``<N entries>`` for container fields in reprs."""

    def __init__(self, count: int) -> None:
        self._count = count

    def __repr__(self) -> str:
        return f"<{self._count} entries>"


class _Model(BaseModel):
    """Base for every model: lenient, alias-aware, forward-compatible.

    pydantic's ``allow_inf_nan`` is left at its default (``True``): the API
    already maps ``NaN``/``Inf`` price values to ``null`` on the wire, so a
    stray non-finite float should be preserved rather than rejected; rejecting
    would drop the whole response and lose data.

    ``__repr_args__`` renders ``dict``/``list`` field values as ``<N entries>``
    so large responses (all-items dumps, history series) repr compactly;
    scalar fields and nested models are unchanged.
    """

    model_config = ConfigDict(populate_by_name=True, extra="allow")

    def __repr_args__(self) -> Iterable[tuple[Optional[str], Any]]:
        for name, value in super().__repr_args__():
            if isinstance(value, (dict, list)):
                yield name, _ReprSummary(len(value))
            else:
                yield name, value


class _Response(_Model):
    """Base for a model an endpoint returns. Adds ``.meta``.

    ``meta`` is a pydantic private attribute, so it never appears in
    ``model_dump()``, ``model_dump_json()``, or the repr.
    """

    _meta: ResponseMeta = PrivateAttr(default_factory=ResponseMeta)

    @property
    def meta(self) -> ResponseMeta:
        """HTTP status, request id, and rate limits of the response. A merged
        chunked response carries the meta of its last successful chunk."""
        return self._meta


_ResponseT = TypeVar("_ResponseT", bound=_Response)


def _without_rejected_nulls(body: Any, exc: _PydanticValidationError) -> Any:
    """A copy of ``body`` without the object keys whose ``null`` failed validation.

    The spec can be wrong about nullability, and Go and TypeScript accept a
    ``null`` where the IR says a value is never null; dropping the key lets the
    field take its default, as if it were missing. ``None`` when no failure
    was a ``null`` under an object key, so the error stands.
    """
    paths = [
        error["loc"]
        for error in exc.errors()
        if error.get("input", ...) is None and error["loc"] and isinstance(error["loc"][-1], str)
    ]
    if not paths:
        return None
    copy = deepcopy(body)
    dropped = False
    for loc in paths:
        parent: Any = copy
        for step in loc[:-1]:
            if isinstance(parent, dict) and isinstance(step, str) and step in parent:
                parent = parent[step]
            elif isinstance(parent, list) and isinstance(step, int) and 0 <= step < len(parent):
                parent = parent[step]
            else:
                parent = None
                break
        if isinstance(parent, dict) and parent.get(loc[-1], ...) is None:
            del parent[loc[-1]]
            dropped = True
    return copy if dropped else None


def parse_response(model: type[_ResponseT], body: Any, meta: ResponseMeta) -> _ResponseT:
    """Validate ``body`` into ``model`` and attach ``meta``.

    A field missing from the body never fails: it takes its default (an empty
    list or map for a container, otherwise ``None``), and so does a ``null``
    the model would reject (the key is dropped and validation runs again). A
    body that does not
    match the model's types (not an object, a value of the wrong type) raises
    :class:`~cs2sh.errors.TransportError`, like any other unusable 2xx body,
    with the pydantic error as its cause.
    """
    try:
        parsed = model.model_validate(body)
    except _PydanticValidationError as exc:
        repaired = _without_rejected_nulls(body, exc)
        if repaired is None:
            raise TransportError(f"response does not match {model.__name__}: {exc}") from exc
        try:
            parsed = model.model_validate(repaired)
        except _PydanticValidationError as again:
            raise TransportError(f"response does not match {model.__name__}: {again}") from exc
    parsed._meta = meta
    return parsed
