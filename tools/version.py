#!/usr/bin/env python3
"""The one SDK version: VERSION, and every file that stamps it.

All three SDKs release in lockstep under the version in VERSION. Each site
below must carry exactly that version.

    python3 tools/version.py --check        exit 1, naming each site that differs from VERSION
    python3 tools/version.py set X.Y.Z      write X.Y.Z to VERSION and to every site
    python3 tools/version.py notes X.Y.Z    print the CHANGELOG.md section for X.Y.Z (exit 1 when absent)

Standard library only, so it runs before any toolchain is installed.
"""

from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VERSION_FILE = ROOT / "VERSION"
CHANGELOG = ROOT / "CHANGELOG.md"
SEMVER = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$")


@dataclass(frozen=True)
class Site:
    """One stamped version: the regex's `version` group holds it, and the regex matches exactly once."""

    path: str
    pattern: str

    def find(self, text: str) -> list[re.Match[str]]:
        return list(re.finditer(self.pattern, text, re.M))


SITES = (
    Site("go/client.go", r'^const userAgentDefault = "cs2sh-go/(?P<version>[^"]+)"$'),
    Site("python/pyproject.toml", r'^\[project\]\nname = "cs2sh"\nversion = "(?P<version>[^"]+)"$'),
    Site("python/src/cs2sh/_version.py", r'^__version__ = "(?P<version>[^"]+)"$'),
    Site("python/uv.lock", r'^\[\[package\]\]\nname = "cs2sh"\nversion = "(?P<version>[^"]+)"$'),
    Site("typescript/package.json", r'^\{\n  "name": "@cs2sh/client",\n  "version": "(?P<version>[^"]+)",$'),
    Site("typescript/package-lock.json", r'^\{\n  "name": "@cs2sh/client",\n  "version": "(?P<version>[^"]+)",$'),
    Site(
        "typescript/package-lock.json",
        r'^    "": \{\n      "name": "@cs2sh/client",\n      "version": "(?P<version>[^"]+)",$',
    ),
)


def read_version() -> str:
    return VERSION_FILE.read_text(encoding="utf-8").strip()


def problems(expected: str) -> list[str]:
    found = []
    if not SEMVER.match(expected):
        found.append(f"VERSION: {expected!r} is not X.Y.Z")
    for site in SITES:
        text = (ROOT / site.path).read_text(encoding="utf-8")
        matches = site.find(text)
        if len(matches) != 1:
            found.append(f"{site.path}: expected one version site, found {len(matches)} (pattern {site.pattern!r})")
        elif matches[0]["version"] != expected:
            found.append(f"{site.path}: {matches[0]['version']} != VERSION {expected}")
    return found


def check() -> int:
    version = read_version()
    found = problems(version)
    for problem in found:
        print(f"check_version: {problem}")
    if found:
        print(f"check_version: FAILED: {len(found)} site(s) differ; run python3 tools/version.py set {version}")
        return 1
    print(f"check_version: passed: {len(SITES)} sites at {version}")
    return 0


def set_version(version: str) -> int:
    if not SEMVER.match(version):
        print(f"version: {version!r} is not X.Y.Z", file=sys.stderr)
        return 2
    # Locate every site before writing any, so a broken site changes nothing.
    edits: dict[str, str] = {}
    for site in SITES:
        text = edits.get(site.path) or (ROOT / site.path).read_text(encoding="utf-8")
        matches = site.find(text)
        if len(matches) != 1:
            print(f"version: {site.path}: expected one version site, found {len(matches)}", file=sys.stderr)
            return 1
        start, end = matches[0].span("version")
        edits[site.path] = text[:start] + version + text[end:]
    VERSION_FILE.write_text(version + "\n", encoding="utf-8")
    for path, text in edits.items():
        (ROOT / path).write_text(text, encoding="utf-8")
    print(f"version: set {version} in VERSION and {len(SITES)} sites")
    return check()


def notes(version: str) -> int:
    """Print the body of the `## X.Y.Z` (or `## [X.Y.Z]`) section of CHANGELOG.md."""
    heading = re.compile(rf"^## \[?{re.escape(version)}\]?(?:\s|$)")
    lines = CHANGELOG.read_text(encoding="utf-8").splitlines()
    start = next((i for i, line in enumerate(lines) if heading.match(line)), None)
    if start is None:
        print(f"version: CHANGELOG.md has no '## {version}' section", file=sys.stderr)
        return 1
    end = next((i for i in range(start + 1, len(lines)) if lines[i].startswith("## ")), len(lines))
    body = "\n".join(lines[start + 1 : end]).strip()
    if not body:
        print(f"version: CHANGELOG.md section {version} is empty", file=sys.stderr)
        return 1
    print(body)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="exit 1 when any site differs from VERSION")
    commands = parser.add_subparsers(dest="command")
    setter = commands.add_parser("set", help="write a new version to VERSION and every site")
    setter.add_argument("version")
    reader = commands.add_parser("notes", help="print the CHANGELOG.md section for a version")
    reader.add_argument("version")
    args = parser.parse_args(argv)
    if args.command == "set":
        return set_version(args.version)
    if args.command == "notes":
        return notes(args.version)
    if args.check:
        return check()
    parser.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
