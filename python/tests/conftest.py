"""Shared test fixtures, fixture-file loaders, and respx/client factories.

This module is the single seam the test suite relies on:

* :data:`FIXTURES` points at the golden API responses copied verbatim from
  ``../shared/fixtures``.
* :func:`load` reads a fixture into a ``dict``; :func:`gz` gzip-compresses an
  object the way the live API encodes ``2xx`` ``/v1`` bodies.
* :func:`json_path`, :func:`assert_at`, and :func:`assert_absent_at` assert the
  model-field-to-JSON-key *relationship* instead of a captured number, so the
  suite survives a fixture recapture. :func:`raw_best_ask` / :func:`raw_best_bid`
  recompute the expected best-price winner straight from the raw JSON.
* :func:`make_client` / :func:`make_async_client` build sync/async clients
  pointed at the respx-mocked test host (``https://api.test``); the ``client``
  / ``async_client`` pytest fixtures wrap them with proper teardown.
* :func:`mock_api` yields a respx router scoped to the test host so routes can
  be registered with relative paths.

Test modules import the helpers directly (``from conftest import load, gz``);
pytest prepends the ``tests`` directory to ``sys.path`` so this resolves.
"""

from __future__ import annotations

import gzip
import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any, get_args

import httpx
import pytest
import respx

from cs2sh import AsyncClient, Client, Source

#: Sources in spec order and the subset with a bid.
ALL_SOURCES: tuple[str, ...] = get_args(Source)
BID_SOURCES: tuple[str, ...] = tuple(
    name for name in ALL_SOURCES if name not in ("skinport", "lisskins")
)

# --------------------------------------------------------------------------- #
# Constants                                                                    #
# --------------------------------------------------------------------------- #

#: Directory holding the golden fixtures (copied verbatim from shared/fixtures).
FIXTURES = Path(__file__).parent / "fixtures"

#: Host respx mounts. The SDK hard-defaults to https://api.cs2.sh, so tests must
#: always pass ``base_url`` explicitly to route traffic here.
BASE_URL = "https://api.test"

#: A syntactically valid paid key prefix (``cs2_``); the SDK never validates the
#: prefix client-side, so the server (here: respx) decides acceptance.
API_KEY = "cs2_test"


# --------------------------------------------------------------------------- #
# Fixture-file helpers                                                         #
# --------------------------------------------------------------------------- #


def load(name: str) -> dict[str, Any]:
    """Load and JSON-decode the fixture file ``name`` from :data:`FIXTURES`."""
    with (FIXTURES / name).open(encoding="utf-8") as fh:
        return json.load(fh)


def gz(obj: Any) -> bytes:
    """Gzip-compress ``obj`` as the API encodes successful ``/v1`` bodies."""
    return gzip.compress(json.dumps(obj).encode("utf-8"))


def gzip_response(
    obj: Any,
    *,
    status: int = 200,
    headers: dict[str, str] | None = None,
) -> httpx.Response:
    """Build a gzipped ``httpx.Response`` (``Content-Encoding: gzip``).

    Used to prove the SDK transparently decompresses real API payloads. httpx
    auto-decodes the body when the ``Content-Encoding`` header is present.
    """
    merged = {"Content-Encoding": "gzip", "Content-Type": "application/json"}
    if headers:
        merged.update(headers)
    return httpx.Response(status, content=gz(obj), headers=merged)


def envelope(**fields: Any) -> dict[str, Any]:
    """A realistic 2xx body for any item-map endpoint (latest, history, archive, liquidity).

    Models accept a body missing any field, so this only keeps hand-built
    bodies close to the wire: the superset of the top-level fields those
    responses carry. A model keeps the ones it does not declare as extras.
    """
    body: dict[str, Any] = {
        "response_time": "2026-11-30T12:00:00Z",
        "currency": "USD",
        "start": "2026-11-01T00:00:00Z",
        "end": "2026-11-30T00:00:00Z",
        "interval": "1d",
        "run_date": "2026-11-30",
        "items": {},
    }
    body.update(fields)
    return body


# --------------------------------------------------------------------------- #
# Raw-JSON relationship assertions                                             #
# --------------------------------------------------------------------------- #
#
# Fixtures are recaptured from the live API, so every hard-coded price and
# timestamp in a test is a landmine. These helpers let a test assert the
# mapping -- "this model field carries the value at this JSON key" -- which
# stays true no matter what the next capture contains. They mirror the Go SDK's
# ``fixtureJSON`` / ``jsonPath`` / ``wantFloatAt`` / ``wantAbsentAt``.


def json_path(root: Any, path: str) -> Any:
    """Return the value at dot-separated ``path`` in ``root``, else ``None``.

    A missing segment and an explicit JSON ``null`` are both reported as
    ``None``. Keys containing a dot are not supported.
    """
    current: Any = root
    for key in path.split("."):
        if not isinstance(current, Mapping) or key not in current:
            return None
        current = current[key]
    return current


