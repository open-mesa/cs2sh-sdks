#!/usr/bin/env python3
"""Build the IR, run the emitters, and run every drift check.

    uv run --project codegen python codegen/generate.py                    # write IR and code, then check
    uv run --project codegen python codegen/generate.py --check            # change nothing; exit 1 on drift
    uv run --project codegen python codegen/generate.py --check --no-emit  # the same, emitters skipped

Steps, in order:
  build_ir           spec/public-openapi.yaml + spec/overlay.yaml + spec/live-capabilities.json -> spec/ir.json
  emit_go            ir.json -> go/ generated layer (needs Go)
  emit_python        ir.json -> python/ generated layer
  emit_typescript    ir.json -> typescript/ generated layer (needs `npm ci` in typescript/)
  check_spec         internal: vendored spec and live manifest match their upstream files
  check_evidence     internal: every overlay addition has its evidence
  check_fixtures     every shared fixture validates against its IR response type
  check_coverage     internal: server routes vs IR operations
  check_conformance  conformance cases agree with the IR and fixtures
  sync_fixtures      per-language fixture copies match shared/fixtures (always --check here)
  check_version      every stamped version equals VERSION (tools/version.py --check)

The internal checks need files that exist only where this tree is
developed; where their module is absent, each step reports that it skipped.

--no-emit skips the three emitter steps, for a machine without the Go and
Node toolchains. It proves the IR and the checks, not the generated code.
"""

from __future__ import annotations

import argparse
import importlib
import subprocess
import sys
from typing import Callable

import build_ir
import check_conformance
import check_fixtures
import emit_go
import emit_python
import emit_typescript
from common import SDKS

EMITTERS = ("emit_go", "emit_python", "emit_typescript")
INTERNAL = ("check_spec", "check_evidence", "check_coverage")


def run_build(check: bool) -> int:
    argv = sys.argv
    try:
        sys.argv = ["build_ir.py"] + (["--check"] if check else [])
        return build_ir.main()
    finally:
        sys.argv = argv


def run_main(module) -> int:
    argv = sys.argv
    try:
        sys.argv = [module.__name__ + ".py"]
        return module.main()
    finally:
        sys.argv = argv


def internal(name: str) -> Callable[[], int]:
    """The step for an internal check, or a step that reports the skip when its module is absent."""
    try:
        module = importlib.import_module(name)
    except ModuleNotFoundError as error:
        if error.name != name:
            raise

        def skipped() -> int:
            print(f"{name}: skipped: not part of this tree")
            return 0

        return skipped
    return lambda: run_main(module)


def run_sync() -> int:
    sys.stdout.flush()
    result = subprocess.run([sys.executable, str(SDKS / "shared" / "sync_fixtures.py"), "--check"], check=False)
    print(f"sync_fixtures: {'passed' if result.returncode == 0 else 'FAILED (run python3 shared/sync_fixtures.py)'}")
    return result.returncode


def run_version() -> int:
    sys.stdout.flush()
    return subprocess.run([sys.executable, str(SDKS / "tools" / "version.py"), "--check"], check=False).returncode


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="change nothing; exit 1 on stale output or failed checks")
    parser.add_argument("--no-emit", action="store_true", help="skip the Go, Python and TypeScript emitters")
    args = parser.parse_args()
    check = args.check

    steps = [
        ("build_ir", lambda: run_build(check)),
        ("emit_go", lambda: emit_go.run(check)),
        ("emit_python", lambda: emit_python.run(check)),
        ("emit_typescript", lambda: emit_typescript.run(check)),
        ("check_spec", internal("check_spec")),
        ("check_evidence", internal("check_evidence")),
        ("check_fixtures", lambda: run_main(check_fixtures)),
        ("check_coverage", internal("check_coverage")),
        ("check_conformance", lambda: run_main(check_conformance)),
        ("sync_fixtures", run_sync),
        ("check_version", run_version),
    ]
    if args.no_emit:
        steps = [(name, step) for name, step in steps if name not in EMITTERS]
        print(f"generate: --no-emit: skipped {', '.join(EMITTERS)}")
    failed = []
    for name, step in steps:
        code = step()
        if code != 0:
            failed.append(name)
            if name == "build_ir":
                break  # every later step reads ir.json
    if failed:
        print(f"generate: FAILED: {', '.join(failed)}")
        return 1
    skipped = ", emitters skipped" if args.no_emit else ""
    print(f"generate: passed ({'check' if check else 'write'} mode, {len(steps)} steps{skipped})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
