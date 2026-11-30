#!/usr/bin/env python3
"""Validate every shared fixture against its operation's IR response type.

The fixture manifest (overlay `fixtures`, copied into ir.json) names the
operation each file answers. A finding is one of:

  undocumented      the wire carries a field the IR type does not declare
  missing_required  the IR declares a required field the wire omits
  null              null where the IR field is not nullable
  type              the JSON type does not match
  enum              a value outside an enum (responses are lenient, so this
                    still parses, but the vocabulary is stale)

Any finding fails the check, unless it is listed in KNOWN_SPEC_GAPS below
with a reason. A fixture file with no manifest entry, or a manifest entry with
no file, also fails.

    uv run --project codegen python codegen/check_fixtures.py [--verbose]
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import defaultdict
from typing import Any

from common import FIXTURES, BuildError, load_ir

RFC3339 = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?(Z|[+-]\d{2}:\d{2})$")
DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

# (category, Type.field) -> why the finding is accepted. Keep this empty unless
# the wire and the spec disagree in a way the overlay cannot model.
KNOWN_SPEC_GAPS: dict[tuple[str, str], str] = {}


class Checker:
    def __init__(self, ir: dict) -> None:
        self.types = ir["types"]
        # (category, location) -> list of example paths
        self.findings: dict[tuple[str, str], list[str]] = defaultdict(list)

    def add(self, category: str, location: str, path: str) -> None:
        self.findings[(category, location)].append(path)

    def check(self, value: Any, ref: dict, nullable: bool, path: str, location: str) -> None:
        if value is None:
            if not nullable:
                self.add("null", location, path)
            return
        kind = ref["kind"]
        if kind == "any":
            return
        if kind == "string":
            if not isinstance(value, str):
                self.add("type", location, f"{path} (expected string, got {type(value).__name__})")
                return
            fmt = ref.get("format")
            if fmt == "date-time" and not RFC3339.match(value):
                self.add("type", location, f"{path} (not RFC 3339: {value!r})")
            if fmt == "date" and not DATE.match(value):
                self.add("type", location, f"{path} (not a date: {value!r})")
            return
        if kind == "integer":
            if isinstance(value, bool) or not isinstance(value, int):
                self.add("type", location, f"{path} (expected integer, got {value!r})")
            return
        if kind == "number":
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                self.add("type", location, f"{path} (expected number, got {value!r})")
            return
        if kind == "boolean":
            if not isinstance(value, bool):
                self.add("type", location, f"{path} (expected boolean, got {value!r})")
            return
        if kind == "array":
            if not isinstance(value, list):
                self.add("type", location, f"{path} (expected array)")
                return
            for index, item in enumerate(value):
                self.check(item, ref["items"], False, f"{path}[{index}]", location + "[]")
            return
        if kind == "map":
            if not isinstance(value, dict):
                self.add("type", location, f"{path} (expected object)")
                return
            for key, item in value.items():
                self.check(item, ref["values"], False, f"{path}[{key!r}]", location + "{}")
            return
        if kind == "one_or_many":
            items = value if isinstance(value, list) else [value]
            for index, item in enumerate(items):
                self.check(item, ref["items"], False, f"{path}[{index}]", location)
            return
        if kind == "named":
            self.check_named(value, ref["name"], path)
            return
        raise BuildError(f"unknown ref kind {kind}")

    def check_named(self, value: Any, name: str, path: str) -> None:
        entry = self.types[name]
        if entry["kind"] == "enum":
            if not isinstance(value, str):
                self.add("type", name, f"{path} (expected enum string, got {value!r})")
            elif value not in entry["values"]:
                self.add("enum", name, f"{path} ({value!r})")
            return
        if not isinstance(value, dict):
            self.add("type", name, f"{path} (expected object, got {type(value).__name__})")
            return
        fields = {f["name"]: f for f in entry["fields"]}
        for key in value:
            if key not in fields:
                self.add("undocumented", f"{name}.{key}", path)
        for field_name, field in fields.items():
            location = f"{name}.{field_name}"
            if field_name not in value:
                if field["required"]:
                    self.add("missing_required", location, path)
                continue
            self.check(value[field_name], field["type"], field["nullable"], f"{path}.{field_name}", location)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--verbose", action="store_true", help="list every fixture checked")
    args = parser.parse_args()
    try:
        ir = load_ir()
    except BuildError as exc:
        print(f"check_fixtures: {exc}", file=sys.stderr)
        return 1
    operations = {op["id"]: op for op in ir["operations"]}
    manifest: dict[str, str] = ir["fixtures"]
    files = sorted(p.name for p in FIXTURES.glob("*.json"))
    failed = False
    for name in sorted(set(files) - set(manifest)):
        print(f"FAIL {name}: no entry in overlay fixtures")
        failed = True
    for name in sorted(set(manifest) - set(files)):
        print(f"FAIL {name}: listed in overlay fixtures but missing from shared/fixtures")
        failed = True

    accepted = 0
    for name in sorted(set(files) & set(manifest)):
        op = operations[manifest[name]]
        checker = Checker(ir)
        value = json.loads((FIXTURES / name).read_text(encoding="utf-8"))
        checker.check_named(value, op["response"], "$")
        problems = []
        for (category, location), paths in sorted(checker.findings.items()):
            reason = KNOWN_SPEC_GAPS.get((category, location))
            if reason:
                accepted += 1
                continue
            problems.append(f"  {category:16} {location}  ({len(paths)}x, e.g. {paths[0]})")
        if problems:
            failed = True
            print(f"FAIL {name} -> {op['id']} ({op['response']})")
            print("\n".join(problems))
        elif args.verbose:
            print(f"ok   {name} -> {op['id']} ({op['response']})")
    checked = len(set(files) & set(manifest))
    status = "FAILED" if failed else "passed"
    print(f"check_fixtures: {status}: {checked} fixtures checked, {accepted} known spec gaps accepted")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
