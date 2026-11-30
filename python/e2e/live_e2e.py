#!/usr/bin/env python3
"""Read-only live probe of the Python SDK against api.cs2.sh.

Prints ``ok <name> <ms>ms`` per passing step, ``plan gated <name>`` when a
gated step is refused and ``CS2SH_ALLOW_PLAN_GATED=1``, and ``not deployed
<name>`` when a route that is not in the public API yet answers 404. Structured
live data calls run only when ``live.capabilities()`` succeeds, at most one per
market. Any other failure raises and exits non-zero.
"""

from __future__ import annotations

import os
import time
from collections.abc import Callable
from datetime import date, timedelta
from typing import Any, TypeVar, get_args

from cs2sh import (
    Client,
    LatestPricesResponse,
    NotFoundError,
    PermissionDeniedError,
    SchemaResponse,
    Source,
    to_csv,
    to_rows,
)

ITEM = "AK-47 | Redline (Field-Tested)"
DOPPLER = "★ Karambit | Doppler (Factory New)"
SOURCES: tuple[str, ...] = get_args(Source)

T = TypeVar("T")


def days_ago(n: int) -> str:
    return (date.today() - timedelta(days=n)).isoformat()


def step(
    name: str, fn: Callable[[], T], *, gated: bool = False, unreleased: bool = False
) -> T | None:
    started = time.monotonic()
    try:
        result = fn()
    except PermissionDeniedError:
        if gated and os.environ.get("CS2SH_ALLOW_PLAN_GATED") == "1":
            print(f"plan gated {name}")
            return None
        raise
    except NotFoundError as exc:
        if unreleased:
            print(f"not deployed {name} ({exc.code or exc.status})")
            return None
        raise
    print(f"ok {name} {int((time.monotonic() - started) * 1000)}ms")
    return result


def pick_regular_names(schema: SchemaResponse, count: int) -> list[str]:
    names: list[str] = []
    for name, item in schema.items.items():
        if item.variant is not None or " | Phase " in name or " | Ruby" in name:
            continue
        if not item.is_tradable:
            continue
        names.append(name)
        if len(names) >= count:
            break
    return names


def require_items(resp: Any, label: str) -> None:
    if not getattr(resp, "items", None):
        raise RuntimeError(f"{label} returned no items")


def require_currency(resp: Any, currency: str, label: str) -> None:
    if getattr(resp, "currency", None) != currency:
        raise RuntimeError(f"{label} returned currency {resp.currency!r}, want {currency!r}")


def require_sources_only(resp: LatestPricesResponse, keep: set[str], label: str) -> None:
    require_items(resp, label)
    for name, item in resp.items.items():
        extra = {src for src in SOURCES if getattr(item, src) is not None} - keep
        if extra:
            raise RuntimeError(f"{label}: {name} carries unrequested sources {sorted(extra)}")


