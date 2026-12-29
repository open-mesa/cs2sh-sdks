"""Pure helper functions.

best_ask/best_bid (global + per-source, and the entry forms) and get_variant
by stable version code. Every helper must tolerate absent sources and null
fields without raising. Rows and CSV are in test_rows.py.

Fixtures are recaptured from the live API, so these tests assert the
*relationship* (this helper picks the minimum ask across the sources the
fixture actually carries) rather than a captured price. See the conftest
``raw_best_ask`` / ``raw_best_bid`` / ``assert_at`` helpers.
"""

from __future__ import annotations

from typing import Any

from conftest import (
    ALL_SOURCES,
    BID_SOURCES,
    fixture_at,
    json_path,
    load,
    raw_best_ask,
    raw_best_bid,
    raw_sources,
)
from cs2sh import (
    Item,
    LatestPricesResponse,
    PriceEntry,
    best_ask,
    best_ask_entry,
    best_bid,
    best_bid_entry,
    get_variant,
)

AWP = "AWP | Asiimov (Field-Tested)"
USP = "USP-S | Printstream (Factory New)"
M9 = "★ M9 Bayonet | Doppler (Factory New)"

LATEST = "latest-prices.json"


def _latest() -> LatestPricesResponse:
    return LatestPricesResponse.model_validate(load(LATEST))


def _raw_item(mhn: str) -> dict[str, Any]:
    """Return the raw JSON object for a base item in the latest-prices fixture."""
    item: dict[str, Any] = fixture_at(LATEST, f"items.{mhn}")
    assert item is not None, f"fixture has no item {mhn!r}"
    return item


def _raw_variant(mhn: str, display_name: str) -> dict[str, Any]:
    """Return the raw JSON object for one variant of a base item."""
    variant: dict[str, Any] = fixture_at(LATEST, f"items.{mhn}.variants.{display_name}")
    assert variant is not None, f"fixture has no variant {display_name!r} on {mhn!r}"
    return variant


# --------------------------------------------------------------------------- #
# best_ask / best_bid                                                          #
# --------------------------------------------------------------------------- #


def test_ask_only_sources() -> None:
    assert set(ALL_SOURCES) - set(BID_SOURCES) == {"skinport", "lisskins"}
    assert {"csmoney", "csmoney_trade"} <= set(BID_SOURCES)
    assert "csfloat" in BID_SOURCES


def test_best_ask_global_picks_lowest() -> None:
    raw_item = _raw_item(AWP)
    asks = [src["ask"] for src in raw_sources(raw_item).values() if src.get("ask") is not None]
    assert asks, "the base item should carry at least one ask"
    assert best_ask(_latest().items[AWP]) == min(asks)


def test_best_ask_specific_source() -> None:
    item = _latest().items[AWP]
    for name, src in raw_sources(_raw_item(AWP)).items():
        assert best_ask(item, name) == src.get("ask")


def test_best_bid_global_ignores_ask_only_and_null() -> None:
    raw_item = _raw_item(AWP)
    bids = [
        src["bid"]
        for name, src in raw_sources(raw_item).items()
        if name in BID_SOURCES and src.get("bid") is not None
    ]
    assert bids, "the base item should carry at least one bid"
    assert best_bid(_latest().items[AWP]) == max(bids)


def test_best_bid_specific_source() -> None:
    item = _latest().items[AWP]
    for name, src in raw_sources(_raw_item(AWP)).items():
        if name in BID_SOURCES:
            assert best_bid(item, name) == src.get("bid")
        else:
            # Ask-only sources never yield a bid, even when asked by name.
            assert best_bid(item, name) is None
    assert best_bid(item, "skinport") is None


def test_best_bid_ignores_a_skinport_bid() -> None:
    """skinport stays ask-only: a bid on it is ignored even when it is highest."""
    item = Item.model_validate(
        {
            "market_hash_name": "Skinport bid",
            "buff": {"ask": 10.0, "bid": 5.0},
            "skinport": {"ask": 9.0, "bid": 1000.0},
        }
    )
    assert best_bid(item) == 5.0
    assert best_bid(item, "skinport") is None


def test_best_ask_on_variant() -> None:
    bp = get_variant(_latest().items[M9], "blackpearl")
    assert bp is not None
    asks = [
        src["ask"]
        for src in raw_sources(_raw_variant(M9, "Black Pearl")).values()
        if src.get("ask") is not None
    ]
    assert asks
    assert best_ask(bp) == min(asks)


def test_best_ask_bid_all_none_returns_none() -> None:
    empty = Item.model_validate({"market_hash_name": "Empty"})
    assert best_ask(empty) is None
    assert best_bid(empty) is None
    assert best_ask(empty, "buff") is None
    assert best_bid(empty, "buff") is None


# --------------------------------------------------------------------------- #
# best_ask_entry / best_bid_entry                                              #
# --------------------------------------------------------------------------- #


def test_best_ask_entry_returns_winning_source_and_timestamps() -> None:
    raw_item = _raw_item(AWP)
    winner = raw_best_ask(raw_item)
    assert winner is not None
    name, src = winner

    entry = best_ask_entry(_latest().items[AWP])
    # The entry carries the WINNING source's timestamps, not the item's.
    assert entry == PriceEntry(
        source=name,
        price=src["ask"],
        updated_at=src.get("updated_at"),
        collected_at=src.get("collected_at"),
    )


