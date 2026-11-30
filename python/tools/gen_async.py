#!/usr/bin/env python3
"""Generate ``src/cs2sh/_async_engine.py`` from ``src/cs2sh/_engine.py``.

    uv run python tools/gen_async.py           # rewrite the async module
    uv run python tools/gen_async.py --check   # exit 1 when it is stale

The async module is never edited by hand. The rules, applied to the sync
source text so comments and docstrings survive:

* every class defined in the module gets an ``Async`` prefix (``_Namespace``
  becomes ``_AsyncNamespace``) at its definition and every reference;
  ``Client`` becomes ``AsyncClient`` and ``Iterator`` becomes ``AsyncIterator``;
* a method is async when it makes a call on ``self`` (``self._call(...)``,
  ``self._client._request(...)``) that names ``_request`` or a coroutine
  method, or when it loops (``for``) over a call on ``self`` to an async
  generator method. Such a method becomes an async generator when it yields
  (its calls are not awaited) and a coroutine otherwise; the rule repeats
  until nothing changes;
* a call to a coroutine method is awaited, and an awaited call whose result is
  used directly (``self._get(...).items``) is wrapped as
  ``(await self._get(...)).items``; a ``for`` over an async generator call
  becomes ``async for``; any other use of an async generator call (returning
  it, for one) is left as is;
* the sync header comment is replaced with the generated-file header, imports
  are re-sorted and the result is formatted with ruff.

Rejected with an error, not mistranslated: ``yield from`` or ``return <value>``
in a method that becomes an async generator, a generator method that would stay
sync (its ``Iterator`` annotation would be renamed), an async generator call
used in a comprehension, and a lambda or nested function that would need an
``await``.
"""

from __future__ import annotations

import argparse
import ast
import difflib
import io
import subprocess
import sys
import tokenize
from pathlib import Path
from typing import Optional, Union

ROOT = Path(__file__).resolve().parent.parent
SOURCE = ROOT / "src" / "cs2sh" / "_engine.py"
TARGET = ROOT / "src" / "cs2sh" / "_async_engine.py"
COMMAND = "uv run python tools/gen_async.py"

HEADER = f"""\
# GENERATED FILE. DO NOT EDIT.
# Source: src/cs2sh/_engine.py
# Regenerate: {COMMAND}
#
# Async twin of the runtime in _engine.py, for AsyncClient.
"""

#: Method names that are coroutines on the async side before any method of the
#: module is considered: the client seam.
SEED_ASYNC = frozenset({"_request"})

#: Names outside the module's own classes that change on the async side.
EXTERNAL_RENAMES = {"Client": "AsyncClient", "Iterator": "AsyncIterator"}

_Function = Union[ast.FunctionDef, ast.AsyncFunctionDef]


class GenerationError(Exception):
    """The sync source uses a construct these rules cannot translate."""


def _async_name(name: str) -> str:
    stripped = name.lstrip("_")
    return name[: len(name) - len(stripped)] + "Async" + stripped


def _rooted_at_self(node: ast.expr) -> bool:
    while isinstance(node, ast.Attribute):
        node = node.value
    return isinstance(node, ast.Name) and node.id == "self"


def _is_async_call(node: ast.AST, async_names: set[str]) -> bool:
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr in async_names
        and _rooted_at_self(node.func.value)
    )


def _own_nodes(func: _Function) -> list[ast.AST]:
    """Nodes in ``func``'s body, not descending into nested scopes."""
    out: list[ast.AST] = []
    stack: list[ast.AST] = list(func.body)
    while stack:
        node = stack.pop()
        out.append(node)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
            continue
        stack.extend(ast.iter_child_nodes(node))
    return out


def _methods(tree: ast.Module) -> list[_Function]:
    return [
        item
        for cls in tree.body
        if isinstance(cls, ast.ClassDef)
        for item in cls.body
        if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef))
    ]


def _yields(method: _Function) -> bool:
    return any(isinstance(node, (ast.Yield, ast.YieldFrom)) for node in _own_nodes(method))


