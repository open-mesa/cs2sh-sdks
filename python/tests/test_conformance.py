"""Conformance runner: every case in ``../conformance/cases`` on both clients.

The case format and the rules it checks are in ``conformance/README.md``. Each
case runs against the real :class:`~cs2sh.Client` and :class:`~cs2sh.AsyncClient`
with an ``httpx.MockTransport`` serving the canned responses in order, a
recording ``sleep`` and a fixed ``clock``. A request beyond the canned list
fails the case. ``rows`` mode passes the call's result to :func:`~cs2sh.to_rows`
and :func:`~cs2sh.to_csv` (R29-R31).
"""

from __future__ import annotations

import gzip
import json
from collections.abc import AsyncIterator, Iterator
from datetime import datetime
from pathlib import Path
from typing import Any, Optional
from urllib.parse import parse_qsl

import httpx
import pytest
from pydantic import BaseModel

from cs2sh import (
    ApiError,
    AsyncClient,
    AuthenticationError,
    Client,
    NotFoundError,
    PermissionDeniedError,
    RateLimitError,
    ServerError,
    TransportError,
    UsageError,
    ValidationError,
    to_csv,
    to_rows,
)
from cs2sh._spec import OPERATIONS

ROOT = Path(__file__).resolve().parent.parent
CASES_DIR = ROOT.parent / "conformance" / "cases"
FIXTURES = Path(__file__).parent / "fixtures"
BASE_URL = "https://conformance.test"

CASES = sorted(CASES_DIR.glob("*.json"))

#: Cases this SDK does not run, each with the reason (reported to the coordinator).
SKIPS: dict[str, str] = {}

ERROR_CLASSES: dict[str, type[BaseException]] = {
    "validation": ValidationError,
    "auth": AuthenticationError,
    "forbidden": PermissionDeniedError,
    "not_found": NotFoundError,
    "rate_limited": RateLimitError,
    "server": ServerError,
    "api": ApiError,
    "transport": TransportError,
    "usage": UsageError,
}


# --------------------------------------------------------------------------- #
# Case loading and substitutions                                               #
# --------------------------------------------------------------------------- #


def _items(spec: dict[str, Any]) -> list[str]:
    width = spec.get("width", 0)
    return [
        f"{spec['prefix']}{str(index).zfill(width)}"
        for index in range(spec["start"], spec["start"] + spec["count"])
    ]


def _fixture_value(spec: dict[str, Any]) -> Any:
    value: Any = json.loads((FIXTURES / spec["file"]).read_text(encoding="utf-8"))
    for key in spec["path"]:
        value = value[key]
    return value


def expand(value: Any) -> Any:
    """Apply ``$items`` (spliced inside a list) and ``$fixture`` substitutions."""
    if isinstance(value, list):
        out: list[Any] = []
        for element in value:
            if isinstance(element, dict) and set(element) == {"$items"}:
                out.extend(_items(element["$items"]))
            else:
                out.append(expand(element))
        return out
    if isinstance(value, dict):
        if set(value) == {"$items"}:
            return _items(value["$items"])
        if set(value) == {"$fixture"}:
            return _fixture_value(value["$fixture"])
        return {key: expand(item) for key, item in value.items()}
    return value


def load_case(path: Path) -> dict[str, Any]:
    case = json.loads(path.read_text(encoding="utf-8"))
    assert case["id"] == path.stem
    return case


# --------------------------------------------------------------------------- #
# Mock server                                                                  #
# --------------------------------------------------------------------------- #


class Server:
    """Serves the case's responses in order, one per request, and records requests."""

    def __init__(self, responses: list[dict[str, Any]]) -> None:
        self.responses = responses
        self.requests: list[httpx.Request] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        request.read()
        self.requests.append(request)
        index = len(self.requests) - 1
        if index >= len(self.responses):
            raise AssertionError(
                f"request #{index + 1} beyond the canned responses: {request.method} {request.url}"
            )
        spec = self.responses[index]
        if "transport_error" in spec:
            raise httpx.ConnectError(spec["transport_error"], request=request)
        status = spec.get("status", 200)
        headers = dict(spec.get("headers", {}))
        if "body" in spec:
            body = json.dumps(spec["body"]).encode("utf-8")
            headers.setdefault("Content-Type", "application/json")
        elif "body_fixture" in spec:
            body = (FIXTURES / spec["body_fixture"]).read_bytes()
            headers.setdefault("Content-Type", "application/json")
        elif "body_text" in spec:
            body = spec["body_text"].encode("utf-8")
        else:
            body = b""
        encoding = spec.get("encoding", "gzip" if 200 <= status < 300 else "identity")
        if encoding == "gzip":
            body = gzip.compress(body)
            headers["Content-Encoding"] = "gzip"
        elif encoding == "corrupt_gzip":
            headers["Content-Encoding"] = "gzip"
        # A stream, not content=: httpx decodes on read, as on a real connection.
        return httpx.Response(status, headers=headers, stream=httpx.ByteStream(body))


