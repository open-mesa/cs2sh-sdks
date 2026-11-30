"""``tools/gen_async.py``: the async resource module is generated, never edited.

The first test is the staleness guard: it fails when ``_async_resources.py``
does not match what the generator produces from ``resources.py``. The rest pin
the translation rules on small sources.
"""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parent.parent
TOOL = ROOT / "tools" / "gen_async.py"


def _load_tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location("gen_async", TOOL)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["gen_async"] = module
    spec.loader.exec_module(module)
    return module


gen = _load_tool()


def test_committed_async_module_is_current() -> None:
    result = subprocess.run(
        [sys.executable, str(TOOL), "--check"],
        capture_output=True,
        text=True,
        cwd=ROOT,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_generated_header_names_the_command() -> None:
    text = (ROOT / "src" / "cs2sh" / "_async_engine.py").read_text(encoding="utf-8")
    head = text.splitlines()[:3]
    assert head[0] == "# GENERATED FILE. DO NOT EDIT."
    assert "uv run python tools/gen_async.py" in head[2]


def test_check_reports_a_stale_target(tmp_path, monkeypatch) -> None:
    stale = tmp_path / "_async_engine.py"
    stale.write_text("# hand edited\n", encoding="utf-8")
    monkeypatch.setattr(gen, "TARGET", stale)
    monkeypatch.setattr(gen, "ROOT", ROOT)
    monkeypatch.setattr(gen, "ruff_format", lambda text: text)
    assert gen.main(["--check"]) == 1
    assert stale.read_text(encoding="utf-8") == "# hand edited\n"


SOURCE = '''\
from __future__ import annotations

# sync header comment, replaced in the output
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .client import Client


class _BaseResource:
    def __init__(self, client: Client) -> None:
        self._client = client

    def _get(self, path: str) -> dict:
        # comments survive
        return self._client._request("GET", path).body

    def _helper(self, value: int) -> int:
        return value + 1


class ThingResource(_BaseResource):
    def one(self) -> int:
        """Docstring survives."""
        return self._helper(1)

    def two(self) -> dict:
        return self._get("/x")

    def three(self) -> list:
        return list(self.two().items())


class Namespace:
    def __init__(self, client: Client) -> None:
        self.things = ThingResource(client)
'''


def test_transform_rules() -> None:
    out = gen.transform(SOURCE)

    assert out.startswith(gen.HEADER + "from __future__ import annotations\n\n")
    assert "sync header comment" not in out
    # classes renamed at definitions and references; Client -> AsyncClient
    assert "class _AsyncBaseResource:" in out
    assert "class AsyncThingResource(_AsyncBaseResource):" in out
    assert "self.things = AsyncThingResource(client)" in out
    assert "from .client import AsyncClient" in out
    assert "client: AsyncClient" in out
    # the seam is awaited; methods that reach it become coroutines, transitively
    assert "async def _get(self, path: str) -> dict:" in out
    assert '(await self._client._request("GET", path)).body' in out
    assert "async def two(self) -> dict:" in out
    assert 'return await self._get("/x")' in out
    assert "async def three(self) -> list:" in out
    assert "list((await self.two()).items())" in out
    # methods that never reach the seam stay sync
    assert "    def _helper(self, value: int) -> int:" in out
    assert "    def one(self) -> int:" in out
    assert "return self._helper(1)" in out
    assert "    def __init__(self, client: AsyncClient) -> None:" in out
    # comments and docstrings survive
    assert "# comments survive" in out
    assert '"""Docstring survives."""' in out
    compile(out, "<generated>", "exec")


def test_non_self_calls_are_not_awaited() -> None:
    source = SOURCE.replace(
        '        return self._get("/x")\n',
        '        other.two()\n        return self._get("/x")\n',
    )
    out = gen.transform(source)
    assert "        other.two()\n" in out


@pytest.mark.parametrize(
    ("snippet", "message"),
    [
        (
            "    def pages(self):\n        yield from [self._get('/p')]\n",
            "cannot use `yield from`",
        ),
        (
            "    def pages(self):\n        yield self._get('/p')\n        return 1\n",
            "cannot return a value",
        ),
        (
            "    def gen(self):\n        yield self._get('/p')\n\n"
            "    def rows(self):\n        return [x for x in self.gen()]\n",
            "comprehension",
        ),
        (
            "    def lazy(self):\n        return lambda: self._get('/p')\n",
            "nested function or lambda",
        ),
        ("    async def native(self):\n        return 1\n", "must not use async def"),
        (
            "    def plain(self, values):\n        for value in values:\n            yield value\n",
            "stays a sync generator",
        ),
    ],
)
def test_unsupported_constructs_are_rejected(snippet, message) -> None:
    source = SOURCE.replace(
        "class Namespace:", f"class Extra(_BaseResource):\n{snippet}\n\nclass Namespace:"
    )
    with pytest.raises(gen.GenerationError, match=message):
        gen.transform(source)


GENERATOR_SOURCE = """\
from __future__ import annotations

# sync header comment
from collections.abc import Iterator


class _Engine:
    def _call(self, path: str) -> dict:
        return self._client._request("GET", path).body

    def _pages(self, path: str) -> Iterator[dict]:
        page = self._call(path)
        while page:
            yield page
            page = self._call(page["next"])

    def _rows(self, path: str) -> Iterator[int]:
        for page in self._pages(path):
            for row in page["rows"]:
                yield row

    def pages(self, path: str) -> Iterator[dict]:
        return self._pages(path)
"""


def test_generators_become_async_generators() -> None:
    out = gen.transform(GENERATOR_SOURCE)
    # a generator that awaits becomes an async generator; its yields stay
    assert "async def _pages(self, path: str) -> AsyncIterator[dict]:" in out
    assert "page = await self._call(path)" in out
    assert 'page = await self._call(page["next"])' in out
    # a loop over an async generator becomes `async for`, and that method an async generator
    assert "async def _rows(self, path: str) -> AsyncIterator[int]:" in out
    assert "async for page in self._pages(path):" in out
    assert '            for row in page["rows"]:' in out
    # returning an async generator call leaves the method sync and the call unawaited
    assert "    def pages(self, path: str) -> AsyncIterator[dict]:" in out
    assert "return self._pages(path)" in out
    assert "from collections.abc import AsyncIterator" in out
    compile(out, "<generated>", "exec")
