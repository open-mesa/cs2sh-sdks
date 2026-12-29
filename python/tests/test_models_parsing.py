"""Model parsing coverage.

Every golden fixture must validate into its declared model without error, with
particular attention to the tricky cases the contract calls out:

* alias-mapped JSON keys (``24h_history`` -> ``history_24h``; ``float`` ->
  ``float_``) and the BUFF ``avg_ask`` (never ``mean_ask``) field;
* variant resolution by stable ``version`` code (``blackpearl``);
* per-source fields that are absent/null on the wire (``csfloat`` and
  ``c5game`` carry a bid but never a ``bid_volume``); and
* the ``/v1/liquidity/items`` absolute-bucket shape, plus ``extra="allow"``
  robustness.

Fixtures are recaptured from the live API, so assertions bind a model field to
its raw JSON key (``assert_at`` / ``assert_absent_at``) instead of freezing a
captured price, count, or timestamp.

These tests exercise the models directly (no HTTP), so they depend only on
``cs2sh`` models + helpers.
"""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import BaseModel
from pydantic import ValidationError as PydanticVErr

from conftest import (
    ALL_SOURCES,
    BID_SOURCES,
    assert_absent_at,
    assert_at,
    fixture_at,
    json_path,
    load,
    raw_sources,
)
from cs2sh import (
    ArchiveCSFloatResponse,
    ArchiveHistoryResponse,
    ArchiveSteamResponse,
    BuffMarketLatestResponse,
    HealthResponse,
    HistoryResponse,
    Item,
    ItemLiquidityResponse,
    LatestPricesResponse,
    SchemaResponse,
    SourceHealth,
    SteamOrderbookHistoryResponse,
    SteamOrderbookLatestResponse,
    get_variant,
)

AWP = "AWP | Asiimov (Field-Tested)"
M9 = "★ M9 Bayonet | Doppler (Factory New)"
USP = "USP-S | Printstream (Factory New)"
AK_CH = "AK-47 | Case Hardened (Field-Tested)"


def _raw_item(mhn: str) -> dict[str, Any]:
    """Return the raw JSON object for a base item in the latest-prices fixture."""
    item: dict[str, Any] = fixture_at("latest-prices.json", f"items.{mhn}")
    assert item is not None, f"fixture has no item {mhn!r}"
    return item


# --------------------------------------------------------------------------- #
# Every fixture validates into its model                                       #
# --------------------------------------------------------------------------- #

PARSE_CASES = [
    ("latest-prices.json", LatestPricesResponse),
    ("history-1d.json", HistoryResponse),
    ("liquidity-items.json", ItemLiquidityResponse),
    ("archive-history-1d.default.json", ArchiveHistoryResponse),
    ("archive-csfloat.default.json", ArchiveCSFloatResponse),
    ("archive-steam-1h.json", ArchiveSteamResponse),
    ("market-buff-latest.json", BuffMarketLatestResponse),
    ("steam-latest.json", SteamOrderbookLatestResponse),
    ("steam-history-1d.json", SteamOrderbookHistoryResponse),
    ("schema.json", SchemaResponse),
]


@pytest.mark.parametrize(("name", "model"), PARSE_CASES)
def test_fixture_validates(name: str, model: type[BaseModel]) -> None:
    raw = load(name)
    resp = model.model_validate(raw)
    assert isinstance(resp, model)
    # The row count comes from the capture, so a recapture with more or fewer
    # items still proves every row parsed.
    assert raw["items"]
    assert len(resp.items) == len(raw["items"])  # type: ignore[attr-defined]


def test_response_time_currency_present_where_expected() -> None:
    latest = LatestPricesResponse.model_validate(load("latest-prices.json"))
    assert latest.response_time is not None
    assert latest.currency == "USD"


# --------------------------------------------------------------------------- #
# Skinport digit-leading aliases (24h_history ... 90d_history)                 #
# --------------------------------------------------------------------------- #


