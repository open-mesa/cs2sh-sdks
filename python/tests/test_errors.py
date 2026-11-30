"""HTTP error mapping and the unified error shape.

Any HTTP ``>= 400`` raises a typed :class:`ApiError` subclass:

* 400 -> ValidationError, 401 -> AuthenticationError, 403 ->
  PermissionDeniedError, 404 -> NotFoundError, 429 -> RateLimitError, any
  5xx -> ServerError, any other status -> the base ApiError;
* mapping is by HTTP status, so an unknown ``error`` code on a 400 is still a
  ValidationError;
* every error carries ``status``, ``code``, ``message``, ``request_id``,
  ``details`` (raw), and the parsed ``details_code``, ``field``,
  ``allowed_values``, and ``retry_after``;
* a non-JSON error body yields synthesized ``code``/``message`` fallbacks.

Clients here use ``max_retries=0`` so retryable statuses raise on the first
response rather than looping. Retry behavior is in ``test_retries.py``.
"""

from __future__ import annotations

import time
from email.utils import formatdate

import httpx
import pytest

from conftest import load, make_client
from cs2sh import (
    ApiError,
    AuthenticationError,
    NotFoundError,
    PermissionDeniedError,
    RateLimitError,
    ServerError,
    TransportError,
    ValidationError,
)
from cs2sh._transport import backoff_delay, parse_retry_after

P_HEALTH = "/health"

# (status, wire error code, expected exception class)
STATUS_CASES = [
    (400, "validation_error", ValidationError),
    (401, "unauthorized", AuthenticationError),
    (403, "forbidden", PermissionDeniedError),
    (404, "not_found", NotFoundError),
    (429, "rate_limited", RateLimitError),
    (500, "internal_error", ServerError),
    (502, "bad_gateway", ServerError),
    (503, "service_unavailable", ServerError),
    (504, "timeout", ServerError),
    (501, "not_implemented", ServerError),
]


@pytest.mark.parametrize(("status", "code", "exc_class"), STATUS_CASES)
def test_status_maps_to_exception(mock_api, status, code, exc_class) -> None:
    mock_api.get(P_HEALTH).mock(
        return_value=httpx.Response(
            status,
            json={
                "error": code,
                "message": "boom",
                "request_id": "rid-123",
                "details": {"k": "v"},
            },
        )
    )
    with make_client(max_retries=0) as c:
        with pytest.raises(exc_class) as ei:
            c.health()

    err = ei.value
    assert type(err) is exc_class
    assert isinstance(err, ApiError)
    assert err.status == status
    assert err.code == code
    assert err.message == "boom"
    assert err.request_id == "rid-123"
    assert err.details == {"k": "v"}
    assert err.details_code is None
    assert err.field is None
    assert err.allowed_values is None
    assert err.retry_after is None


@pytest.mark.parametrize("status", [405, 408, 409, 413, 418])
def test_other_statuses_raise_base_api_error(mock_api, status) -> None:
    mock_api.get(P_HEALTH).mock(
        return_value=httpx.Response(status, json={"error": "x", "message": "y"})
    )
    with make_client(max_retries=0) as c:
        with pytest.raises(ApiError) as ei:
            c.health()
    assert type(ei.value) is ApiError
    assert ei.value.status == status


def test_subclasses_share_apierror_base(mock_api) -> None:
    """Every subclass is catchable as the base ApiError."""
    mock_api.get(P_HEALTH).mock(
        return_value=httpx.Response(401, json={"error": "unauthorized", "message": "no"})
    )
    with make_client(max_retries=0) as c:
        with pytest.raises(ApiError):
            c.health()


def test_unknown_error_code_still_maps_by_status(mock_api) -> None:
    """A novel `error` code on a 400 is still a ValidationError (status-driven)."""
    mock_api.get(P_HEALTH).mock(
        return_value=httpx.Response(400, json={"error": "some_future_code", "message": "weird"})
    )
    with make_client(max_retries=0) as c:
        with pytest.raises(ValidationError) as ei:
            c.health()
    assert ei.value.code == "some_future_code"


