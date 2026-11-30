from __future__ import annotations

import os
from pathlib import Path


def output_path(filename: str) -> Path:
    out_dir = os.environ.get("CS2SH_EXAMPLE_OUTPUT_DIR")
    if not out_dir:
        return Path(filename).resolve()
    path = Path(out_dir)
    path.mkdir(parents=True, exist_ok=True)
    return (path / filename).resolve()


def watch_iterations() -> int | None:
    raw = os.environ.get("CS2SH_WATCH_ITERATIONS")
    if not raw:
        return None
    try:
        value = int(raw)
    except ValueError:
        return None
    return value if value > 0 else None