def main() -> None:
    if not os.environ.get("CS2SH_API_KEY"):
        raise RuntimeError("CS2SH_API_KEY is required")

    large_dumps = os.environ.get("CS2SH_E2E_LARGE_DUMPS") != "0"
    chunking = os.environ.get("CS2SH_E2E_CHUNKING") != "0"

    with Client(requests_per_second=2) as client:
        step("health", lambda: Client().health())
        fx = step("fx", client.fx)
        if fx is None or fx.base != "USD" or "EUR" not in fx.rates:
            raise RuntimeError("fx response missing USD base or EUR rate")
        if fx.meta.status != 200 or "meta" in fx.model_dump():
            raise RuntimeError(f"fx meta wrong: {fx.meta!r}")
        schema = step("schema", client.with_options(timeout=120).schema)
        assert schema is not None
        if not schema.schema_version or not schema.items:
            raise RuntimeError("schema response missing catalog")

        sticker = schema.items.get("Sticker | 00 Nation (Glitter) | Rio 2022")
        if sticker and sticker.ids and sticker.ids.c5game != 1057744043233132544:
            raise RuntimeError(f"c5game id lost precision: {sticker.ids.c5game}")

        names = pick_regular_names(schema, 125 if chunking else 12)
        item = ITEM if ITEM in schema.items else names[0]
        doppler = DOPPLER if DOPPLER in schema.items else item
        start = days_ago(7)
        archive_start = days_ago(30)
        steam_archive_start = days_ago(365)

        step(
            "prices.latest filtered",
            lambda: require_items(
                client.prices.latest([item, doppler]),
                "prices.latest filtered",
            ),
        )

        def latest_eur_buff_steam() -> None:
            resp = client.prices.latest([item], sources=["buff", "steam"], currency="EUR")
            require_currency(resp, "EUR", "prices.latest EUR")
            require_sources_only(resp, {"buff", "steam"}, "prices.latest EUR")

        step("prices.latest currency+sources", latest_eur_buff_steam)

        if chunking:
            step("prices.latest chunked", lambda: client.prices.latest(names))

        if large_dumps:
            step(
                "prices.latest_all",
                lambda: require_items(client.prices.latest_all(), "prices.latest_all"),
            )
            step(
                "market.steam.latest",
                lambda: require_items(
                    client.market.steam.latest(),
                    "market.steam.latest",
                ),
            )

            def csfloat_latest_eur() -> None:
                resp = client.market.csfloat.latest(currency="EUR")
                require_items(resp, "market.csfloat.latest")
                require_currency(resp, "EUR", "market.csfloat.latest")

            step("market.csfloat.latest currency", csfloat_latest_eur, gated=True)

        step(
            "market.buff.latest",
            lambda: require_items(client.market.buff.latest(), "market.buff.latest"),
        )
        step(
            "prices.history",
            lambda: client.prices.history([item], start=start, interval="1d"),
            gated=True,
        )
        step(
            "market.buff.history",
            lambda: client.market.buff.history([doppler], start=start, interval="1d"),
            gated=True,
        )
        step(
            "market.steam.history",
            lambda: client.market.steam.history([item], start=start, interval="1d"),
            gated=True,
        )
        step("liquidity.items", client.liquidity.items, gated=True)
        step(
            "archive.history",
            lambda: client.archive.history([item], start=archive_start, interval="1d"),
            gated=True,
        )
        step(
            "archive.csfloat",
            lambda: client.archive.csfloat([item], start=archive_start),
            gated=True,
        )
        step(
            "archive.steam",
            lambda: client.archive.steam([item], start=steam_archive_start, interval="1d"),
            gated=True,
        )
        step(
            "market.csfloat.history",
            lambda: client.market.csfloat.history([doppler], start=days_ago(2), interval="1d"),
            gated=True,
        )
        step(
            "archive.buff",
            lambda: require_items(
                client.archive.buff([item, doppler], start=start), "archive.buff"
            ),
            gated=True,
        )
        step(
            "archive.youpin",
            lambda: require_items(
                client.archive.youpin([item], start=days_ago(3)), "archive.youpin"
            ),
            gated=True,
        )

        def history_rows() -> None:
            resp = client.prices.history([item], start=start, interval="1d")
            rows = to_rows(resp)
            lines = to_csv(resp).split("\r\n")
            lead = ["market_hash_name", "variant", "name", "display_name", "version", "currency"]
            if not rows or list(rows[0])[:6] != lead:
                raise RuntimeError("to_rows(prices.history) gave no rows or wrong lead columns")
            if lines[0] != ",".join(rows[0]) or len(lines) != len(rows) + 2:
                raise RuntimeError("to_csv(prices.history) does not match to_rows")

        step("to_rows prices.history", history_rows, gated=True)

        # Routes not yet in the public API: a 404 means not deployed here.
        def account() -> None:
            resp = client.account()
            if not resp.plan or resp.meta.status != 200:
                raise RuntimeError(f"account response missing plan: {resp!r}")

        step("account", account, unreleased=True)

        # Sales pages also flatten through the rows table.
        step(
            "sales.csfloat",
            lambda: to_rows(client.sales.csfloat(market_hash_name=item, start=archive_start)),
            gated=True,
            unreleased=True,
        )
        step(
            "sales.youpin",
            lambda: to_rows(client.sales.youpin(market_hash_name=item, start=archive_start)),
            gated=True,
            unreleased=True,
        )

        capabilities = step(
            "live.capabilities", client.live.capabilities, gated=True, unreleased=True
        )
        if capabilities is None:
            return
        # Live data calls spend the key's live allowance: one structured call per market.
        step(
            "live.csfloat.listings",
            lambda: client.live.csfloat.listings(market_hash_name=item),
            gated=True,
        )
        step(
            "live.steam.listings",
            lambda: client.live.steam.listings(market_hash_name=item),
            gated=True,
        )
        step(
            "live.youpin.listings",
            lambda: client.live.youpin.listings(market_hash_name=item),
            gated=True,
        )


if __name__ == "__main__":
    main()
