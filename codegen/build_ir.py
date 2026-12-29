#!/usr/bin/env python3
"""Build spec/ir.json from the public spec, the overlay, and the live capabilities manifest.

Inputs (read only):
  spec/public-openapi.yaml                        verbatim copy of the owner's public spec
  spec/overlay.yaml                               SDK-owned names, additions, operation metadata
  spec/live-capabilities.json                     the server's live capabilities manifest, copied verbatim
                                                  (live request/response JSON Schemas)

Output: spec/ir.json, the only file the language emitters read. The format is
documented in docs/architecture.md (IR section) and at the top of common.py
(type refs). Every rule here is explicit: a schema construct the builder does
not understand is an error, never a silent guess.

    uv run --project codegen python codegen/build_ir.py           # write spec/ir.json
    uv run --project codegen python codegen/build_ir.py --check   # exit 1 if ir.json is stale
"""

from __future__ import annotations

import argparse
import copy
import json
import re
import sys
from typing import Any

from common import (
    IR_PATH,
    LIVE_CAPABILITIES,
    OVERLAY,
    PUBLIC_SPEC,
    BuildError,
    dumps,
    load_json,
    load_yaml,
    parse_ref,
    pascal,
    ref_names,
    rel,
    sha256,
    show_ref,
)

IR_VERSION = 1
COMPONENT = "#/components/schemas/"


# Prices are in the response's currency (USD unless the request set
# `currency`), so the "(USD)" labels the public spec puts on price fields are
# dropped from SDK docs. Statements that are true in every currency stay.
USD_LABELS = (
    (re.compile(r" \(USD, trade balance\)"), " in trade balance"),
    (re.compile(r" \(USD\)"), ""),
    (re.compile(r" in USD(?=[.,])"), ""),
    (re.compile(r"; all prices are USD"), ""),
    (re.compile(r"\bDecimal USD prices\b"), "Decimal prices"),
)
USD_KEPT = re.compile(r"defaults to `USD`|[Aa]lways `USD`|per 1 USD")


def drop_usd_labels(node: object) -> None:
    """Strip USD price labels from every `doc` in the IR, in place.

    Any `USD` left after stripping must be one of the currency-neutral
    statements in USD_KEPT, so a new spec label fails the build instead of
    reaching an SDK docstring.
    """
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "doc" and isinstance(value, str):
                for pattern, replacement in USD_LABELS:
                    value = pattern.sub(replacement, value)
                if "USD" in USD_KEPT.sub("", value):
                    raise BuildError(f"doc names a price as USD; extend USD_LABELS: {value!r}")
                node[key] = value
            else:
                drop_usd_labels(value)
    elif isinstance(node, list):
        for value in node:
            drop_usd_labels(value)


def first_paragraph(text: str | None) -> str:
    """The first paragraph of a description, whitespace-collapsed."""
    if not text:
        return ""
    return " ".join(text.strip().split("\n\n")[0].split())


def reject_evidence(node: Any, path: str) -> None:
    """Fail on an `evidence` key anywhere in the overlay: evidence is kept out of the published spec."""
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "evidence":
                raise BuildError(f"{path}.evidence: the overlay carries no evidence; it is kept out of the published spec")
            reject_evidence(value, f"{path}.{key}")
    elif isinstance(node, list):
        for index, value in enumerate(node):
            reject_evidence(value, f"{path}[{index}]")