def test_details_fields_are_parsed(mock_api) -> None:
    """The live/sales detail shape: code, field, allowed_values parse out; the
    raw details stay intact."""
    details = {
        "code": "unsupported_market",
        "field": "path",
        "allowed_values": ["csfloat", "steam", "youpin"],
        "hint": "extra keys stay in details",
    }
    mock_api.get(P_HEALTH).mock(
        return_value=httpx.Response(
            404,
            json={
                "error": "not_found",
                "message": "Unsupported marketplace",
                "request_id": "rid-1",
                "details": details,
            },
        )
    )
    with make_client(max_retries=0) as c:
        with pytest.raises(NotFoundError) as ei:
            c.health()

    err = ei.value
    assert err.code == "not_found"
    assert err.details == details
    assert err.details_code == "unsupported_market"
    assert err.field == "path"
    assert err.allowed_values == ["csfloat", "steam", "youpin"]


@pytest.mark.parametrize("details", [["a", "b"], "text", 7, None])
def test_non_object_details_are_kept_raw(mock_api, details) -> None:
    mock_api.get(P_HEALTH).mock(
        return_value=httpx.Response(
            400, json={"error": "validation_error", "message": "m", "details": details}
        )
    )
    with make_client(max_retries=0) as c:
        with pytest.raises(ValidationError) as ei:
            c.health()
    err = ei.value
    assert err.details == details
    assert err.details_code is None
    assert err.field is None
    assert err.allowed_values is None


def test_mistyped_detail_fields_are_ignored(mock_api) -> None:
    mock_api.get(P_HEALTH).mock(
        return_value=httpx.Response(
            400,
            json={
                "error": "validation_error",
                "message": "m",
                "details": {"code": 3, "field": "", "allowed_values": "a,b"},
            },
        )
    )
    with make_client(max_retries=0) as c:
        with pytest.raises(ValidationError) as ei:
            c.health()
    assert ei.value.details_code is None
    assert ei.value.field is None
    assert ei.value.allowed_values is None


def test_non_json_body_synthesizes_fields(mock_api) -> None:
    mock_api.get(P_HEALTH).mock(
        return_value=httpx.Response(500, text="<html>upstream exploded</html>")
    )
    with make_client(max_retries=0) as c:
        with pytest.raises(ServerError) as ei:
            c.health()

    err = ei.value
    assert err.status == 500
    assert err.code is None
    assert err.message == "HTTP 500"
    assert err.request_id is None
    assert err.details is None


def test_request_id_falls_back_to_header(mock_api) -> None:
    """A body without ``request_id`` takes it from ``X-Request-ID``."""
    mock_api.get(P_HEALTH).mock(
        return_value=httpx.Response(
            502,
            headers={"X-Request-ID": "hdr-rid"},
            text="bad gateway from the proxy",
        )
    )
    with make_client(max_retries=0) as c:
        with pytest.raises(ServerError) as ei:
            c.health()
    assert ei.value.request_id == "hdr-rid"


def test_body_request_id_wins_over_header(mock_api) -> None:
    mock_api.get(P_HEALTH).mock(
        return_value=httpx.Response(
            404,
            headers={"X-Request-ID": "hdr-rid"},
            json={"error": "not_found", "message": "nope", "request_id": "body-rid"},
        )
    )
    with make_client(max_retries=0) as c:
        with pytest.raises(NotFoundError) as ei:
            c.health()
    assert ei.value.request_id == "body-rid"


def test_rate_limit_carries_retry_after_seconds(mock_api) -> None:
    mock_api.get(P_HEALTH).mock(
        return_value=httpx.Response(
            429,
            headers={"Retry-After": "42"},
            json={"error": "rate_limited", "message": "rate limited"},
        )
    )
    with make_client(max_retries=0) as c:
        with pytest.raises(RateLimitError) as ei:
            c.health()
    assert ei.value.retry_after == 42.0


def test_retry_after_http_date_header(mock_api) -> None:
    when = formatdate(timeval=time.time() + 30, usegmt=True)
    mock_api.get(P_HEALTH).mock(
        return_value=httpx.Response(
            503,
            headers={"Retry-After": when},
            json={"error": "service_unavailable", "message": "busy"},
        )
    )
    with make_client(max_retries=0) as c:
        with pytest.raises(ServerError) as ei:
            c.health()
    assert ei.value.retry_after is not None
    assert 28.0 <= ei.value.retry_after <= 31.0


def test_retry_after_ignores_details(mock_api) -> None:
    """R21: ``retry_after`` comes from the header only, never ``details.retry_after_seconds``."""
    mock_api.get(P_HEALTH).mock(
        return_value=httpx.Response(
            502,
            json={
                "error": "upstream_error",
                "message": "worker failed",
                "details": {"code": "upstream_error", "retry_after_seconds": 9},
            },
        )
    )
    with make_client(max_retries=0) as c:
        with pytest.raises(ServerError) as ei:
            c.health()
    assert ei.value.retry_after is None
    assert ei.value.details_code == "upstream_error"