def fixture_at(name: str, path: str) -> Any:
    """Load fixture ``name`` and return the raw JSON value at ``path``."""
    return json_path(load(name), path)


def assert_at(got: Any, root: Any, path: str) -> None:
    """Assert a parsed model field equals the raw JSON value at ``path``.

    Fails when the fixture omits ``path`` or holds ``null``, so a recapture
    that drops the key surfaces as a failure rather than a silent pass.
    """
    want = json_path(root, path)
    assert want is not None, f"fixture path {path!r} is absent or null"
    assert got == want, f"{path}: parsed {got!r}, fixture has {want!r}"


def assert_absent_at(got: Any, root: Any, path: str) -> None:
    """Assert the fixture omits ``path`` (or holds ``null``) and ``got`` is ``None``."""
    want = json_path(root, path)
    assert want is None, f"fixture path {path!r} is present ({want!r}); assertion assumes absence"
    assert got is None, f"expected None for absent fixture path {path!r}, got {got!r}"


def raw_sources(carrier: Mapping[str, Any]) -> dict[str, Mapping[str, Any]]:
    """Return the per-source objects present on a raw item/variant, by name.

    Base items are dense and variants are sparse, and which sources appear on a
    variant changes as collection coverage changes, so tests derive the set
    instead of freezing a list.
    """
    out: dict[str, Mapping[str, Any]] = {}
    for name in ALL_SOURCES:
        src = carrier.get(name)
        if isinstance(src, Mapping):
            out[name] = src
    return out


def raw_best_ask(carrier: Mapping[str, Any]) -> tuple[str, Mapping[str, Any]] | None:
    """Recompute the lowest-``ask`` winner from raw JSON: ``(source, source_obj)``.

    Scans the sources in canonical order; ties keep the first, matching
    :func:`cs2sh.best_ask_entry`. ``None`` when no source carries an ask.
    """
    best: tuple[str, Mapping[str, Any]] | None = None
    for name, src in raw_sources(carrier).items():
        ask = src.get("ask")
        if name == "csmoney_trade" or ask is None:
            continue
        if best is None or ask < best[1]["ask"]:
            best = (name, src)
    return best


def raw_best_bid(carrier: Mapping[str, Any]) -> tuple[str, Mapping[str, Any]] | None:
    """Recompute the highest-``bid`` winner over the bid-bearing sources only.

    Skips ask-only sources (``BID_SOURCES`` is the vocabulary); ties keep the
    first, matching :func:`cs2sh.best_bid_entry`. ``None`` when no bid-bearing
    source carries a bid.
    """
    best: tuple[str, Mapping[str, Any]] | None = None
    for name in BID_SOURCES:
        src = carrier.get(name)
        if name == "csmoney_trade" or not isinstance(src, Mapping) or src.get("bid") is None:
            continue
        if best is None or src["bid"] > best[1]["bid"]:
            best = (name, src)
    return best


# --------------------------------------------------------------------------- #
# Client factories                                                            #
# --------------------------------------------------------------------------- #


def make_client(**kwargs: Any) -> Client:
    """Construct a sync client pointed at the respx test host.

    Accepts overrides (e.g. ``max_retries=0`` to disable retry/backoff in error
    tests, or ``http_client=...`` to inject a shared transport).
    """
    kwargs.setdefault("api_key", API_KEY)
    kwargs.setdefault("base_url", BASE_URL)
    return Client(**kwargs)


def make_async_client(**kwargs: Any) -> AsyncClient:
    """Construct an async client pointed at the respx test host."""
    kwargs.setdefault("api_key", API_KEY)
    kwargs.setdefault("base_url", BASE_URL)
    return AsyncClient(**kwargs)


# --------------------------------------------------------------------------- #
# Pytest fixtures                                                              #
# --------------------------------------------------------------------------- #


@pytest.fixture
def mock_api() -> Any:
    """A respx router scoped to :data:`BASE_URL`.

    ``assert_all_mocked=True`` makes any unexpected request raise, catching
    routing bugs; ``assert_all_called=False`` allows registering more routes
    than a given test happens to exercise.
    """
    with respx.mock(
        base_url=BASE_URL,
        assert_all_called=False,
        assert_all_mocked=True,
    ) as router:
        yield router


@pytest.fixture
def client() -> Any:
    """A sync :class:`Client` with default retry config, auto-closed."""
    with make_client() as instance:
        yield instance


@pytest.fixture
async def async_client() -> Any:
    """An async :class:`AsyncClient`, auto-closed after the test."""
    instance = make_async_client()
    try:
        yield instance
    finally:
        await instance.aclose()
