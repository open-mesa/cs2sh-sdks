"""The package floor is Python 3.9: no runtime ``X | Y`` type unions.

``from __future__ import annotations`` makes ``X | None`` safe inside
annotations only. A union evaluated at runtime (a module-level alias such as
``PriceCarrier = Item | Variant``, or an ``isinstance`` argument) raises
``TypeError`` on 3.9. Tests run on a newer interpreter, so this walks the
source, examples, the e2e probe, and tools/ for union expressions outside annotations.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
FILES = sorted(
    [
        *(ROOT / "src" / "cs2sh").glob("*.py"),
        *(ROOT / "examples").glob("*.py"),
        *(ROOT / "e2e").glob("*.py"),
        *(ROOT / "tools").glob("*.py"),
    ]
)


def _is_type_like(node: ast.expr) -> bool:
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
        return _is_type_like(node.left) and _is_type_like(node.right)
    if isinstance(node, ast.Constant):
        return node.value is None
    if isinstance(node, ast.Name):
        return node.id[:1].isupper() or node.id in {"int", "float", "str", "bool", "dict", "list"}
    if isinstance(node, ast.Attribute):
        return node.attr[:1].isupper()
    if isinstance(node, ast.Subscript):
        return _is_type_like(node.value)
    return False


def _annotation_nodes(tree: ast.AST) -> set[int]:
    skip: set[int] = set()
    for node in ast.walk(tree):
        annotations: list[ast.expr | None] = []
        if isinstance(node, ast.arg):
            annotations.append(node.annotation)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            annotations.append(node.returns)
        elif isinstance(node, ast.AnnAssign):
            annotations.append(node.annotation)
        for annotation in annotations:
            if annotation is not None:
                skip.update(id(sub) for sub in ast.walk(annotation))
    return skip


def runtime_unions(source: str) -> list[int]:
    tree = ast.parse(source)
    skip = _annotation_nodes(tree)
    return [
        node.lineno
        for node in ast.walk(tree)
        if isinstance(node, ast.BinOp)
        and isinstance(node.op, ast.BitOr)
        and id(node) not in skip
        and _is_type_like(node)
    ]


def test_detector_flags_runtime_alias_and_ignores_annotations() -> None:
    assert runtime_unions("PriceCarrier = Item | Variant\n") == [1]
    assert runtime_unions("ok = isinstance(x, Foo | None)\n") == [1]
    assert runtime_unions("def f(x: Item | None) -> Foo | None: ...\n") == []
    assert runtime_unions("y: Item | None = None\nmask = a | b\n") == []


@pytest.mark.parametrize("path", FILES, ids=lambda p: str(p.relative_to(ROOT)))
def test_no_runtime_type_unions(path: Path) -> None:
    lines = runtime_unions(path.read_text(encoding="utf-8"))
    assert not lines, f"{path.name}: runtime `X | Y` at lines {lines} breaks Python 3.9"