def test_retry_after_header_wins_over_details(mock_api) -> None:
    mock_api.get(P_HEALTH).mock(
        return_value=httpx.Response(
            429,
            headers={"Retry-After": "3"},
            json={
                "error": "rate_limited",
                "message": "slow down",
                "details": {"retry_after_seconds": 9},
            },
        )
    )
    with make_client(max_retries=0) as c:
        with pytest.raises(RateLimitError) as ei:
            c.health()
    assert ei.value.retry_after == 3


def test_allowed_values_fall_back_to_details_allowed(mock_api) -> None:
    """R21: history and archive validators send ``details.allowed``."""
    mock_api.post("/v1/prices/history").mock(
        return_value=httpx.Response(
            400,
            headers={"X-Request-ID": "val-1"},
            json={
                "error": "validation_error",
                "message": "invalid interval",
                "details": {"code": "invalid_value", "field": "interval", "allowed": ["1h", "1d"]},
            },
        )
    )
    with make_client() as c:
        with pytest.raises(ValidationError) as ei:
            c.prices.history(["AK-47 | Redline (Field-Tested)"], start="2026-11-01", interval="2h")  # type: ignore[arg-type]
    assert ei.value.allowed_values == ["1h", "1d"]
    assert ei.value.field == "interval"
    assert ei.value.request_id == "val-1"


def test_str_contains_status_and_code(mock_api) -> None:
    mock_api.get(P_HEALTH).mock(
        return_value=httpx.Response(
            403,
            json={
                "error": "forbidden",
                "message": "Your plan only has access to latest endpoints.",
            },
        )
    )
    with make_client(max_retries=0) as c:
        with pytest.raises(PermissionDeniedError) as ei:
            c.health()
    rendered = str(ei.value)
    assert "403" in rendered
    assert "forbidden" in rendered


# --------------------------------------------------------------------------- #
# TransportError: retry exhaustion + malformed 2xx bodies                      #
# --------------------------------------------------------------------------- #


def test_network_error_exhaustion_raises_transport_error(mock_api) -> None:
    """All attempts failing with a network error raises TransportError."""
    route = mock_api.get(P_HEALTH).mock(side_effect=httpx.ConnectError("boom"))

    with make_client(max_retries=2, sleep=lambda _s: None) as c:
        with pytest.raises(TransportError) as ei:
            c.health()

    err = ei.value
    assert isinstance(err, ApiError)
    assert err.status is None
    assert err.code is None
    assert "ConnectError" in err.message
    assert isinstance(err.__cause__, httpx.ConnectError)
    assert route.call_count == 3  # max_retries + 1 total sends


def test_malformed_2xx_body_raises_transport_error(mock_api) -> None:
    """A 200 whose body is not valid JSON raises TransportError, unretried."""
    route = mock_api.get(P_HEALTH).mock(
        return_value=httpx.Response(
            200, text="{not json", headers={"Content-Type": "application/json"}
        )
    )

    with make_client(max_retries=2) as c:
        with pytest.raises(TransportError) as ei:
            c.health()

    assert ei.value.status is None
    assert isinstance(ei.value.__cause__, ValueError)
    assert route.call_count == 1


def test_corrupt_gzip_body_raises_transport_error(mock_api) -> None:
    """R14: a 2xx body that fails to decompress is a TransportError and is not retried."""
    route = mock_api.get(P_HEALTH).mock(
        side_effect=lambda request: httpx.Response(
            200, stream=httpx.ByteStream(b"not gzip"), headers={"Content-Encoding": "gzip"}
        )
    )

    with make_client(max_retries=1, sleep=lambda _s: None) as c:
        with pytest.raises(TransportError, match="decompress"):
            c.health()

    assert route.call_count == 1


def test_corrupt_gzip_error_body_maps_by_status() -> None:
    """A non-2xx body that fails to decompress still maps (and retries) by status.

    A plain MockTransport, not respx: respx reads the body before the client
    sees the status, a real connection does not.
    """
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(
            503, stream=httpx.ByteStream(b"not gzip"), headers={"Content-Encoding": "gzip"}
        )

    http = httpx.Client(transport=httpx.MockTransport(handler))
    with make_client(http_client=http, max_retries=1, sleep=lambda _s: None) as c:
        with pytest.raises(ServerError) as ei:
            c.health()
    http.close()
    assert ei.value.code is None
    assert len(calls) == 2


