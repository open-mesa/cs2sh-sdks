"""Compact model reprs.

``_Model.__repr_args__`` renders dict/list field values as ``<N entries>`` so
huge responses (all-items dumps, history series) repr compactly. Scalar fields
and nested models are unchanged; leaf models keep their full pydantic repr.
"""

from __future__ import annotations

from conftest import load
from cs2sh import (
    HealthResponse,
    ItemError,
    LatestPricesResponse,
    SchemaResponse,
)


def test_latest_response_repr_is_compact() -> None:
    resp = LatestPricesResponse.model_validate(load("latest-prices.json"))
    rendered = repr(resp)

    assert "<3 entries>" in rendered  # the items map is summarized
    assert len(rendered) < 500
    # Scalar fields still render normally.
    assert "currency='USD'" in rendered
    assert "response_time=" in rendered


def test_schema_response_repr_summarizes_all_containers() -> None:
    resp = SchemaResponse.model_validate(load("schema.json"))
    rendered = repr(resp)

    assert "entries>" in rendered
    assert len(rendered) < 500
    assert "schema_version='v3'" in rendered
    # rarities (list), collections (dict), items (dict) are all summarized.
    assert rendered.count("entries>") >= 3


def test_leaf_model_repr_unchanged() -> None:
    err = ItemError(item="X", code="unknown_item", message="nope")
    assert repr(err) == "ItemError(item='X', code='unknown_item', message='nope')"


def test_nested_models_render_in_full() -> None:
    resp = HealthResponse.model_validate(load("health.json"))
    rendered = repr(resp)

    # The nested stats MODEL is not a dict/list - it renders in full.
    assert "HealthStats(" in rendered
    # The sources/variants/endpoints MAPS are summarized.
    assert "entries>" in rendered