def _loops_over(node: ast.AST, gen_names: set[str]) -> bool:
    return isinstance(node, ast.For) and _is_async_call(node.iter, gen_names)


def _async_methods(methods: list[_Function]) -> tuple[set[str], set[str], list[_Function]]:
    """(coroutine names, async generator names, methods that become async)."""
    async_names = set(SEED_ASYNC)
    gen_names: set[str] = set()
    chosen: list[_Function] = []
    changed = True
    while changed:
        changed = False
        for method in methods:
            if method in chosen:
                continue
            nodes = _own_nodes(method)
            if any(
                _is_async_call(node, async_names) or _loops_over(node, gen_names) for node in nodes
            ):
                chosen.append(method)
                (gen_names if _yields(method) else async_names).add(method.name)
                changed = True
    return async_names, gen_names, chosen


def _check_supported(
    tree: ast.Module,
    methods: list[_Function],
    chosen: list[_Function],
    async_names: set[str],
    gen_names: set[str],
) -> None:
    for node in ast.walk(tree):
        if isinstance(node, ast.AsyncFunctionDef):
            raise GenerationError(f"line {node.lineno}: the sync source must not use async def")
    for method in methods:
        becomes_gen = method in chosen and method.name in gen_names
        if _yields(method) and not becomes_gen:
            raise GenerationError(
                f"line {method.lineno}: {method.name}() stays a sync generator, but the "
                "async module renames Iterator to AsyncIterator; make it reach the seam "
                "or move it out of this module"
            )
        for node in _own_nodes(method):
            if becomes_gen and isinstance(node, ast.YieldFrom):
                raise GenerationError(
                    f"line {node.lineno}: {method.name}() becomes an async generator, "
                    "which cannot use `yield from`; loop and yield instead"
                )
            if becomes_gen and isinstance(node, ast.Return) and node.value is not None:
                raise GenerationError(
                    f"line {node.lineno}: {method.name}() becomes an async generator, "
                    "which cannot return a value"
                )
            if isinstance(node, ast.comprehension) and _is_async_call(node.iter, gen_names):
                raise GenerationError(
                    f"line {node.lineno if hasattr(node, 'lineno') else method.lineno}: a "
                    f"comprehension in {method.name}() iterates an async generator"
                )
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
                if any(_is_async_call(inner, async_names | gen_names) for inner in ast.walk(node)):
                    raise GenerationError(
                        f"line {node.lineno}: a nested function or lambda in "
                        f"{method.name}() makes an async call; it cannot be awaited"
                    )


# An edit inserts ``text`` at (1-based line, 0-based character column), or
# replaces ``length`` characters there.
_Edit = tuple[int, int, int, str]


def _char_col(lines: list[str], lineno: int, byte_col: int) -> int:
    return len(lines[lineno - 1].encode("utf-8")[:byte_col].decode("utf-8"))


def _async_for_edits(tree: ast.Module, lines: list[str], gen_names: set[str]) -> list[_Edit]:
    return [
        (node.lineno, _char_col(lines, node.lineno, node.col_offset), 0, "async ")
        for node in ast.walk(tree)
        if _loops_over(node, gen_names)
    ]


def _await_edits(tree: ast.Module, lines: list[str], async_names: set[str]) -> list[_Edit]:
    parents: dict[int, ast.AST] = {}
    for node in ast.walk(tree):
        for child in ast.iter_child_nodes(node):
            parents[id(child)] = node
    edits: list[_Edit] = []
    for node in ast.walk(tree):
        if not _is_async_call(node, async_names):
            continue
        assert isinstance(node, ast.Call)
        assert node.end_lineno is not None and node.end_col_offset is not None
        start = _char_col(lines, node.lineno, node.col_offset)
        parent: Optional[ast.AST] = parents.get(id(node))
        used_directly = (
            isinstance(parent, (ast.Attribute, ast.Subscript)) and parent.value is node
        ) or (isinstance(parent, ast.Call) and parent.func is node)
        if used_directly:
            end = _char_col(lines, node.end_lineno, node.end_col_offset)
            edits.append((node.end_lineno, end, 0, ")"))
            edits.append((node.lineno, start, 0, "(await "))
        else:
            edits.append((node.lineno, start, 0, "await "))
    return edits