class Builder:
    def __init__(self, spec: dict, overlay: dict, capabilities: dict) -> None:
        reject_evidence(overlay, "overlay")
        self.spec = spec
        self.overlay = overlay
        self.capabilities = capabilities
        self.types: dict[str, dict] = {}
        self.operations: dict[str, dict] = {}
        names = overlay["names"]
        self.names: dict[str, str] = names["components"]
        self.inline_names: dict[str, str] = names.get("inline", {})
        self.used_inline: set[str] = set()
        self.enum_defs: dict[str, dict] = overlay["enums"]
        self.used_enum_sites: set[str] = set()

    # -- registry ---------------------------------------------------------

    def add_type(self, entry: dict) -> None:
        name = entry["name"]
        existing = self.types.get(name)
        if existing is None:
            self.types[name] = entry
            return
        if existing["kind"] != entry["kind"]:
            raise BuildError(f"type {name}: {existing['kind']} and {entry['kind']} share a name")
        if entry["kind"] == "enum":
            if existing["values"] != entry["values"]:
                raise BuildError(f"enum {name}: values {existing['values']} != {entry['values']}")
            existing["sources"] = sorted(set(existing["sources"]) | set(entry["sources"]))
            return
        self.merge_objects(existing, entry)

    @staticmethod
    def merge_objects(into: dict, other: dict) -> None:
        """Several sources mapped to one SDK name: union of fields.

        A field is required only if every source requires it, nullable if any
        source allows null; the field types must agree.
        """
        theirs = {f["name"]: f for f in other["fields"]}
        mine = {f["name"]: f for f in into["fields"]}
        for field in into["fields"]:
            other_field = theirs.get(field["name"])
            if other_field is None:
                field["required"] = False
                continue
            if other_field["type"] != field["type"]:
                raise BuildError(
                    f"type {into['name']}.{field['name']}: {show_ref(field['type'])} vs "
                    f"{show_ref(other_field['type'])} in {other['sources']}"
                )
            field["required"] = field["required"] and other_field["required"]
            field["nullable"] = field["nullable"] or other_field["nullable"]
            field["doc"] = field["doc"] or other_field["doc"]
        for field in other["fields"]:
            if field["name"] not in mine:
                into["fields"].append({**field, "required": False})
        into["sources"] = sorted(set(into["sources"]) | set(other["sources"]))
        into["doc"] = into["doc"] or other["doc"]

    # -- enums ------------------------------------------------------------

    def enum_for(self, values: list[str], site: str, source: str) -> dict:
        """Resolve an inline enum at a site to an overlay enum name.

        An overlay enum with `sites` matches only those sites; one without
        `sites` matches any site with exactly its values. Ambiguity is an error.
        """
        sited = [n for n, d in self.enum_defs.items() if site in d.get("sites", [])]
        if len(sited) > 1:
            raise BuildError(f"enum site {site} is listed under {sited}")
        if sited:
            name = sited[0]
            self.used_enum_sites.add(site)
        else:
            matches = [
                n for n, d in self.enum_defs.items() if "sites" not in d and list(d["values"]) == list(values)
            ]
            if len(matches) != 1:
                raise BuildError(
                    f"enum at {site} with values {values} matches {matches or 'no overlay enum'}; "
                    "add it to overlay enums (with sites when values repeat)"
                )
            name = matches[0]
        declared = list(self.enum_defs[name]["values"])
        if declared != list(values):
            raise BuildError(f"enum {name} at {site}: spec values {values} != overlay values {declared}")
        self.add_type(
            {
                "kind": "enum",
                "name": name,
                "values": declared,
                "doc": self.enum_defs[name].get("doc", ""),
                "sources": [source],
            }
        )
        return {"kind": "named", "name": name}

    # -- OpenAPI conversion -------------------------------------------------

    def spec_ref(self, schema: dict, site: str) -> tuple[dict, bool]:
        """Convert a property schema to (type ref, nullable)."""
        if "$ref" in schema:
            target = schema["$ref"]
            if not target.startswith(COMPONENT):
                raise BuildError(f"{site}: unsupported $ref {target}")
            return {"kind": "named", "name": self.component_name(target[len(COMPONENT) :])}, False
        for combiner in ("oneOf", "anyOf"):
            if combiner in schema:
                branches = schema[combiner]
                nulls = [b for b in branches if b.get("type") == "null"]
                rest = [b for b in branches if b.get("type") != "null"]
                if len(rest) != 1 or len(nulls) != 1:
                    raise BuildError(f"{site}: only [X, null] {combiner} unions are supported")
                ref, _ = self.spec_ref(rest[0], site)
                return ref, True
        kind = schema.get("type")
        nullable = False
        if isinstance(kind, list):
            nullable = "null" in kind
            rest = [k for k in kind if k != "null"]
            if len(rest) != 1:
                raise BuildError(f"{site}: type list {kind} is not T or [T, null]")
            kind = rest[0]
        if kind is None:
            return {"kind": "any"}, nullable
        if kind == "string":
            if "enum" in schema:
                return self.enum_for([str(v) for v in schema["enum"]], site, f"openapi:{site}"), nullable
            ref: dict[str, Any] = {"kind": "string"}
            if schema.get("format") in ("date-time", "date", "uuid"):
                ref["format"] = schema["format"]
            return ref, nullable
        if kind in ("integer", "number", "boolean"):
            return {"kind": kind}, nullable
        if kind == "array":
            items, items_nullable = self.spec_ref(schema.get("items", {}), site + "[]")
            if items_nullable:
                raise BuildError(f"{site}: nullable array items are not supported")
            return {"kind": "array", "items": items}, nullable
        if kind == "object":
            if schema.get("properties"):
                name = self.inline_names.get(site)
                if name is None:
                    raise BuildError(f"{site}: inline object needs a name in overlay names.inline")
                self.used_inline.add(site)
                self.add_type(self.spec_object(name, schema, site, f"openapi:{site}"))
                return {"kind": "named", "name": name}, nullable
            extra = schema.get("additionalProperties", True)
            if isinstance(extra, dict):
                values, values_nullable = self.spec_ref(extra, site + "{}")
                if values_nullable:
                    raise BuildError(f"{site}: nullable map values are not supported")
                return {"kind": "map", "values": values}, nullable
            return {"kind": "map", "values": {"kind": "any"}}, nullable
        raise BuildError(f"{site}: unsupported schema type {kind!r}")

    def component_name(self, component: str) -> str:
        name = self.names.get(component)
        if name is None:
            raise BuildError(f"component {component} has no SDK name in overlay names.components")
        return name

    def spec_object(self, name: str, schema: dict, site: str, source: str) -> dict:
        if schema.get("type") != "object":
            raise BuildError(f"{site}: expected an object schema")
        required = set(schema.get("required") or [])
        fields = []
        for prop, prop_schema in (schema.get("properties") or {}).items():
            ref, nullable = self.spec_ref(prop_schema, f"{site}.{prop}")
            fields.append(
                {
                    "name": prop,
                    "type": ref,
                    "required": prop in required,
                    "nullable": nullable,
                    "doc": first_paragraph(prop_schema.get("description")),
                }
            )
        missing = required - {f["name"] for f in fields}
        if missing:
            raise BuildError(f"{site}: required names no property: {sorted(missing)}")
        return {
            "kind": "object",
            "name": name,
            "doc": first_paragraph(schema.get("description")),
            "fields": fields,
            "sources": [source],
        }

    def convert_components(self) -> None:
        components = self.spec["components"]["schemas"]
        # The capabilities manifest supplies the per-operation live schemas.
        # Shared components (e.g. LivePage on sales) still use OpenAPI.
        unnamed = sorted(
            name for name in components if name not in self.names
            and not name.startswith("Live") and name != "SteamBuyOrderBook"
        )
        extra = sorted(set(self.names) - set(components))
        if unnamed or extra:
            raise BuildError(f"overlay names.components: unnamed {unnamed}, unknown {extra}")
        for component in sorted(self.names):
            # The public capabilities component is an open object. Its typed
            # envelope comes from the same manifest as the live operations.
            if component == "LiveCapabilitiesResponse":
                continue
            self.add_type(
                self.spec_object(
                    self.names[component], components[component], component, f"openapi:{COMPONENT}{component}"
                )
            )

    # -- overlay types ------------------------------------------------------

    def overlay_field(self, owner: str, name: str, spec: dict) -> dict:
        allowed = {"type", "required", "nullable", "doc", "large_integer"}
        unknown = set(spec) - allowed
        if unknown:
            raise BuildError(f"overlay field {owner}.{name}: unknown keys {sorted(unknown)}")
        field = {
            "name": name,
            "type": parse_ref(spec["type"]),
            "required": bool(spec.get("required", False)),
            "nullable": bool(spec.get("nullable", False)),
            "doc": spec.get("doc", ""),
        }
        if spec.get("large_integer"):
            field["large_integer"] = True
        return field

    def apply_overlay_types(self) -> None:
        for name, entry in self.overlay.get("types", {}).items():
            if "fields" in entry or "values" in entry:
                if name in self.types:
                    raise BuildError(f"overlay types.{name} redefines an existing type; patch it instead")
                if "values" in entry:
                    self.add_type(
                        {
                            "kind": "enum",
                            "name": name,
                            "values": list(entry["values"]),
                            "doc": entry.get("doc", ""),
                            "sources": ["overlay"],
                        }
                    )
                    continue
                self.add_type(
                    {
                        "kind": "object",
                        "name": name,
                        "doc": entry.get("doc", ""),
                        "fields": [self.overlay_field(name, f, s) for f, s in entry["fields"].items()],
                        "sources": ["overlay"],
                    }
                )
                continue
            target = self.types.get(name)
            if target is None or target["kind"] != "object":
                raise BuildError(f"overlay types.{name} patches a type that does not exist")
            known = {"add_fields", "set_fields", "optional_fields", "required_fields", "field_order", "doc"}
            unknown = set(entry) - known
            if unknown:
                raise BuildError(f"overlay types.{name}: unknown keys {sorted(unknown)}")
            if "doc" in entry:
                target["doc"] = entry["doc"]
            present = {f["name"]: f for f in target["fields"]}
            for field_name, spec in (entry.get("add_fields") or {}).items():
                if field_name in present:
                    raise BuildError(f"overlay types.{name}.add_fields.{field_name} already exists")
                target["fields"].append(self.overlay_field(name, field_name, spec))
            for field_name, spec in (entry.get("set_fields") or {}).items():
                if field_name not in present:
                    raise BuildError(f"overlay types.{name}.set_fields.{field_name} does not exist")
                field = present[field_name]
                for key in ("required", "nullable", "large_integer"):
                    if key in spec:
                        field[key] = bool(spec[key])
                if "type" in spec:
                    field["type"] = parse_ref(spec["type"])
                if "doc" in spec:
                    field["doc"] = spec["doc"]
            for key in ("optional_fields", "required_fields"):
                if key not in entry:
                    continue
                chosen = entry[key]
                if chosen != "all" and not set(chosen) <= present.keys():
                    raise BuildError(f"overlay types.{name}.{key} names an unknown field")
                for field in target["fields"]:
                    if chosen == "all" or field["name"] in chosen:
                        field["required"] = key == "required_fields"
            if "field_order" in entry:
                order = entry["field_order"]
                fields = {f["name"]: f for f in target["fields"]}
                if len(order) != len(fields) or set(order) != fields.keys():
                    raise BuildError(f"overlay types.{name}.field_order must list every field exactly once")
                target["fields"] = [fields[field] for field in order]
            target["sources"] = sorted(set(target["sources"]) | {"overlay"})

    # -- live -------------------------------------------------------------

    def live_structure_key(self, schema: Any) -> Any:
        """A schema with documentation and validation-only keywords removed."""
        drop = {
            "description",
            "pattern",
            "maxLength",
            "minLength",
            "maximum",
            "minimum",
            "default",
            "examples",
            "$schema",
            "title",
            "maxItems",
            "minItems",
        }
        if isinstance(schema, dict):
            return {k: self.live_structure_key(v) for k, v in sorted(schema.items()) if k not in drop}
        if isinstance(schema, list):
            return [self.live_structure_key(v) for v in schema]
        return schema

    def live_ref(self, schema: dict, root: dict, site: str, parent: str, field: str, ctx: dict) -> tuple[dict, bool]:
        """Convert a live response subschema to (type ref, nullable)."""
        if "$ref" in schema:
            target = schema["$ref"]
            if not target.startswith("#/$defs/"):
                raise BuildError(f"{site}: unsupported $ref {target}")
            def_name = target[len("#/$defs/") :]
            return {"kind": "named", "name": self.live_def(def_name, root, ctx)}, False
        for combiner in ("anyOf", "oneOf"):
            if combiner in schema and "type" not in schema:
                branches = schema[combiner]
                nulls = [b for b in branches if b.get("type") == "null"]
                rest = [b for b in branches if b.get("type") != "null"]
                if len(rest) == 1:
                    ref, nullable = self.live_ref(rest[0], root, site, parent, field, ctx)
                    return ref, nullable or bool(nulls)
                return {"kind": "any"}, bool(nulls)
        kind = schema.get("type")
        nullable = False
        if isinstance(kind, list):
            nullable = "null" in kind
            rest = [k for k in kind if k != "null"]
            kind = rest[0] if len(rest) == 1 else None
            if kind is None:
                return {"kind": "any"}, nullable
        if "enum" in schema or "const" in schema:
            values = schema.get("enum") or [schema["const"]]
            values = [v for v in values if v is not None]
            nullable = nullable or None in (schema.get("enum") or [])
            if all(isinstance(v, str) for v in values):
                return self.live_enum(values, site), nullable
            return {"kind": "any"}, nullable
        if kind is None:
            return {"kind": "any"}, nullable
        if kind == "string":
            ref: dict[str, Any] = {"kind": "string"}
            if schema.get("format") in ("date-time", "date", "uuid"):
                ref["format"] = schema["format"]
            return ref, nullable
        if kind in ("integer", "number", "boolean"):
            return {"kind": kind}, nullable
        if kind == "array":
            items, _ = self.live_ref(schema.get("items", {}), root, site + "[]", parent, field, ctx)
            return {"kind": "array", "items": items}, nullable
        if kind == "object":
            if schema.get("properties"):
                return {"kind": "named", "name": self.live_inline(schema, root, site, parent, field, ctx)}, nullable
            return {"kind": "map", "values": {"kind": "any"}}, nullable
        raise BuildError(f"{site}: unsupported live schema type {kind!r}")

    def live_enum(self, values: list[str], site: str) -> dict:
        names = dict(self.overlay["live"].get("enums", {}))
        names.update({n: d for n, d in self.overlay.get("types", {}).items() if "values" in d})
        matches = [n for n, v in names.items() if sorted(v["values"]) == sorted(values)]
        if len(matches) != 1:
            raise BuildError(f"live enum at {site} with values {values}: name it in overlay live.enums")
        name = matches[0]
        self.add_type(
            {
                "kind": "enum",
                "name": name,
                "values": list(names[name]["values"]),
                "doc": names[name].get("doc", ""),
                "sources": ["live_capabilities"],
            }
        )
        return {"kind": "named", "name": name}

    def live_object(self, name: str, schema: dict, root: dict, site: str, ctx: dict) -> dict:
        """An object, or a union of objects merged into one (fields optional unless in every branch)."""
        branches = [schema]
        note = ""
        if "properties" not in schema and ("anyOf" in schema or "oneOf" in schema):
            branches = schema.get("anyOf") or schema.get("oneOf")
            if not all(b.get("type") == "object" and "properties" in b for b in branches):
                raise BuildError(f"{site}: a top-level union of non-objects")
            note = "One of several object shapes on the wire; the fields of all shapes are merged here."
        merged: dict[str, dict] = {}
        order: list[str] = []
        required_all: set[str] | None = None
        for branch in branches:
            required = set(branch.get("required") or [])
            required_all = required if required_all is None else required_all & required
            for prop, prop_schema in branch["properties"].items():
                ref, nullable = self.live_ref(prop_schema, root, f"{site}.{prop}", name, prop, ctx)
                field = {
                    "name": prop,
                    "type": ref,
                    "required": prop in required,
                    "nullable": nullable,
                    "doc": first_paragraph(prop_schema.get("description")),
                }
                if prop in merged:
                    if merged[prop]["type"] != ref:
                        raise BuildError(f"{site}.{prop}: branches disagree on the type")
                    merged[prop]["nullable"] = merged[prop]["nullable"] or nullable
                    continue
                merged[prop] = field
                order.append(prop)
        for prop in order:
            merged[prop]["required"] = prop in (required_all or set())
        doc = " ".join(x for x in (first_paragraph(schema.get("description")), note) if x)
        return {
            "kind": "object",
            "name": name,
            "doc": doc,
            "fields": [merged[p] for p in order],
            "sources": [f"live_capabilities:{site}"],
        }

    def live_def(self, def_name: str, root: dict, ctx: dict) -> str:
        """A $defs entry: one IR type per def name across all operations, checked identical."""
        name = self.overlay["live"].get("def_names", {}).get(def_name, "Live" + pascal(def_name))
        schema = root["$defs"][def_name]
        key = json.dumps(self.live_structure_key(schema), sort_keys=True)
        seen = ctx["defs"].get(name)
        if seen is not None:
            if seen != key:
                raise BuildError(f"live $defs/{def_name} differs between operations; name the variants in the overlay")
            return name
        ctx["defs"][name] = key
        entry = self.live_object(name, schema, root, f"{ctx['site']}#/$defs/{def_name}", ctx)
        self.add_live_type(entry, key)
        return name

    def live_inline(self, schema: dict, root: dict, site: str, parent: str, field: str, ctx: dict) -> str:
        """An inline object: structurally identical ones share one name.

        The candidate name is <Parent><Field>; overlay live.inline_names renames a
        candidate, and the first candidate (sorted) of a structural group wins.
        """
        key = json.dumps(self.live_structure_key(schema), sort_keys=True)
        candidate = parent + pascal(field)
        name = self.overlay["live"].get("inline_names", {}).get(candidate, candidate)
        first = ctx["inline"].setdefault(key, name)
        if first != name:
            raise BuildError(
                f"{site}: inline object {name} has the same structure as {first}; "
                "map both candidates to one name in overlay live.inline_names"
            )
        existing = self.types.get(name)
        if existing is None:
            self.add_live_type(self.live_object(name, schema, root, site, ctx), key)
        elif "_live_key" in existing:
            if existing["_live_key"] != key:
                raise BuildError(f"{site}: {name} names two different structures")
        else:
            # An overlay-declared type: the live schema must have exactly its fields.
            converted = self.live_object(name, schema, root, site, ctx)
            shape = lambda t: sorted(json.dumps([f["name"], f["type"], f["required"], f["nullable"]], sort_keys=True) for f in t["fields"])  # noqa: E731
            if shape(converted) != shape(existing):
                raise BuildError(f"{site}: live schema differs from overlay type {name}: {shape(converted)}")
            existing["sources"] = sorted(set(existing["sources"]) | set(converted["sources"]))
        return name

    def add_live_type(self, entry: dict, key: str) -> None:
        existing = self.types.get(entry["name"])
        if existing is not None:
            if existing.get("_live_key") != key:
                raise BuildError(f"live type {entry['name']} collides with a different type")
            existing["sources"] = sorted(set(existing["sources"]) | set(entry["sources"]))
            return
        entry["_live_key"] = key
        self.types[entry["name"]] = entry

    def live_request_fields(self, root: dict, schema: dict, acc: dict, depth: int = 0) -> None:
        """Top-level body fields across combined forms and local refs (the gateway's rule)."""
        if depth > 16 or not isinstance(schema, dict):
            return
        if "$ref" in schema:
            self.live_request_fields(root, root["$defs"][schema["$ref"].split("/")[-1]], acc, depth + 1)
        for prop, prop_schema in (schema.get("properties") or {}).items():
            acc.setdefault(prop, []).append(prop_schema)
        for combiner in ("oneOf", "anyOf", "allOf"):
            for branch in schema.get(combiner, []):
                self.live_request_fields(root, branch, acc, depth + 1)
        for key in ("if", "then", "else"):
            if key in schema:
                self.live_request_fields(root, schema[key], acc, depth + 1)

    def live_params(self, name: str, market: str, operation: str, schema: dict, options: bool) -> str:
        live = self.overlay["live"]
        acc: dict[str, list] = {}
        self.live_request_fields(schema, schema, acc)
        excluded = set(live["excluded_request_fields"])
        fields = []
        for prop in sorted(set(acc) - excluded | {"cursor"}):
            spec = live["request_fields"].get(prop)
            if spec is None:
                raise BuildError(f"live {market}/{operation}: request field {prop!r} has no overlay live.request_fields entry")
            type_text = spec["type"]
            if "list_type" in spec and any("array" in json.dumps(s) for s in acc.get(prop, [])):
                type_text = spec["list_type"]
            docs = [first_paragraph(s.get("description")) for s in acc.get(prop, []) if s.get("description")]
            fields.append(
                {
                    "name": prop,
                    "type": parse_ref(type_text),
                    "required": False,
                    "nullable": False,
                    "doc": spec.get("doc") or (docs[0] if docs else ""),
                }
            )
        kind = "options" if options else "data"
        self.add_type(
            {
                "kind": "object",
                "name": name,
                "doc": f"Body for POST /v1/live/{market}/{operation}{'/options' if options else ''}. "
                "Every field is optional here because {cursor} alone is also a valid body; "
                "the server enforces required_fields and required_any_of.",
                "fields": fields,
                "sources": [f"live_capabilities:{market}/{operation}.{'options_schema' if options else 'request_schema'}"],
                "live_body": kind,
            }
        )
        return name

    def convert_live(self) -> None:
        live = self.overlay["live"]
        if self.capabilities.get("contract_version") != live["contract_version"]:
            raise BuildError(
                f"live capabilities contract_version {self.capabilities.get('contract_version')} "
                f"!= overlay live.contract_version {live['contract_version']}"
            )
        ctx: dict[str, Any] = {"defs": {}, "inline": {}, "site": ""}
        envelope = self.types.get(live["envelope"])
        if envelope is None:
            raise BuildError(f"overlay live.envelope {live['envelope']} is not a type")
        data_types: dict[str, str] = {}
        seen_pairs = set()
        for market_doc in sorted(self.capabilities["markets"], key=lambda m: m["market"]):
            market = market_doc["market"]
            for operation in sorted(market_doc["operations"]):
                op = market_doc["operations"][operation]
                pair = f"{market}/{operation}"
                seen_pairs.add(pair)
                names = live["pairs"].get(pair)
                if names is None:
                    raise BuildError(f"live pair {pair} has no overlay live.pairs entry")
                ctx["site"] = f"{pair}.response_schema"
                response_schema = op["response_schema"]
                data_name = names["data"]
                key = json.dumps(self.live_structure_key({k: v for k, v in response_schema.items() if k != "$defs"}), sort_keys=True)
                if data_name in data_types:
                    if data_types[data_name] != key:
                        raise BuildError(f"live data type {data_name} is used by pairs with different response_schema")
                else:
                    data_types[data_name] = key
                    entry = self.live_object(data_name, response_schema, response_schema, ctx["site"], ctx)
                    form = "Structured data (raw_response:false)" if self.live_has_raw(op) else "Structured data"
                    entry["doc"] = entry["doc"] or f"{form} for {', '.join(sorted(p for p, n in live['pairs'].items() if n['data'] == data_name))}."
                    self.add_live_type(entry, key)
                response_name = names["response"]
                if response_name not in self.types:
                    clone = copy.deepcopy(envelope)
                    clone["name"] = response_name
                    clone["doc"] = f"Live data response with structured data ({data_name})."
                    clone["sources"] = ["overlay", "live_capabilities"]
                    for field in clone["fields"]:
                        if field["name"] == "data":
                            field["type"] = {"kind": "named", "name": data_name}
                    self.types[response_name] = clone
                stem = f"Live{live['type_words'][market]}{pascal(operation)}"
                params = self.live_params(stem + "Params", market, operation, op["request_schema"], options=False)
                options_params = self.live_params(stem + "OptionsParams", market, operation, op["options_schema"], options=True)
                self.add_live_operations(market, operation, op, market_doc, response_name, params, options_params)
        missing = sorted(set(live["pairs"]) - seen_pairs)
        if missing:
            raise BuildError(f"overlay live.pairs names pairs the capabilities lack: {missing}")
        for entry in self.types.values():
            entry.pop("_live_key", None)

    def live_has_raw(self, op: dict) -> bool:
        """False for an operation with one response format: its request takes no raw_response."""
        fields: dict[str, list] = {}
        self.live_request_fields(op["request_schema"], op["request_schema"], fields)
        return "raw_response" in fields

    def add_live_operations(self, market, operation, op, market_doc, response_name, params, options_params) -> None:
        live = self.overlay["live"]
        has_raw = self.live_has_raw(op)
        base_id = f"live.{market}.{operation}"
        paginated = op.get("page_size") is not None or any(
            (mode or {}).get("page_size") is not None for mode in (op.get("listing_modes") or {}).values()
        )
        rows = live["rows"].get(f"{market}/{operation}")
        info = {
            "market": market,
            "operation": operation,
            "currency": market_doc.get("currency"),
            "page_size": op.get("page_size"),
            "listing_modes": op.get("listing_modes") or {},
            "default_listing_type": op.get("default_listing_type"),
            "required_fields": op.get("required_fields") or [],
            "required_any_of": op.get("required_any_of") or [],
            "sort_fields": op.get("sort_fields") or [],
            "structured_op": base_id,
            "raw_op": base_id + "_raw" if has_raw else None,
            "options_op": base_id + "_options",
            "data_path": op["path"],
            "options_path": op["options_path"],
        }
        if op["path"] != f"/v1/live/{market}/{operation}" or op["options_path"] != op["path"] + "/options":
            raise BuildError(f"live {market}/{operation}: unexpected paths {op['path']} {op['options_path']}")
        common = {
            "http_method": "POST",
            "params_in": "body",
            "status": live["status"],
            "plans": list(live["plans"]),
            "chunking": None,
        }

        def pagination(rows_path):
            if not paginated:
                return None
            return {
                "cursor_field": "cursor",
                "next_cursor_path": ["page", "next_cursor"],
                "rows_path": rows_path,
                "continuation": "cursor_only",
            }

        self.add_operation(
            {
                **common,
                "id": base_id,
                "namespace": ["live", market],
                "name": operation,
                "path": op["path"],
                "params": params,
                "response": response_name,
                "body_constants": {"raw_response": False} if has_raw else {},
                "pagination": pagination(rows),
                "live": {**info, "variant": "structured"},
                "doc": f"Live {market} {operation}, structured rows{' (raw_response:false)' if has_raw else ''}.",
            }
        )
        if has_raw:
            self.add_operation(
                {
                    **common,
                    "id": base_id + "_raw",
                    "namespace": ["live", market],
                    "name": operation + "_raw",
                    "path": op["path"],
                    "params": params,
                    "response": live["envelope"],
                    "body_constants": {},
                    "pagination": pagination(None),
                    "live": {**info, "variant": "raw"},
                    "doc": f"Live {market} {operation}, marketplace data in the raw response envelope (raw_response omitted, server default true).",
                }
            )
        self.add_operation(
            {
                **common,
                "id": base_id + "_options",
                "namespace": ["live", market],
                "name": operation + "_options",
                "path": op["options_path"],
                "params": options_params,
                "response": live["options_response"],
                "body_constants": {},
                "pagination": {
                    "cursor_field": "cursor",
                    "next_cursor_path": ["page", "next_cursor"],
                    "rows_path": ["options"],
                    "continuation": "cursor_only",
                },
                "live": {**info, "variant": "options"},
                "doc": f"Catalog choices for one request field of live {market} {operation}.",
            }
        )

    # -- operations ---------------------------------------------------------

    def add_operation(self, op: dict) -> None:
        if op["id"] in self.operations:
            raise BuildError(f"operation {op['id']} defined twice")
        if op.get("live"):
            # Raw and structured calls share a path. Options have a separate one.
            route = self.spec["paths"].get(op["path"], {}).get("post")
            if not route:
                raise BuildError(f"live path {op['path']} missing from public spec")
            op["openapi_operation_id"] = route["operationId"]
        self.operations[op["id"]] = op

    def spec_operation(self, operation_id: str) -> tuple[str, str, dict]:
        for path, item in self.spec["paths"].items():
            for method, op in item.items():
                if isinstance(op, dict) and op.get("operationId") == operation_id:
                    return method.upper(), path, op
        raise BuildError(f"openapi operationId {operation_id} not found")

    def convert_operations(self) -> None:
        overlay_ops = self.overlay["operations"]
        mapped = {spec.get("openapi") for spec in overlay_ops.values() if spec.get("openapi")}
        mapped.update(op["openapi_operation_id"] for op in self.operations.values() if op.get("live"))
        all_ids = {
            op["operationId"]
            for item in self.spec["paths"].values()
            for op in item.values()
            if isinstance(op, dict) and "operationId" in op
        }
        if all_ids - mapped:
            raise BuildError(f"public operations missing from overlay operations: {sorted(all_ids - mapped)}")
        for op_id, spec in overlay_ops.items():
            known = {
                "openapi", "method", "path", "params", "params_in", "response", "status", "plans",
                "chunking", "pagination", "query", "doc", "auth",
            }
            unknown = set(spec) - known
            if unknown:
                raise BuildError(f"overlay operations.{op_id}: unknown keys {sorted(unknown)}")
            parts = op_id.split(".")
            entry: dict[str, Any] = {
                "id": op_id,
                "namespace": parts[:-1],
                "name": parts[-1],
                "status": spec["status"],
                "plans": list(spec["plans"]),
                "chunking": spec.get("chunking"),
                "pagination": spec.get("pagination"),
                "body_constants": {},
                "live": None,
                "auth": spec.get("auth", "bearer"),
                "openapi_operation_id": spec.get("openapi"),
            }
            if spec.get("openapi"):
                method, path, op = self.spec_operation(spec["openapi"])
                entry["http_method"], entry["path"] = method, path
                entry["doc"] = spec.get("doc") or op.get("summary", "")
                entry["response"] = self.spec_response(op, spec["openapi"])
                entry["params"], entry["params_in"] = self.spec_params(op, spec, op_id)
                if spec.get("response") and spec["response"] != entry["response"]:
                    raise BuildError(f"operations.{op_id}.response {spec['response']} != spec {entry['response']}")
            else:
                for key in ("method", "path", "response"):
                    if key not in spec:
                        raise BuildError(f"overlay operations.{op_id}: unreleased operation needs {key}")
                entry["http_method"], entry["path"] = spec["method"], spec["path"]
                entry["doc"] = spec.get("doc", "")
                entry["response"] = spec["response"]
                entry["params"] = spec.get("params")
                entry["params_in"] = spec.get("params_in", "body" if spec["method"] == "POST" else "query")
            if entry["params"] is None:
                entry["params_in"] = None
            if entry["params_in"] == "query":
                entry["query_encoding"] = {
                    name: rule["encoding"] for name, rule in (spec.get("query") or {}).items() if "encoding" in rule
                }
            self.add_operation(entry)

    def spec_response(self, op: dict, operation_id: str) -> str:
        schema = op["responses"]["200"]["content"]["application/json"]["schema"]
        if "$ref" not in schema:
            raise BuildError(f"{operation_id}: 200 response is not a component ref")
        return self.component_name(schema["$ref"][len(COMPONENT) :])

    def spec_params(self, op: dict, spec: dict, op_id: str) -> tuple[str | None, str | None]:
        body = op.get("requestBody")
        parameters = op.get("parameters") or []
        if body and parameters:
            raise BuildError(f"{op_id}: body and query parameters together are not supported")
        if body:
            schema = body["content"]["application/json"]["schema"]
            name = self.component_name(schema["$ref"][len(COMPONENT) :])
            if spec.get("params") and spec["params"] != name:
                raise BuildError(f"operations.{op_id}.params {spec['params']} != spec body {name}")
            return name, "body"
        if not parameters:
            if spec.get("params"):
                raise BuildError(f"operations.{op_id}: spec has no parameters but overlay names params")
            return None, None
        name = spec.get("params")
        if not name:
            raise BuildError(f"operations.{op_id}: GET with query parameters needs an overlay params name")
        fields = []
        overrides = spec.get("query") or {}
        for parameter in parameters:
            if "$ref" in parameter:
                parameter = self.spec["components"]["parameters"][parameter["$ref"].split("/")[-1]]
            if parameter.get("in") != "query":
                raise BuildError(f"{op_id}: only query parameters are supported")
            pname = parameter["name"]
            site = f"param:{pname}"
            override = overrides.get(pname)
            if override and override.get("type"):
                ref = parse_ref(override["type"])
            else:
                ref, _ = self.spec_ref(parameter["schema"], site)
            fields.append(
                {
                    "name": pname,
                    "type": ref,
                    "required": bool(parameter.get("required")),
                    "nullable": False,
                    "doc": first_paragraph(parameter.get("description")),
                }
            )
        self.add_type(
            {
                "kind": "object",
                "name": name,
                "doc": f"Query parameters for {op['summary'] if 'summary' in op else op_id}.",
                "fields": fields,
                "sources": [f"openapi:{op.get('operationId')}.parameters"],
            }
        )
        return name, "query"

    # -- finish -------------------------------------------------------------

    def resolve_roles(self) -> None:
        """Mark each type request and/or response by reachability; enum strictness follows."""
        for entry in self.types.values():
            entry["roles"] = []

        def walk(name: str, role: str, seen: set) -> None:
            if name in seen:
                return
            seen.add(name)
            entry = self.types.get(name)
            if entry is None:
                raise BuildError(f"reference to undefined type {name}")
            if role not in entry["roles"]:
                entry["roles"].append(role)
            if entry["kind"] == "object":
                for field in entry["fields"]:
                    for ref in ref_names(field["type"]):
                        walk(ref, role, seen)

        for op in self.operations.values():
            if op.get("params"):
                walk(op["params"], "request", set())
            walk(op["response"], "response", set())
        for name in self.overlay["runtime"].get("extra_response_types", []):
            walk(name, "response", set())
        unused = sorted(n for n, t in self.types.items() if not t["roles"])
        for name in unused:
            del self.types[name]
        self.dropped = unused
        for entry in self.types.values():
            entry["roles"] = sorted(entry["roles"])
            if entry["kind"] == "enum":
                entry["strict"] = "request" in entry["roles"]

    def check_overlay_usage(self) -> None:
        unused_inline = sorted(set(self.inline_names) - self.used_inline)
        if unused_inline:
            raise BuildError(f"overlay names.inline entries match no inline schema: {unused_inline}")
        declared_sites = {s for d in self.enum_defs.values() for s in d.get("sites", [])}
        stray = sorted(declared_sites - self.used_enum_sites)
        if stray:
            raise BuildError(f"overlay enum sites match nothing: {stray}")
        for op in self.operations.values():
            chunk = op.get("chunking")
            if chunk:
                params = self.types[op["params"]]
                field = next((f for f in params["fields"] if f["name"] == chunk["items_field"]), None)
                if field is None or field["type"] != {"kind": "array", "items": {"kind": "string"}}:
                    raise BuildError(f"{op['id']}: chunking items_field {chunk['items_field']} is not array<string>")
                if chunk["merge"] == "variants":
                    item_type = self.chunk_item_type(op)
                    names = {f["name"] for f in self.types[item_type]["fields"]}
                    if chunk["base_series_field"] not in names or "variants" not in names:
                        raise BuildError(f"{op['id']}: {item_type} lacks {chunk['base_series_field']} or variants")
            page = op.get("pagination")
            if page and page.get("rows_path"):
                self.check_path(op["response"], page["rows_path"], op["id"])
            if page:
                self.check_path(op["response"], page["next_cursor_path"], op["id"])

    # -- rows -------------------------------------------------------------

    def field_named(self, type_name: str, field_name: str, where: str) -> dict:
        field = next((f for f in self.types[type_name]["fields"] if f["name"] == field_name), None)
        if field is None:
            raise BuildError(f"rows {where}: {type_name} has no field {field_name}")
        return field

    def named_object(self, ref: dict, where: str) -> str:
        if ref["kind"] != "named" or self.types[ref["name"]]["kind"] != "object":
            raise BuildError(f"rows {where}: expected an object type, got {ref}")
        return ref["name"]

    def scalar_columns(self, type_name: str, skip: set[str], prefix: list[str] | None = None) -> list[list[str]]:
        """Paths of every scalar under type_name in IR field order, nested objects
        flattened depth-first; arrays, maps, `any` and the names in skip left out."""
        out: list[list[str]] = []
        for field in self.types[type_name]["fields"]:
            if not prefix and field["name"] in skip:
                continue
            ref = field["type"]
            path = (prefix or []) + [field["name"]]
            if ref["kind"] == "named":
                target = self.types[ref["name"]]
                if target["kind"] == "object":
                    out += self.scalar_columns(ref["name"], set(), path)
                else:
                    out.append(path)  # an enum is a string scalar
            elif ref["kind"] in ("string", "integer", "number", "boolean"):
                out.append(path)
        return out

    def build_rows(self) -> dict:
        """The `rows` table: per response type, how the generic flattener walks it.

        See the `rows` section of spec/overlay.yaml and conformance R29-R31.
        Columns: key and variant (root items), response_columns, then each
        level's scalars, outermost first. A level-0 `market_hash_name` repeats
        the key and is left out; any other repeated column name is an error.
        """
        table: dict[str, dict] = {}
        for response, spec in self.overlay.get("rows", {}).items():
            where = response
            if response not in self.types:
                raise BuildError(f"rows: unknown response type {response}")
            unknown = set(spec) - {"root", "series", "key_column", "response_columns"}
            if unknown:
                raise BuildError(f"rows {where}: unknown keys {sorted(unknown)}")
            root = spec["root"]
            columns: list[dict] = []
            levels: list[dict] = []
            variants = False
            if root == "items":
                items = self.field_named(response, "items", where)["type"]
                if items["kind"] != "map":
                    raise BuildError(f"rows {where}: items is not a map")
                entry = self.named_object(items["values"], where)
                variant_type = None
                vfield = next((f for f in self.types[entry]["fields"] if f["name"] == "variants"), None)
                if vfield is not None and vfield["type"]["kind"] == "map":
                    variants = True
                    variant_type = self.named_object(vfield["type"]["values"], where)
                columns.append({"name": "market_hash_name", "from": "key"})
                if variants:
                    columns.append({"name": "variant", "from": "variant"})
                if any(f["name"] == "currency" for f in self.types[response]["fields"]):
                    columns.append({"name": "currency", "from": "response", "path": ["currency"]})
            elif root == "response":
                entry, variant_type = response, None
                for name in spec.get("response_columns", []):
                    self.field_named(response, name, where)
                    columns.append({"name": name, "from": "response", "path": [name]})
            else:
                raise BuildError(f"rows {where}: root must be items or response")
            if root == "items" and spec.get("response_columns"):
                raise BuildError(f"rows {where}: response_columns is for root response")

            series = list(spec.get("series", []))
            current = entry
            current_variant = variant_type
            level_columns: list[tuple[int, list[list[str]]]] = []
            for index in range(len(series) + 1):
                step = series[index] if index < len(series) else None
                step_field = step[:-2] if step and step.endswith(".*") else step
                skip = {"variants"} | ({step_field} if step_field else set())
                if index == 0 and root == "response":
                    paths: list[list[str]] = []  # only response_columns come from the root
                else:
                    paths = self.scalar_columns(current, skip)
                    if index == 0 and current_variant:
                        # Fields only a variant entry has (name, display_name,
                        # version) follow the variant column.
                        have = {tuple(p) for p in paths}
                        extras = [p for p in self.scalar_columns(current_variant, skip) if tuple(p) not in have]
                        at = next(i for i, c in enumerate(columns) if c["name"] == "variant") + 1
                        for offset, path in enumerate(extras):
                            columns.insert(at + offset, {"name": "_".join(path), "from": "level", "level": 0, "path": path})
                    if index == 0 and root == "items":
                        paths = [p for p in paths if p != ["market_hash_name"]]
                level_columns.append((index, paths))
                if step is None:
                    break
                field = self.field_named(current, step_field, where)
                if step.endswith(".*"):
                    holder = self.named_object(field["type"], where)
                    member_types = {json.dumps(f["type"], sort_keys=True) for f in self.types[holder]["fields"]}
                    if len(member_types) != 1:
                        raise BuildError(f"rows {where}: {holder} fields do not share one type")
                    if "key_column" not in spec:
                        raise BuildError(f"rows {where}: {step} needs key_column")
                    levels.append({
                        "kind": "fields",
                        "field": step_field,
                        "key_column": spec["key_column"],
                        "keys": [f["name"] for f in self.types[holder]["fields"]],
                    })
                    level_columns.append((index + 1, [["__key__"]]))
                    current = self.named_object(self.types[holder]["fields"][0]["type"], where)
                else:
                    if field["type"]["kind"] != "array":
                        raise BuildError(f"rows {where}: series step {step} is not an array")
                    levels.append({"kind": "array", "field": step_field})
                    current = self.named_object(field["type"]["items"], where)
                current_variant = None
            if len(levels) != len(series):
                raise BuildError(f"rows {where}: series and levels disagree")

            # Level numbers count the entry as 0; a fields level adds its key
            # column at the level it produces.
            seen = {c["name"] for c in columns}
            for level, paths in level_columns:
                for path in paths:
                    if path == ["__key__"]:
                        name = spec["key_column"]
                        column = {"name": name, "from": "level_key", "level": level}
                    else:
                        name = "_".join(path)
                        column = {"name": name, "from": "level", "level": level, "path": path}
                    if name in seen:
                        raise BuildError(f"rows {where}: column {name} repeats")
                    seen.add(name)
                    columns.append(column)
            table[response] = {"root": root, "variants": variants, "levels": levels, "columns": columns}
        return dict(sorted(table.items()))

    def chunk_item_type(self, op: dict) -> str:
        response = self.types[op["response"]]
        items = next(f for f in response["fields"] if f["name"] == "items")
        if items["type"]["kind"] != "map" or items["type"]["values"]["kind"] != "named":
            raise BuildError(f"{op['id']}: response items is not a map of a named type")
        return items["type"]["values"]["name"]

    def check_path(self, type_name: str, path: list[str], op_id: str) -> None:
        current = {"kind": "named", "name": type_name}
        for step in path:
            if current["kind"] != "named" or self.types[current["name"]]["kind"] != "object":
                raise BuildError(f"{op_id}: path {path} leaves an object at {step}")
            field = next((f for f in self.types[current["name"]]["fields"] if f["name"] == step), None)
            if field is None:
                raise BuildError(f"{op_id}: path {path}: {current['name']} has no field {step}")
            current = field["type"]

    def build(self) -> dict:
        self.convert_components()
        self.apply_overlay_types()
        self.convert_live()
        self.convert_operations()
        self.add_live_capabilities_operation()
        self.resolve_roles()
        self.check_overlay_usage()
        types = {name: self.types[name] for name in sorted(self.types)}
        for entry in types.values():
            entry["sources"] = sorted(set(entry["sources"]))
        operations = [self.operations[k] for k in sorted(self.operations)]
        for op in operations:
            op.setdefault("query_encoding", {})
            op.setdefault("auth", "bearer")
        drop_usd_labels(types)
        drop_usd_labels(operations)
        rows = self.build_rows()
        return {
            "ir_version": IR_VERSION,
            "generated_by": "codegen/build_ir.py",
            "inputs": {
                "public_openapi": {"path": rel(PUBLIC_SPEC), "sha256": sha256(PUBLIC_SPEC)},
                "overlay": {"path": rel(OVERLAY), "sha256": sha256(OVERLAY)},
                "live_capabilities": {"path": rel(LIVE_CAPABILITIES), "sha256": sha256(LIVE_CAPABILITIES)},
            },
            "runtime": self.overlay["runtime"]["defaults"],
            "naming": self.overlay["naming"],
            "fixtures": dict(sorted(self.overlay["fixtures"].items())),
            "operations": operations,
            "rows": rows,
            "types": types,
        }

    def add_live_capabilities_operation(self) -> None:
        # Declared in overlay operations like any unreleased route; nothing extra here.
        if "live.capabilities" not in self.operations:
            raise BuildError("overlay operations must declare live.capabilities")


