"""Paths, deterministic IO, and the type-ref grammar shared by the codegen tools.

Everything here is dev-time tooling. No SDK imports it at runtime.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

import yaml

SDKS = Path(__file__).resolve().parents[1]  # the SDK tree root (spec/, codegen/, go/, python/, typescript/)
SPEC_DIR = SDKS / "spec"
PUBLIC_SPEC = SPEC_DIR / "public-openapi.yaml"
OVERLAY = SPEC_DIR / "overlay.yaml"
IR_PATH = SPEC_DIR / "ir.json"
LIVE_CAPABILITIES = SPEC_DIR / "live-capabilities.json"
FIXTURES = SDKS / "shared" / "fixtures"
CONFORMANCE = SDKS / "conformance"

class BuildError(Exception):
    """A source disagrees with another or with the overlay; the message says where."""


class _UniqueKeyLoader(yaml.SafeLoader):
    """A safe loader that rejects a mapping key given twice (PyYAML keeps the last one silently)."""

    def construct_mapping(self, node: yaml.MappingNode, deep: bool = False) -> dict[Any, Any]:
        seen = set()
        for key_node, _ in node.value:
            key = self.construct_object(key_node, deep=deep)
            if key in seen:
                raise BuildError(f"duplicate key {key!r} at line {key_node.start_mark.line + 1}")
            seen.add(key)
        return super().construct_mapping(node, deep=deep)


def load_yaml(path: Path) -> Any:
    with path.open(encoding="utf-8") as handle:
        return yaml.load(handle, Loader=_UniqueKeyLoader)  # noqa: S506 - SafeLoader subclass


def load_json(path: Path) -> Any:
    with path.open(encoding="utf-8") as handle:
        return json.load(handle)


def dumps(value: Any) -> str:
    """Deterministic JSON: sorted keys, two-space indent, ASCII escapes, trailing newline."""
    return json.dumps(value, indent=2, sort_keys=True, ensure_ascii=True) + "\n"


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def rel(path: Path) -> str:
    """A path relative to the SDK tree root, for messages and IR provenance."""
    try:
        return path.resolve().relative_to(SDKS).as_posix()
    except ValueError:
        return str(path)


# ---------------------------------------------------------------------------
# Type refs
#
# IR form (JSON objects):
#   {"kind": "string", "format"?: "date-time" | "date" | "uuid"}
#   {"kind": "integer"} {"kind": "number"} {"kind": "boolean"} {"kind": "any"}
#   {"kind": "array", "items": REF}
#   {"kind": "map", "values": REF}            JSON object, string keys
#   {"kind": "one_or_many", "items": REF}     one value or an array of them
#   {"kind": "named", "name": TYPE_NAME}
#
# Overlay shorthand (strings), parsed by parse_ref:
#   string  string:date-time  integer  number  boolean  any
#   array<T>  map<T>  one_or_many<T>  TypeName
# ---------------------------------------------------------------------------

PRIMITIVES = {"string", "integer", "number", "boolean", "any"}
FORMATS = {"date-time", "date", "uuid"}
_GENERIC = re.compile(r"^(array|map|one_or_many)<(.+)>$")
_NAME = re.compile(r"^[A-Z][A-Za-z0-9]*$")


def parse_ref(text: str) -> dict[str, Any]:
    text = text.strip()
    match = _GENERIC.match(text)
    if match:
        kind, inner = match.groups()
        key = "values" if kind == "map" else "items"
        return {"kind": kind, key: parse_ref(inner)}
    if ":" in text:
        base, fmt = text.split(":", 1)
        if base != "string" or fmt not in FORMATS:
            raise BuildError(f"bad type ref {text!r}: only string takes a format ({sorted(FORMATS)})")
        return {"kind": "string", "format": fmt}
    if text in PRIMITIVES:
        return {"kind": text}
    if _NAME.match(text):
        return {"kind": "named", "name": text}
    raise BuildError(f"bad type ref {text!r}")


def ref_names(ref: dict[str, Any]) -> list[str]:
    """Every named type a ref mentions."""
    kind = ref["kind"]
    if kind == "named":
        return [ref["name"]]
    if kind in ("array", "one_or_many"):
        return ref_names(ref["items"])
    if kind == "map":
        return ref_names(ref["values"])
    return []


def show_ref(ref: dict[str, Any]) -> str:
    """The overlay shorthand for a ref, for messages."""
    kind = ref["kind"]
    if kind == "named":
        return ref["name"]
    if kind in ("array", "one_or_many"):
        return f"{kind}<{show_ref(ref['items'])}>"
    if kind == "map":
        return f"map<{show_ref(ref['values'])}>"
    if kind == "string" and "format" in ref:
        return f"string:{ref['format']}"
    return kind


def pascal(text: str) -> str:
    """snake_case or kebab-case to PascalCase: listing_detail -> ListingDetail."""
    return "".join(part[:1].upper() + part[1:] for part in re.split(r"[_\-\s]+", text) if part)


def load_ir() -> dict[str, Any]:
    if not IR_PATH.exists():
        raise BuildError(f"{rel(IR_PATH)} is missing; run codegen/generate.py")
    return load_json(IR_PATH)


def validate_ir(ir: dict[str, Any]) -> list[str]:
    """Structural checks every emitter relies on. Returns problems; empty means valid."""
    problems: list[str] = []
    if ir.get("ir_version") != 1:
        problems.append(f"unsupported ir_version {ir.get('ir_version')}")
    types = ir.get("types", {})
    for name, entry in types.items():
        if entry.get("name") != name:
            problems.append(f"type key {name} != name {entry.get('name')}")
        if entry.get("kind") == "object":
            seen = set()
            for field in entry["fields"]:
                if field["name"] in seen:
                    problems.append(f"{name}.{field['name']} declared twice")
                seen.add(field["name"])
                for ref in ref_names(field["type"]):
                    if ref not in types:
                        problems.append(f"{name}.{field['name']} refers to undefined {ref}")
        elif entry.get("kind") == "enum":
            if not entry["values"] or len(set(entry["values"])) != len(entry["values"]):
                problems.append(f"enum {name} has empty or repeated values")
        else:
            problems.append(f"type {name} has unknown kind {entry.get('kind')}")
    ids = set()
    for op in ir.get("operations", []):
        if op["id"] in ids:
            problems.append(f"operation {op['id']} repeated")
        ids.add(op["id"])
        for key in ("params", "response"):
            if op.get(key) and op[key] not in types:
                problems.append(f"{op['id']}.{key} refers to undefined {op[key]}")
        if op["http_method"] not in ("GET", "POST"):
            problems.append(f"{op['id']}: method {op['http_method']}")
        if bool(op.get("params")) != bool(op.get("params_in")):
            problems.append(f"{op['id']}: params and params_in disagree")
    return problems