def _rename_edits(source: str, renames: dict[str, str]) -> list[_Edit]:
    edits: list[_Edit] = []
    for token in tokenize.generate_tokens(io.StringIO(source).readline):
        if token.type == tokenize.NAME and token.string in renames:
            line, col = token.start
            edits.append((line, col, len(token.string), renames[token.string]))
    return edits


def _strip_sync_header(text: str) -> str:
    """Drop the comment block that follows ``from __future__ import annotations``."""
    future = "from __future__ import annotations\n"
    if not text.startswith(future):
        raise GenerationError(f"{SOURCE.name} must start with `from __future__ import annotations`")
    rest = text[len(future) :].split("\n")
    index = 0
    while index < len(rest) and (not rest[index].strip() or rest[index].startswith("#")):
        index += 1
    return future + "\n" + "\n".join(rest[index:])


def transform(source: str) -> str:
    """The async module text for ``source``, before formatting."""
    tree = ast.parse(source)
    lines = source.splitlines(keepends=True)
    methods = _methods(tree)
    async_names, gen_names, chosen = _async_methods(methods)
    _check_supported(tree, methods, chosen, async_names, gen_names)

    renames = dict(EXTERNAL_RENAMES)
    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            renames[node.name] = _async_name(node.name)

    edits = _await_edits(tree, lines, async_names)
    edits += _async_for_edits(tree, lines, gen_names)
    edits += [
        (method.lineno, _char_col(lines, method.lineno, method.col_offset), 0, "async ")
        for method in chosen
    ]
    edits += _rename_edits(source, renames)

    # Apply right to left so earlier columns stay valid.
    for line, col, length, text in sorted(edits, key=lambda e: (e[0], e[1]), reverse=True):
        current = lines[line - 1]
        lines[line - 1] = current[:col] + text + current[col + length :]
    return HEADER + _strip_sync_header("".join(lines))


def _ruff(args: list[str], text: str) -> str:
    result = subprocess.run(
        [sys.executable, "-m", "ruff", *args, "--stdin-filename", str(TARGET), "-"],
        input=text,
        capture_output=True,
        text=True,
        cwd=ROOT,
        check=False,
    )
    if result.returncode != 0:
        raise GenerationError(f"ruff {args[0]} failed:\n{result.stderr}")
    return result.stdout


def ruff_format(text: str) -> str:
    """Re-sort imports (a rename can unsort them), then format."""
    text = _ruff(["check", "--select", "I", "--fix", "--exit-zero", "--quiet"], text)
    return _ruff(["format"], text)


def generate() -> str:
    return ruff_format(transform(SOURCE.read_text(encoding="utf-8")))


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--check", action="store_true", help="exit 1 if the committed async module is stale"
    )
    args = parser.parse_args(argv)
    try:
        generated = generate()
    except GenerationError as exc:
        print(f"gen_async: {exc}", file=sys.stderr)
        return 2
    target_name = TARGET.relative_to(ROOT) if TARGET.is_relative_to(ROOT) else TARGET
    if args.check:
        current = TARGET.read_text(encoding="utf-8") if TARGET.exists() else ""
        if current == generated:
            print(f"gen_async: {target_name} is current")
            return 0
        diff = difflib.unified_diff(
            current.splitlines(keepends=True),
            generated.splitlines(keepends=True),
            fromfile=f"{target_name} (committed)",
            tofile=f"{target_name} (generated)",
        )
        sys.stdout.writelines(diff)
        print(f"gen_async: {target_name} is stale; run: {COMMAND}", file=sys.stderr)
        return 1
    TARGET.write_text(generated, encoding="utf-8")
    print(f"gen_async: wrote {target_name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