def test_skinport_history_aliases() -> None:
    resp = LatestPricesResponse.model_validate(load("latest-prices.json"))
    raw = _raw_item(AWP)
    sp = resp.items[AWP].skinport
    assert sp is not None
    assert_at(sp.ask, raw, "skinport.ask")
    assert_at(sp.max_ask, raw, "skinport.max_ask")
    assert_at(sp.mean_ask, raw, "skinport.mean_ask")
    assert_at(sp.median_ask, raw, "skinport.median_ask")

    # The digit-leading wire keys must populate the `history_*` attributes.
    assert sp.history_24h is not None
    assert_at(sp.history_24h.price, raw, "skinport.24h_history.price")
    assert_at(sp.history_24h.volume, raw, "skinport.24h_history.volume")
    assert sp.history_7d is not None
    assert_at(sp.history_7d.price, raw, "skinport.7d_history.price")
    assert sp.history_30d is not None
    assert_at(sp.history_30d.price, raw, "skinport.30d_history.price")
    assert sp.history_90d is not None
    assert_at(sp.history_90d.price, raw, "skinport.90d_history.price")

    # Dumping by alias must round-trip the digit-leading keys.
    dumped = sp.model_dump(by_alias=True)
    assert "24h_history" in dumped
    assert "90d_history" in dumped


# --------------------------------------------------------------------------- #
# BUFF market-float aliases: float_ (alias "float") and avg_ask (not mean_ask) #
# --------------------------------------------------------------------------- #


def test_buff_market_float_alias_and_avg_ask() -> None:
    resp = BuffMarketLatestResponse.model_validate(load("market-buff-latest.json"))
    item = resp.items[AK_CH]
    assert item.buckets is not None

    fb = next(b for b in item.buckets if b.bucket_id == "float:0.15:0.18")
    assert fb.bucket_type == "float"
    assert fb.avg_ask == 229.78
    assert fb.ask == 220.44
    assert fb.float_ is not None
    assert fb.float_.min == 0.15
    assert fb.float_.max == 0.18

    base = next(b for b in item.buckets if b.bucket_type == "base")
    assert base.float_ is None
    assert base.fade is None
    assert base.avg_ask == 209.77

    # `avg_ask` is the schema field; `mean_ask` must NOT be a defined field.
    assert "avg_ask" in type(fb).model_fields
    assert "mean_ask" not in type(fb).model_fields


def test_buff_market_variants_carry_buckets() -> None:
    resp = BuffMarketLatestResponse.model_validate(load("market-buff-latest.json"))
    item = resp.items[AK_CH]
    assert item.variants is not None
    t1 = next(v for v in item.variants.values() if v.version == "t1")
    assert t1.display_name == "Tier 1"
    assert len(t1.buckets) == 6


# --------------------------------------------------------------------------- #
# Variants: resolve by stable version code, sparse sources, base mhn           #
# --------------------------------------------------------------------------- #


def test_variant_blackpearl_resolves() -> None:
    resp = LatestPricesResponse.model_validate(load("latest-prices.json"))
    m9 = resp.items[M9]
    raw_v: dict[str, Any] = fixture_at("latest-prices.json", f"items.{M9}.variants.Black Pearl")

    v = get_variant(m9, "blackpearl")
    assert v is not None
    assert v.version == "blackpearl"
    assert v.display_name == "Black Pearl"
    # On a variant, market_hash_name is the BASE name; full name is `name`.
    assert v.market_hash_name == M9
    assert v.name.endswith("Black Pearl")

    # Variant source objects are sparse, and WHICH sources appear changes as
    # collection coverage changes, so mirror the fixture instead of freezing a
    # list: present in JSON <=> non-None on the model.
    present = raw_sources(raw_v)
    assert present, "the variant should carry at least one source object"
    for name in ALL_SOURCES:
        assert (getattr(v, name) is not None) == (name in present), name

    # Null scalars inside a present source object survive as None.
    for name, raw_src in present.items():
        decoded = getattr(v, name)
        assert decoded.ask == raw_src.get("ask")
        # Ask-only sources (skinport) have no ``bid`` field at all.
        assert getattr(decoded, "bid", None) == raw_src.get("bid")

    # Unknown code -> None (never raises).
    assert get_variant(m9, "does_not_exist") is None


def test_variants_absent_on_plain_item() -> None:
    resp = LatestPricesResponse.model_validate(load("latest-prices.json"))
    assert resp.items[AWP].variants is None


# --------------------------------------------------------------------------- #
# Null / absent per-source fields                                             #
# --------------------------------------------------------------------------- #


def test_latest_steam_maps_every_key_it_carries() -> None:
    resp = LatestPricesResponse.model_validate(load("latest-prices.json"))
    raw = _raw_item(AWP)
    steam = resp.items[AWP].steam
    assert steam is not None
    assert_at(steam.ask, raw, "steam.ask")
    assert_at(steam.ask_volume, raw, "steam.ask_volume")
    # The bid keys are optional on steam: whatever the capture holds is what
    # the model must hold, null included.
    assert steam.bid == json_path(raw, "steam.bid")
    assert steam.bid_volume == json_path(raw, "steam.bid_volume")