# --------------------------------------------------------------------------- #
# Comparison helpers                                                           #
# --------------------------------------------------------------------------- #


def json_equal(got: Any, want: Any) -> bool:
    """Deep JSON equality; numbers compare numerically, booleans only with booleans."""
    if isinstance(got, bool) or isinstance(want, bool):
        return isinstance(got, bool) and isinstance(want, bool) and got == want
    if isinstance(got, (int, float)) and isinstance(want, (int, float)):
        return got == want
    if isinstance(got, dict) and isinstance(want, dict):
        return got.keys() == want.keys() and all(json_equal(got[k], want[k]) for k in want)
    if isinstance(got, list) and isinstance(want, list):
        return len(got) == len(want) and all(json_equal(a, b) for a, b in zip(got, want))
    return bool(got == want)


def dump(value: Any) -> Any:
    """The result serialized back to JSON with wire names, unknown fields included."""
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json", by_alias=True, exclude_unset=True)
    if isinstance(value, list):
        return [dump(item) for item in value]
    return value


def resolve(value: Any, path: list[Any]) -> tuple[bool, Any]:
    for key in path:
        if isinstance(key, int) and isinstance(value, list) and 0 <= key < len(value):
            value = value[key]
        elif isinstance(key, str) and isinstance(value, dict) and key in value:
            value = value[key]
        else:
            return False, None
    return True, value


CHECK_KINDS = frozenset({"equals", "count", "present", "integer_text"})
ERROR_KEYS = frozenset(
    {"class", "status", "code", "message", "request_id", "details_code", "field"}
    | {"allowed_values", "retry_after", "partial"}
)


def check_result(result: Any, checks: list[dict[str, Any]], label: str) -> None:
    data = dump(result)
    for check in checks:
        found, value = resolve(data, check["path"])
        where = f"{label} {check['path']}"
        kinds = set(check) - {"path"}
        assert kinds and kinds <= CHECK_KINDS, f"{where}: malformed check {check}"
        if "equals" in check:
            want = expand(check["equals"])
            assert found and json_equal(value, want), f"{where}: got {value!r}, want {want!r}"
        if "count" in check:
            assert found and isinstance(value, (list, dict)), f"{where}: no array or object"
            assert len(value) == check["count"], (
                f"{where}: count {len(value)}, want {check['count']}"
            )
        if "present" in check:
            present = found and value is not None
            assert present == check["present"], f"{where}: present={present}"
        if "integer_text" in check:
            assert found and isinstance(value, int) and not isinstance(value, bool), where
            assert str(value) == check["integer_text"], (
                f"{where}: {value} != {check['integer_text']}"
            )


def flatten(result: Any) -> tuple[list[dict[str, Any]], str]:
    """``rows`` mode: the flattener's rows and the CSV text (a usage error raises here)."""
    return to_rows(result), to_csv(result)


def check_rows(outcome: tuple[list[dict[str, Any]], str], want: dict[str, Any]) -> None:
    rows, text = outcome
    assert len(rows) == want["count"], f"rows: {len(rows)}, want {want['count']}"
    assert text.endswith("\r\n"), f"CSV does not end with CRLF: {text[-20:]!r}"
    lines = text[: -len("\r\n")].split("\r\n")
    assert len(lines) == want["count"] + 1, f"CSV lines: {len(lines)}, want {want['count'] + 1}"
    for index, line in want.get("lines", {}).items():
        got = lines[int(index)]
        assert got == line, f"CSV line {index}:\n got  {got!r}\n want {line!r}"