def test_best_bid_entry_ignores_ask_only_sources() -> None:
    raw_item = _raw_item(AWP)
    winner = raw_best_bid(raw_item)
    assert winner is not None
    name, src = winner
    assert name in BID_SOURCES

    entry = best_bid_entry(_latest().items[AWP])
    assert entry == PriceEntry(
        source=name,
        price=src["bid"],
        updated_at=src.get("updated_at"),
        collected_at=src.get("collected_at"),
    )


def test_best_bid_entry_csfloat_can_win() -> None:
    """A csfloat buy-order bid wins outright when it is the highest bid.

    The fixture does not currently make csfloat the winner, so the case is
    constructed: what matters is that csfloat is eligible at all.
    """
    item = Item.model_validate(
        {
            "market_hash_name": "CSFloat wins",
            "buff": {"ask": 10.0, "bid": 5.0, "updated_at": "bu", "collected_at": "bc"},
            "csfloat": {"ask": 11.0, "bid": 9.0, "updated_at": "cu", "collected_at": "cc"},
        }
    )
    assert best_bid(item) == 9.0
    assert best_bid_entry(item) == PriceEntry("csfloat", 9.0, "cu", "cc")


def test_best_entry_specific_source() -> None:
    item = _latest().items[AWP]
    raw_item = _raw_item(AWP)

    buff = best_ask_entry(item, "buff")
    assert buff is not None
    assert (buff.source, buff.price) == ("buff", json_path(raw_item, "buff.ask"))

    for name, src in raw_sources(raw_item).items():
        entry = best_bid_entry(item, name)
        if name in BID_SOURCES and src.get("bid") is not None:
            assert entry == PriceEntry(
                source=name,
                price=src["bid"],
                updated_at=src.get("updated_at"),
                collected_at=src.get("collected_at"),
            )
        else:
            assert entry is None
    # Ask-only sources never return a bid.
    assert best_bid_entry(item, "skinport") is None


def test_best_entry_none_when_no_prices() -> None:
    empty = Item.model_validate({"market_hash_name": "Empty"})
    assert best_ask_entry(empty) is None
    assert best_bid_entry(empty) is None
    assert best_ask_entry(empty, "buff") is None


def test_best_ask_entry_accepts_variants() -> None:
    bp = get_variant(_latest().items[M9], "blackpearl")
    assert bp is not None
    winner = raw_best_ask(_raw_variant(M9, "Black Pearl"))
    assert winner is not None
    name, src = winner

    entry = best_ask_entry(bp)
    assert entry is not None
    assert (entry.source, entry.price) == (name, src["ask"])


def test_best_entry_ties_resolve_in_canonical_order() -> None:
    item = Item.model_validate(
        {
            "market_hash_name": "Tie",
            "buff": {"ask": 10.0, "bid": 5.0},
            "youpin": {"ask": 10.0, "bid": 4.0},
            "c5game": {"ask": 12.0, "bid": 5.0},
        }
    )
    ask = best_ask_entry(item)
    assert ask is not None and ask.source == "buff"  # first of the tied asks
    bid = best_bid_entry(item)
    assert bid is not None and bid.source == "buff"  # first of the tied bids


def test_entry_price_agrees_with_best_ask_bid_on_every_fixture_row() -> None:
    resp = _latest()
    carriers: list[Any] = []
    for item in resp.items.values():
        carriers.append(item)
        carriers.extend((item.variants or {}).values())
    for carrier in carriers:
        ask_entry = best_ask_entry(carrier)
        assert (ask_entry.price if ask_entry else None) == best_ask(carrier)
        bid_entry = best_bid_entry(carrier)
        assert (bid_entry.price if bid_entry else None) == best_bid(carrier)


# --------------------------------------------------------------------------- #
# get_variant                                                                  #
# --------------------------------------------------------------------------- #


def test_get_variant_by_version_code() -> None:
    item = _latest().items[M9]
    bp = get_variant(item, "blackpearl")
    assert bp is not None
    assert bp.display_name == "Black Pearl"
    assert get_variant(item, "ruby") is not None
    assert get_variant(item, "p1") is not None


def test_get_variant_unknown_or_no_variants_returns_none() -> None:
    item = _latest().items[M9]
    assert get_variant(item, "totally_made_up") is None
    plain = _latest().items[AWP]
    assert get_variant(plain, "blackpearl") is None


def test_market_and_trade_quotes() -> None:
    name = "AK-47 | Redline (Field-Tested)"
    cs = load("latest-csmoney.json")
    item = LatestPricesResponse.model_validate(cs).items[name]
    raw = cs["items"][name]
    assert best_bid(item) == raw["csmoney"]["bid"]
    assert best_ask(item) == raw["csmoney"]["ask"]
    assert best_bid(item, "csmoney_trade") == raw["csmoney_trade"]["bid"]
    assert best_ask(item, "csmoney_trade") == raw["csmoney_trade"]["ask"]
    trade = item.model_copy(update={"csmoney": None})
    assert best_ask(trade) is None
    assert best_bid(trade) is None

    lis = load("latest-lisskins.json")
    items = LatestPricesResponse.model_validate(lis).items
    assert best_ask(items[name]) == lis["items"][name]["lisskins"]["ask"]
    assert best_bid(items[name], "lisskins") is None
    knife = "★ Bayonet | Doppler (Factory New)"
    phase = get_variant(items[knife], "p2")
    assert phase is not None
    assert best_ask(phase) == lis["items"][knife]["variants"]["Phase 2"]["lisskins"]["ask"]