def test_latest_steam_omitted_bid_keys_stay_none() -> None:
    """Older steam latest rows omit the bid keys entirely -> tolerate as None."""
    item = Item.model_validate(
        {"market_hash_name": "Old capture", "steam": {"ask": 1.0, "ask_volume": 2}}
    )
    assert item.steam is not None
    assert item.steam.ask == 1.0
    assert item.steam.bid is None
    assert item.steam.bid_volume is None


def test_latest_c5game_has_no_bid_volume() -> None:
    resp = LatestPricesResponse.model_validate(load("latest-prices.json"))
    raw = _raw_item(AWP)
    c5 = resp.items[AWP].c5game
    assert c5 is not None
    assert_at(c5.ask, raw, "c5game.ask")
    assert_at(c5.bid, raw, "c5game.bid")
    assert_absent_at(c5.bid_volume, raw, "c5game.bid_volume")


def test_latest_csfloat_carries_a_bid_without_bid_volume() -> None:
    """csfloat is NOT ask-only: buy orders give it a bid, but never a volume."""
    assert "csfloat" in BID_SOURCES
    assert set(ALL_SOURCES) - set(BID_SOURCES) == {"skinport", "lisskins"}

    resp = LatestPricesResponse.model_validate(load("latest-prices.json"))
    raw = _raw_item(AWP)
    cs = resp.items[AWP].csfloat
    assert cs is not None
    assert_at(cs.ask, raw, "csfloat.ask")
    assert_at(cs.bid, raw, "csfloat.bid")
    # The spec gives csfloat no bid_volume field, and the wire never sends one.
    assert "bid_volume" not in type(cs).model_fields
    assert_absent_at(getattr(cs, "bid_volume", None), raw, "csfloat.bid_volume")


# --------------------------------------------------------------------------- #
# OHLC history                                                                 #
# --------------------------------------------------------------------------- #


def test_history_ohlc_fields() -> None:
    raw = load("history-1d.json")
    resp = HistoryResponse.model_validate(raw)
    assert resp.interval == raw["interval"]

    raw_item = raw["items"][AWP]
    item = resp.items[AWP]
    assert item.count == raw_item["count"]
    assert len(item.data) == len(raw_item["data"])

    raw_b0 = raw_item["data"][0]
    b0 = item.data[0]
    assert b0.bucket == raw_b0["bucket"]
    assert b0.buff is not None
    # Every OHLC key the fixture carries maps onto the model attribute of the
    # same name.
    for field, want in raw_b0["buff"].items():
        assert getattr(b0.buff, field) == want, field

    # csfloat buy-order bids only start partway through the window, so bucket 0
    # has no bid lineage. It never carries a bid_volume in any bucket.
    assert b0.csfloat is not None
    assert_at(b0.csfloat.open_ask, raw_b0, "csfloat.open_ask")
    assert_absent_at(b0.csfloat.close_bid, raw_b0, "csfloat.close_bid")
    assert_absent_at(b0.csfloat.bid_volume, raw_b0, "csfloat.bid_volume")

    # Later buckets do carry csfloat bids, and they must parse.
    priced = [
        (bucket, raw_bucket)
        for bucket, raw_bucket in zip(item.data, raw_item["data"])
        if (raw_bucket.get("csfloat") or {}).get("close_bid") is not None
    ]
    assert priced, "fixture carries no csfloat OHLC bid; recapture a window that has one"
    for bucket, raw_bucket in priced:
        assert bucket.csfloat is not None
        for field in ("open_bid", "high_bid", "low_bid", "close_bid"):
            assert_at(getattr(bucket.csfloat, field), raw_bucket, f"csfloat.{field}")
        assert_absent_at(bucket.csfloat.bid_volume, raw_bucket, "csfloat.bid_volume")


def test_history_variants_present() -> None:
    raw = load("history-1d.json")
    resp = HistoryResponse.model_validate(raw)
    raw_bp = raw["items"][M9]["variants"]["Black Pearl"]

    m9 = resp.items[M9]
    assert m9.variants is not None
    bp = m9.variants["Black Pearl"]
    assert bp.version == "blackpearl"
    assert bp.count == raw_bp["count"]
    assert len(bp.data) == len(raw_bp["data"])