def check_requests(case: dict[str, Any], server: Server, effective_key: Optional[str]) -> None:
    expected = expand(case["expect"]["requests"])
    got = server.requests
    summary = [f"{r.method} {r.url}" for r in got]
    assert len(got) == len(expected), f"{len(got)} requests, want {len(expected)}: {summary}"
    op = OPERATIONS.get(case["operation"])
    auth = op.auth if op is not None else True
    for index, (request, want) in enumerate(zip(got, expected)):
        where = f"request #{index + 1}"
        assert request.method == want["method"], where
        assert request.url.path == want["path"], f"{where}: path {request.url.path}"
        pairs = sorted(parse_qsl(request.url.query.decode("ascii"), keep_blank_values=True))
        want_pairs = [tuple(pair) for pair in want.get("query", [])]
        assert pairs == want_pairs, f"{where}: query {pairs}, want {want_pairs}"
        if not want_pairs:
            assert request.url.query == b"", f"{where}: unexpected query string"
        if "json" in want:
            body = json.loads(request.content)
            assert json_equal(body, want["json"]), f"{where}: body {body}, want {want['json']}"
            assert request.headers.get("Content-Type") == "application/json", where
        else:
            assert request.content == b"", f"{where}: unexpected body {request.content!r}"
        for name, value in want.get("headers", {}).items():
            assert request.headers.get(name) == value, f"{where}: header {name}"
        absent = want.get("headers_absent", [])
        for name in absent:
            assert name not in request.headers, f"{where}: header {name} present"
        assert request.headers.get("Accept-Encoding") == "gzip", where
        if auth and "Authorization" not in absent:
            assert request.headers.get("Authorization") == f"Bearer {effective_key}", where


def check_meta(result: Any, checks: dict[str, Any]) -> None:
    meta = result.meta
    for key, want in checks.items():
        got = getattr(meta, key)
        if want is None:
            assert got is None, f"meta.{key}: {got!r}, want null"
        else:
            assert got is not None and json_equal(got, want), f"meta.{key}: {got!r}, want {want!r}"


def check_error(err: BaseException, want: dict[str, Any]) -> None:
    assert set(want) <= ERROR_KEYS, f"unknown expect.error keys {sorted(set(want) - ERROR_KEYS)}"
    cls = ERROR_CLASSES[want["class"]]
    if want["class"] == "api":
        assert type(err) is ApiError, f"error {type(err).__name__}, want ApiError"
    else:
        assert isinstance(err, cls), f"error {type(err).__name__}: {err}, want {cls.__name__}"
    for key in ("status", "code", "message", "request_id", "details_code", "field"):
        if key in want:
            got = getattr(err, key)
            assert json_equal(got, want[key]), f"error.{key}: {got!r}, want {want[key]!r}"
    for key in ("retry_after", "allowed_values"):
        if key in want:
            got = getattr(err, key)
            ok = got is None if want[key] is None else json_equal(got, want[key])
            assert ok, f"error.{key}: {got!r}, want {want[key]!r}"
    if "partial" in want:
        partial = getattr(err, "partial", None)
        if want["partial"] is None:
            assert partial is None, f"error.partial: {partial!r}, want null"
        else:
            assert partial is not None, "error.partial is null"
            check_result(partial, want["partial"], "partial")


def check_sleeps(sleeps: list[float], expected: list[dict[str, Any]]) -> None:
    assert len(sleeps) == len(expected), f"sleeps {sleeps}, want {expected}"
    for got, want in zip(sleeps, expected):
        if "seconds" in want:
            assert got == want["seconds"], f"sleep {got}, want {want['seconds']}"
        else:
            assert want["min"] <= got <= want["max"], f"sleep {got} outside {want}"


# --------------------------------------------------------------------------- #
# Client setup                                                                 #
# --------------------------------------------------------------------------- #