def build() -> str:
    builder = Builder(load_yaml(PUBLIC_SPEC), load_yaml(OVERLAY), load_json(LIVE_CAPABILITIES))
    ir = builder.build()
    for name in builder.dropped:
        print(f"note: type {name} is reachable from no operation and is left out of the IR", file=sys.stderr)
    for op in ir["fixtures"].values():
        if op not in {o["id"] for o in ir["operations"]}:
            raise BuildError(f"overlay fixtures names unknown operation {op}")
    return dumps(ir)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="exit 1 if spec/ir.json is stale; write nothing")
    args = parser.parse_args()
    try:
        text = build()
    except BuildError as exc:
        print(f"build_ir: {exc}", file=sys.stderr)
        return 1
    current = IR_PATH.read_text(encoding="utf-8") if IR_PATH.exists() else None
    if args.check:
        if current != text:
            print(f"build_ir: {rel(IR_PATH)} is stale; run codegen/generate.py", file=sys.stderr)
            return 1
        print(f"build_ir: {rel(IR_PATH)} is current")
        return 0
    if current != text:
        IR_PATH.write_text(text, encoding="utf-8")
        print(f"build_ir: wrote {rel(IR_PATH)}")
    else:
        print(f"build_ir: {rel(IR_PATH)} unchanged")
    return 0


if __name__ == "__main__":
    sys.exit(main())