# --------------------------------------------------------------------------- #
# Steam orderbook (columnar depth)                                            #
# --------------------------------------------------------------------------- #


def test_steam_orderbook_latest_columnar() -> None:
    resp = SteamOrderbookLatestResponse.model_validate(load("steam-latest.json"))
    assert resp.as_of == "2026-06-13T23:56:07.497Z"
    item = resp.items[AWP]

    assert item.top is not None
    assert item.top.ask == 172.84
    assert item.top.ask_volume == 157
    assert item.top.bid == 164.91
    assert item.top.bid_volume == 7205

    assert item.depth is not None
    assert item.depth.ask_levels == 136
    # Columnar: prices[i] pairs with volumes[i]; asks ascending.
    assert item.depth.asks.prices[0] == 172.84
    assert item.depth.asks.volumes[0] == 2
    assert len(item.depth.asks.prices) == len(item.depth.asks.volumes)


def test_steam_orderbook_history_points() -> None:
    resp = SteamOrderbookHistoryResponse.model_validate(load("steam-history-1d.json"))
    assert resp.interval == "1d"
    item = resp.items[USP]
    assert item.count == 5
    assert len(item.data) == 5
    p0 = item.data[0]
    assert p0.top is not None
    assert p0.top.ask == 177.46
    assert p0.depth is not None


# --------------------------------------------------------------------------- #
# Archive families                                                            #
# --------------------------------------------------------------------------- #


def test_archive_history_aggregate_platform() -> None:
    resp = ArchiveHistoryResponse.model_validate(load("archive-history-1d.default.json"))
    assert resp.interval == "1d"
    item = resp.items[USP]
    assert item.count == 1261

    b0 = item.data[0]
    assert b0.bucket == "2023-01-01T00:00:00Z"
    assert b0.aggregate is not None
    agg = b0.aggregate
    assert agg.time == "2023-01-01T13:43:45Z"
    assert agg.ask == 156.5
    assert agg.bid == 144.97
    assert agg.sample_count == 1
    # hourly_volume/total_supply exist on aggregate, present-but-null on early rows.
    assert agg.hourly_volume is None
    assert agg.total_supply is None

    # Default view emits only the aggregate platform.
    assert b0.buff is None
    assert b0.youpin is None


def test_archive_csfloat_has_no_interval() -> None:
    resp = ArchiveCSFloatResponse.model_validate(load("archive-csfloat.default.json"))
    # archive/csfloat is daily-fixed: the response model has NO interval field.
    assert "interval" not in type(resp).model_fields

    item = resp.items[USP]
    assert item.count == 1057
    b0 = item.data[0]
    assert b0.date == "2022-08-08"
    assert b0.price == 1350
    assert b0.volume == 1


def test_archive_steam_buckets_and_no_variants() -> None:
    resp = ArchiveSteamResponse.model_validate(load("archive-steam-1h.json"))
    assert resp.interval == "1h"
    item = resp.items[USP]
    assert item.count == 135
    b0 = item.data[0]
    assert b0.bucket == "2026-05-14T14:00:00Z"
    assert b0.price == 175.49
    assert b0.volume == 1
    # Steam archive items never carry variants.
    assert "variants" not in type(item).model_fields


# --------------------------------------------------------------------------- #
# Liquidity: absolute-bucket shape (no currency)                               #
# --------------------------------------------------------------------------- #


def test_item_liquidity_shape() -> None:
    resp = ItemLiquidityResponse.model_validate(load("liquidity-items.json"))
    assert "currency" not in type(resp).model_fields
    assert resp.run_date == "2026-06-08"

    awp = resp.items[AWP]
    assert awp.liquidity == "extremely_liquid"
    assert awp.estimated_sale_time == "under 1 hour"

    m9 = resp.items[M9]
    assert m9.variants is not None
    bp = next(v for v in m9.variants.values() if v.version == "blackpearl")
    # The variant carries its own absolute bucket, distinct from the base item.
    assert bp.liquidity == "illiquid"
    assert bp.estimated_sale_time == "5 - 7 days"


# --------------------------------------------------------------------------- #
# Schema catalog: absent-when-empty optionals, variant stubs, big c5game ids   #
# --------------------------------------------------------------------------- #


DOPPLER = "★ Karambit | Doppler (Factory New)"
DOPPLER_P2 = "★ Karambit | Doppler (Factory New) | Phase 2"
KARAMBIT_CH = "★ Karambit | Case Hardened (Field-Tested)"
STICKER = "Sticker | 00 Nation (Glitter) | Rio 2022"


