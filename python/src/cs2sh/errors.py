"""SDK exception hierarchy.

Every failure a call can raise after it starts sending is an :class:`ApiError`.
The class says what kind of failure it was:

* :class:`ValidationError` (400), :class:`AuthenticationError` (401),
  :class:`PermissionDeniedError` (403), :class:`NotFoundError` (404),
  :class:`RateLimitError` (429), :class:`ServerError` (any 5xx);
* another HTTP status raises the base :class:`ApiError`;
* :class:`TransportError` has no HTTP status: a network error or timeout, or a
  2xx body that fails to decompress, is not a JSON object, or does not match
  the response model.

:class:`UsageError` (a ``ValueError``, not an ``ApiError``) is a caller mistake
caught before any request is sent: no API key, an item list that is empty after
trimming, a ``live.follow`` path that is not a live path. :class:`ConfigError`,
an invalid client setting, is a :class:`UsageError`.
"""

from __future__ import annotations

from typing import Any, Optional


def _str_or_none(value: Any) -> Optional[str]:
    return value if isinstance(value, str) and value else None


class ApiError(Exception):
    """A failed API call.

    Attributes:
        status: HTTP status, ``None`` for a :class:`TransportError`.
        code: the body's top-level ``error`` code, ``None`` when the body has
            none (or is not JSON).
        message: the body's ``message`` (``"HTTP <status>"`` when it has none).
        request_id: the body's ``request_id``, else the ``X-Request-ID`` header.
        details: the body's ``details`` exactly as sent (any JSON value).
        details_code: ``details.code`` when it is a string.
        field: ``details.field`` when it is a string.
        allowed_values: ``details.allowed_values``, else ``details.allowed``,
            when it is a list.
        retry_after: whole seconds from the ``Retry-After`` header
            (delta-seconds, or an HTTP-date rounded up; a past date is ``0``).
            ``None`` when the header is absent or unparsable.
        partial: on a chunked call, the merged response of the chunks that
            succeeded before this error, else ``None``.
    """

    status: Optional[int]
    code: Optional[str]
    message: str
    request_id: Optional[str]
    details: Any
    details_code: Optional[str]
    field: Optional[str]
    allowed_values: Optional[list[Any]]
    retry_after: Optional[int]
    partial: Optional[Any]

    def __init__(
        self,
        status: Optional[int],
        code: Optional[str],
        message: str,
        *,
        request_id: Optional[str] = None,
        details: Any = None,
        retry_after: Optional[int] = None,
    ) -> None:
        self.status = status
        self.code = code
        self.message = message
        self.request_id = request_id
        self.details = details
        detail_map: dict[str, Any] = details if isinstance(details, dict) else {}
        self.details_code = _str_or_none(detail_map.get("code"))
        self.field = _str_or_none(detail_map.get("field"))
        allowed = detail_map.get("allowed_values")
        if not isinstance(allowed, list):
            allowed = detail_map.get("allowed")
        self.allowed_values = list(allowed) if isinstance(allowed, list) else None
        self.retry_after = retry_after
        self.partial = None
        super().__init__(message)

    def __str__(self) -> str:
        label = " ".join(str(part) for part in (self.status, self.code) if part is not None)
        base = f"[{label}] {self.message}" if label else self.message
        if self.request_id:
            return f"{base} (request_id={self.request_id})"
        return base

    def __repr__(self) -> str:
        return (
            f"{type(self).__name__}(status={self.status!r}, code={self.code!r}, "
            f"message={self.message!r}, request_id={self.request_id!r})"
        )


class ValidationError(ApiError):
    """HTTP 400."""


class AuthenticationError(ApiError):
    """HTTP 401: missing, malformed, invalid, or expired API key."""


class PermissionDeniedError(ApiError):
    """HTTP 403: the key's plan does not include this endpoint."""


class NotFoundError(ApiError):
    """HTTP 404."""


class RateLimitError(ApiError):
    """HTTP 429. ``retry_after`` says how long the server asked to wait."""


class ServerError(ApiError):
    """Any HTTP 5xx."""


class TransportError(ApiError):
    """No usable HTTP response: a network error or timeout, or a 2xx body that
    fails to decompress, is not a JSON object, or does not match the response
    model. ``status`` and ``code`` are ``None``."""

    def __init__(self, message: str) -> None:
        super().__init__(None, None, message)


class UsageError(ValueError):
    """A caller mistake, raised before any request is sent."""


class ConfigError(UsageError):
    """An invalid client setting, raised when the client is built."""