def test_network_error_while_reading_body_is_retried(mock_api) -> None:
    """R14: a network failure while reading the body is retried."""

    class Broken(httpx.SyncByteStream):
        def __iter__(self):  # type: ignore[override]
            raise httpx.ReadError("connection reset mid-body")

    route = mock_api.get(P_HEALTH).mock(
        side_effect=[
            httpx.Response(200, stream=Broken()),
            httpx.Response(200, json=load("health.json")),
        ]
    )
    sleeps: list[float] = []
    with make_client(sleep=sleeps.append) as c:
        assert c.health().status == "up"
    assert route.call_count == 2
    assert len(sleeps) == 1


def test_response_that_does_not_match_the_model_is_a_transport_error(mock_api) -> None:
    body = {"status": "up", "sources": ["not", "a", "map"]}
    mock_api.get(P_HEALTH).mock(return_value=httpx.Response(200, json=body))
    with make_client() as c:
        with pytest.raises(TransportError, match="does not match HealthResponse"):
            c.health()


def test_response_missing_a_required_field_parses(mock_api) -> None:
    """Python matches Go and TypeScript: a missing field never fails a 2xx body."""
    mock_api.get(P_HEALTH).mock(return_value=httpx.Response(200, json={"status": "up"}))
    with make_client() as c:
        health = c.health()
    assert health.status == "up"
    assert health.sources == {}
    assert health.stats is None


def test_null_in_a_non_nullable_field_parses(mock_api) -> None:
    """A ``null`` the IR says never appears takes the field's default, as a
    missing key does (Go decodes it to a zero value, TypeScript keeps it)."""
    body = {
        "response_time": "t",
        "currency": "USD",
        "items": {"A": {"market_hash_name": None, "buff": {"ask": 1.5}}},
    }
    mock_api.post("/v1/prices/latest").mock(return_value=httpx.Response(200, json=body))
    with make_client() as c:
        latest = c.prices.latest(["A"])
    assert latest.items["A"].market_hash_name is None
    assert latest.items["A"].buff is not None and latest.items["A"].buff.ask == 1.5


def test_wrong_typed_value_still_raises(mock_api) -> None:
    body = {"response_time": "t", "currency": "USD", "items": {"A": {"market_hash_name": 5}}}
    mock_api.post("/v1/prices/latest").mock(return_value=httpx.Response(200, json=body))
    with make_client(max_retries=0) as c:
        with pytest.raises(TransportError, match="does not match LatestPricesResponse"):
            c.prices.latest(["A"])


@pytest.mark.parametrize("body", [b"", b"[]", b"null", b"42"])
def test_non_object_2xx_body_raises_transport_error(mock_api, body) -> None:
    """A 2xx body that is empty or not a JSON object is malformed; it must not
    validate into an empty response."""
    mock_api.get(P_HEALTH).mock(
        return_value=httpx.Response(200, content=body, headers={"Content-Type": "application/json"})
    )

    with make_client(max_retries=0) as c:
        with pytest.raises(TransportError):
            c.health()


def test_transport_error_str_has_no_status() -> None:
    err = TransportError("ConnectError: boom")
    assert str(err) == "ConnectError: boom"
    assert err.code is None
    assert err.retry_after is None
    assert err.details is None


# --------------------------------------------------------------------------- #
# parse_retry_after and backoff_delay                                          #
# --------------------------------------------------------------------------- #

NOW = 1_800_000_000.0  # a fixed epoch second


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("0", 0),
        ("120", 120),
        (" 7 ", 7),
        ("1.5", None),
        (formatdate(timeval=NOW + 45, usegmt=True), 45),
        (formatdate(timeval=NOW - 45, usegmt=True), 0),
        ("-1", None),
        ("soon", None),
        ("", None),
        ("inf", None),
        ("nan", None),
        (None, None),
    ],
)
def test_parse_retry_after(value, expected) -> None:
    assert parse_retry_after(value, now=NOW) == expected


def test_backoff_delay_uses_full_jitter(monkeypatch) -> None:
    monkeypatch.setattr("cs2sh._transport.random.random", lambda: 0.5)
    assert backoff_delay(0) == 0.25
    assert backoff_delay(1) == 0.5
    assert backoff_delay(2) == 1.0


def test_backoff_curve_is_capped(monkeypatch) -> None:
    monkeypatch.setattr("cs2sh._transport.random.random", lambda: 1.0)
    assert backoff_delay(3) == 4.0
    assert backoff_delay(4) == 8.0
    assert backoff_delay(10) == 8.0
