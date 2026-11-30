#!/usr/bin/env python3
"""Copy the canonical fixtures into each SDK's test directory.

`shared/fixtures/` is the only place a fixture is added, refreshed, or removed.
Each SDK keeps a byte-identical copy because its toolchain wants fixtures local
(Go embeds `testdata/`, pytest reads `tests/fixtures/`, vitest imports
`test/fixtures/`).

    python3 shared/sync_fixtures.py          # copy, and delete copies with no canonical file
    python3 shared/sync_fixtures.py --check  # exit 1 and list drift, change nothing
"""

from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CANONICAL = ROOT / "shared" / "fixtures"
COPIES = (
    ROOT / "go" / "testdata",
    ROOT / "python" / "tests" / "fixtures",
    ROOT / "typescript" / "test" / "fixtures",
)


def drift() -> list[tuple[str, Path, Path | None]]:
    """Return (problem, copy path, canonical path) for every out-of-sync copy."""
    canonical = {p.name: p for p in sorted(CANONICAL.glob("*.json"))}
    problems: list[tuple[str, Path, Path | None]] = []
    for directory in COPIES:
        present = {p.name: p for p in directory.glob("*.json")}
        for name, source in canonical.items():
            copy = directory / name
            if name not in present:
                problems.append(("missing", copy, source))
            elif copy.read_bytes() != source.read_bytes():
                problems.append(("differs", copy, source))
        for name, copy in present.items():
            if name not in canonical:
                problems.append(("extra", copy, None))
    return problems


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="report drift without changing files")
    args = parser.parse_args()

    problems = drift()
    for problem, copy, _ in problems:
        print(f"{problem}: {copy.relative_to(ROOT)}")
    if args.check:
        return 1 if problems else 0
    for problem, copy, source in problems:
        if problem == "extra":
            copy.unlink()
        else:
            assert source is not None
            shutil.copyfile(source, copy)
    return 0


if __name__ == "__main__":
    sys.exit(main())