def test_schema_catalog_shapes() -> None:
    raw = load("schema.json")
    resp = SchemaResponse.model_validate(raw)

    assert resp.schema_version == raw["schema_version"]
    # generation_id names the immutable generation shared with site-data.
    assert_at(resp.generation_id, raw, "generation_id")
    assert resp.counts.items == raw["counts"]["items"] == len(raw["items"])
    assert len(resp.items) == len(raw["items"])
    assert resp.counts.by_category == raw["counts"]["by_category"]
    assert resp.counts.collections == raw["counts"]["collections"] == len(raw["collections"])
    # Top-level rarities[] entries carry a `key`; item-level rarity does NOT.
    assert resp.rarities[0].key == raw["rarities"][0]["key"]

    for name, raw_coll in raw["collections"].items():
        coll = resp.collections[name]
        assert coll.name == raw_coll["name"]
        assert coll.kind == raw_coll["kind"]
        assert coll.release_date == raw_coll.get("release_date")
        assert coll.image == raw_coll.get("image")
        assert coll.steam_image == raw_coll.get("steam_image")

    ak_name = "AK-47 | Redline (Field-Tested)"
    raw_ak = raw["items"][ak_name]
    ak = resp.items[ak_name]
    assert_at(ak.paint_index, raw_ak, "paint_index")
    assert_at(ak.def_index, raw_ak, "def_index")
    assert ak.rarity is not None
    assert "key" not in type(ak.rarity).model_fields
    assert ak.ids is not None
    assert_at(ak.ids.buff, raw_ak, "ids.buff")
    assert ak.float_range is not None
    assert_at(ak.float_range.min, raw_ak, "float_range.min")
    # The producer drops empty optionals but KEEPS false/0.
    for flag in ("souvenir", "stattrak", "has_souvenir"):
        assert getattr(ak, flag) is raw_ak[flag], flag
    assert ak.souvenir is False

    raw_doppler = raw["items"][DOPPLER]
    doppler = resp.items[DOPPLER]
    # Doppler/Gamma base rows omit paint_index; the phase stubs carry their own.
    assert_absent_at(doppler.paint_index, raw_doppler, "paint_index")
    assert doppler.has_souvenir is raw_doppler["has_souvenir"]
    assert doppler.variants is not None
    assert len(doppler.variants) == len(raw_doppler["variants"])
    for stub, raw_stub in zip(doppler.variants, raw_doppler["variants"]):
        assert stub.name == raw_stub["name"]
        assert stub.family == raw_stub["family"]
        assert stub.phase == raw_stub.get("phase")
        assert stub.color == raw_stub.get("color")
        assert stub.paint_index == raw_stub.get("paint_index")

    raw_p2 = raw["items"][DOPPLER_P2]
    phase2 = resp.items[DOPPLER_P2]
    assert phase2.variant is not None
    assert_at(phase2.variant.of, raw_p2, "variant.of")
    assert phase2.variant.of == DOPPLER
    assert_at(phase2.phase, raw_p2, "phase")
    assert_at(phase2.color, raw_p2, "color")
    assert_at(phase2.paint_index, raw_p2, "paint_index")

    raw_ch = raw["items"][KARAMBIT_CH]
    ch = resp.items[KARAMBIT_CH]
    assert_at(ch.paint_index, raw_ch, "paint_index")
    assert ch.variants is not None
    blue_gem = ch.variants[0]
    raw_gem = raw_ch["variants"][0]
    assert blue_gem.name == raw_gem["name"]
    assert blue_gem.family == raw_gem["family"]
    # Case Hardened stubs have no phase/color and inherit the base paint.
    assert_absent_at(blue_gem.phase, raw_gem, "phase")
    assert_absent_at(blue_gem.color, raw_gem, "color")
    assert blue_gem.paint_index == ch.paint_index

    raw_sticker = raw["items"][STICKER]
    sticker = resp.items[STICKER]
    assert_at(sticker.finish, raw_sticker, "finish")
    assert_at(sticker.def_index, raw_sticker, "def_index")
    assert_absent_at(sticker.wears, raw_sticker, "wears")
    assert_absent_at(sticker.weapon, raw_sticker, "weapon")
    assert sticker.ids is not None
    # c5game ids can exceed 2^53; Python ints keep them exact.
    assert_at(sticker.ids.c5game, raw_sticker, "ids.c5game")
    assert sticker.ids.c5game is not None
    assert sticker.ids.c5game > 2**53

    case_name = "Huntsman Weapon Case"
    assert_at(resp.items[case_name].def_index, raw["items"][case_name], "def_index")