def client_options(
    case: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> tuple[dict[str, Any], Optional[str]]:
    config = case.get("client", {})
    api_key = config.get("api_key", "test-key")
    env = config.get("env", {})
    monkeypatch.delenv("CS2SH_API_KEY", raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    options: dict[str, Any] = {"api_key": api_key, "base_url": BASE_URL}
    if "max_retries" in config:
        options["max_retries"] = config["max_retries"]
    if "retry_after_cap_seconds" in config:
        options["max_retry_after"] = config["retry_after_cap_seconds"]
    now = config.get("now")
    if now is not None:
        instant = datetime.fromisoformat(now.replace("Z", "+00:00")).timestamp()
        options["clock"] = lambda: instant
    effective = api_key or env.get("CS2SH_API_KEY") or None
    return options, effective


def target(client: Any, op_id: str) -> Any:
    obj = client
    for part in op_id.split("."):
        obj = getattr(obj, part)
    return obj


def take_sync(iterator: Iterator[Any], take: Optional[int]) -> list[Any]:
    out: list[Any] = []
    for element in iterator:
        out.append(element)
        if take is not None and len(out) >= take:
            break
    close = getattr(iterator, "close", None)
    if close is not None:
        close()
    return out


async def take_async(iterator: AsyncIterator[Any], take: Optional[int]) -> list[Any]:
    out: list[Any] = []
    async for element in iterator:
        out.append(element)
        if take is not None and len(out) >= take:
            break
    close = getattr(iterator, "aclose", None)
    if close is not None:
        await close()
    return out


def verify(
    case: dict[str, Any],
    server: Server,
    sleeps: list[float],
    effective: Optional[str],
    outcome: tuple[Any, Optional[BaseException]],
) -> None:
    result, error = outcome
    expect = case["expect"]
    if "error" in expect:
        assert error is not None, f"expected {expect['error']['class']} error, got a result"
        check_error(error, expand(expect["error"]))
    else:
        if error is not None:
            raise error
        if case.get("mode", "call") == "rows":
            check_rows(result, expect["rows"])
        else:
            check_result(result, expect.get("result", []), "result")
        if "meta" in expect and case.get("mode", "call") in ("call", "follow"):
            check_meta(result, expect["meta"])
    check_requests(case, server, effective)
    check_sleeps(sleeps, expect.get("sleeps", []))


def _case_param(path: Path) -> Any:
    marks = [pytest.mark.skip(reason=SKIPS[path.stem])] if path.stem in SKIPS else []
    return pytest.param(path, id=path.stem, marks=marks)


CASE_PARAMS = [_case_param(path) for path in CASES]


def test_every_case_is_loaded() -> None:
    assert len(CASES) >= 100, f"only {len(CASES)} conformance cases found in {CASES_DIR}"


@pytest.mark.parametrize("path", CASE_PARAMS)
def test_sync(path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    case = load_case(path)
    server = Server(expand(case["responses"]))
    options, effective = client_options(case, monkeypatch)
    sleeps: list[float] = []
    http = httpx.Client(transport=httpx.MockTransport(server.handle))
    client = Client(http_client=http, sleep=sleeps.append, **options)
    params = expand(case.get("params", {}))
    mode = case.get("mode", "call")
    result: Any = None
    error: Optional[BaseException] = None
    try:
        if mode == "follow":
            result = client.live.follow(params)
        elif mode == "pages":
            result = take_sync(target(client, case["operation"]).pages(**params), case.get("take"))
        elif mode == "iter":
            result = take_sync(target(client, case["operation"]).iter(**params), case.get("take"))
        elif mode == "rows":
            result = flatten(target(client, case["operation"])(**params))
        else:
            result = target(client, case["operation"])(**params)
    except (ApiError, UsageError) as exc:
        error = exc
    finally:
        http.close()
    verify(case, server, sleeps, effective, (result, error))


@pytest.mark.parametrize("path", CASE_PARAMS)
async def test_async(path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    case = load_case(path)
    server = Server(expand(case["responses"]))
    options, effective = client_options(case, monkeypatch)
    sleeps: list[float] = []

    async def sleep(seconds: float) -> None:
        sleeps.append(seconds)

    http = httpx.AsyncClient(transport=httpx.MockTransport(server.handle))
    client = AsyncClient(http_client=http, sleep=sleep, **options)
    params = expand(case.get("params", {}))
    mode = case.get("mode", "call")
    result: Any = None
    error: Optional[BaseException] = None
    try:
        if mode == "follow":
            result = await client.live.follow(params)
        elif mode == "pages":
            pages = target(client, case["operation"]).pages(**params)
            result = await take_async(pages, case.get("take"))
        elif mode == "iter":
            rows = target(client, case["operation"]).iter(**params)
            result = await take_async(rows, case.get("take"))
        elif mode == "rows":
            result = flatten(await target(client, case["operation"])(**params))
        else:
            result = await target(client, case["operation"])(**params)
    except (ApiError, UsageError) as exc:
        error = exc
    finally:
        await http.aclose()
    verify(case, server, sleeps, effective, (result, error))