def test_schema_collection_announcement_fields() -> None:
    """Collections shipped by a known Valve post carry the announcement trio.

    ``released_at`` / ``update_name`` / ``announcement_url`` appear only where
    the post proved them, so the test splits the fixture's collections into the
    two groups rather than naming one.
    """
    raw = load("schema.json")
    resp = SchemaResponse.model_validate(raw)

    announced = [n for n, c in raw["collections"].items() if c.get("announcement_url")]
    assert announced, "fixture should carry at least one announced collection"

    for name, raw_coll in raw["collections"].items():
        coll = resp.collections[name]
        if name in announced:
            assert_at(coll.released_at, raw_coll, "released_at")
            assert_at(coll.update_name, raw_coll, "update_name")
            assert_at(coll.announcement_url, raw_coll, "announcement_url")
        else:
            assert_absent_at(coll.released_at, raw_coll, "released_at")
            assert_absent_at(coll.update_name, raw_coll, "update_name")
            assert_absent_at(coll.announcement_url, raw_coll, "announcement_url")


# --------------------------------------------------------------------------- #
# Health                                                                       #
# --------------------------------------------------------------------------- #


def test_health_parsing() -> None:
    raw = load("health.json")
    h = HealthResponse.model_validate(raw)
    assert h.status == raw["status"]
    assert_at(h.last_refreshed_at, raw, "last_refreshed_at")
    # schema_ready reports whether a catalog generation is servable.
    assert_at(h.schema_ready, raw, "schema_ready")

    for group in ("sources", "variants", "endpoints"):
        parsed: dict[str, SourceHealth] = getattr(h, group)
        assert set(parsed) == set(raw[group]), group
        for name, raw_entry in raw[group].items():
            entry = parsed[name]
            assert isinstance(entry, SourceHealth)
            assert entry.status == raw_entry["status"]
            assert entry.updated_at == raw_entry.get("updated_at")
            assert entry.collected_at == raw_entry.get("collected_at")

    for stat in ("total_events", "market_hash_names", "variant_items"):
        assert getattr(h.stats, stat) == raw["stats"][stat], stat


def test_body_missing_required_fields_parses() -> None:
    """A 2xx body never fails for a missing field (as in Go and TypeScript).

    A required container defaults to an empty one, any other required field to
    ``None``; the annotations keep the IR typing.
    """
    h = HealthResponse.model_validate({"status": "up"})
    assert h.status == "up"
    assert h.sources == {} and h.variants == {} and h.endpoints == {}
    assert h.stats is None and h.last_refreshed_at is None and h.schema_ready is None
    assert h.model_fields_set == {"status"}

    latest = LatestPricesResponse.model_validate({"items": {AWP: {}}})
    assert latest.currency is None and latest.response_time is None
    assert latest.items[AWP].market_hash_name is None


def test_wrong_type_still_fails() -> None:
    with pytest.raises(PydanticVErr):
        HealthResponse.model_validate({"status": "up", "sources": ["not", "a", "map"]})


# --------------------------------------------------------------------------- #
# Lenient / forward-compatible parsing                                        #
# --------------------------------------------------------------------------- #


def test_extra_fields_allowed() -> None:
    """extra='allow' future-proofs against new server fields (never raises)."""
    data = load("health.json")
    data["brand_new_server_field"] = {"anything": [1, 2, 3]}
    h = HealthResponse.model_validate(data)
    assert h.status == "up"


def test_unknown_enum_strings_are_lenient() -> None:
    """Wire enum-like values are plain str; unknown values must not raise."""
    data = load("liquidity-items.json")
    data["items"][AWP]["liquidity"] = "some_future_bucket"
    resp = ItemLiquidityResponse.model_validate(data)
    assert resp.items[AWP].liquidity == "some_future_bucket"


def test_our_models_are_distinct_from_pydantic_validation_error() -> None:
    """A genuinely malformed payload still surfaces pydantic's ValidationError.

    (Guard against confusing our `cs2sh.ValidationError` with pydantic's.)
    """
    with pytest.raises(PydanticVErr):
        # `items` must be a mapping; a list is structurally invalid.
        LatestPricesResponse.model_validate({"items": ["not", "a", "map"]})
