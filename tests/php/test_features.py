"""php/features.py: what the pack registers depends on the plugin API of the editor it runs
in. These tests run against the pinned editor 0.10.0 (API 1.8): ``api`` has none of the 1.9
names, so a stand-in for them is put in place where the 1.9 behaviour is tested."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from php import features
from php.outline import outline


@dataclass(frozen=True)
class FakeItem:
    name: str
    kind: str
    start: int
    end: int
    name_start: int
    name_end: int
    detail: str = ""
    visibility: str = ""
    children: Any = ()


@dataclass
class Ctx18:
    """What API 1.8 gives: no ``outline_provider``, no ``project_files``."""

    calls: list[tuple[str, tuple[Any, ...], dict[str, Any]]] = field(default_factory=list)


class Ctx19(Ctx18):
    def outline_provider(self, fn: Any, **kwargs: Any) -> None:
        self.calls.append(("outline", (fn,), kwargs))

    def definition_provider(self, fn: Any, **kwargs: Any) -> None:
        self.calls.append(("definition", (fn,), kwargs))

    def project_files(self, root: Any = None) -> None:
        return None

    @property
    def events(self) -> Any:
        return SimpleNamespace(on=lambda *a: self.calls.append(("on", a, {})))

    @property
    def settings(self) -> Any:
        return SimpleNamespace(get_own=lambda key, default=None: default)

    def on_dispose(self, fn: Any) -> None:
        self.calls.append(("dispose", (fn,), {}))


def test_nothing_is_registered_on_api_1_8(monkeypatch: pytest.MonkeyPatch) -> None:
    ctx = Ctx18()
    monkeypatch.setattr(features, "_api", SimpleNamespace())  # 1.8: no OutlineItem either
    features.register(ctx)  # type: ignore[arg-type]
    assert ctx.calls == []


def test_a_context_without_the_1_9_names_registers_nothing_even_with_the_method(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ctx = Ctx19()
    monkeypatch.setattr(features, "_api", SimpleNamespace())
    features.register(ctx)  # type: ignore[arg-type]
    assert ctx.calls == []


def test_the_outline_provider_is_registered_for_php_before_the_servers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(features, "_api", SimpleNamespace(OutlineItem=FakeItem))
    ctx = Ctx19()
    features.register(ctx)  # type: ignore[arg-type]
    name, (fn,), kwargs = ctx.calls[0]
    assert name == "outline"
    assert kwargs == {"syntaxes": ["php"], "prefer": True}
    dname, _, dkw = ctx.calls[1]
    assert dname == "definition"
    assert dkw["fallback"] is True and dkw["syntaxes"] == ["php", "twig"]
    assert dkw["timeout"] > features.LOOKUP_DEADLINE
    text = "<?php\nnamespace A;\nclass K { private int $x = 1; }\n"
    items = fn(SimpleNamespace(text=text, syntax="php", path=None))
    (ns,) = items
    assert (ns.kind, ns.name) == ("namespace", "A")
    (cls,) = ns.children
    (prop,) = cls.children
    assert (prop.kind, prop.visibility, prop.detail) == ("property", "private", ": int")
    assert [n.name for n in outline(text)] == ["A"]


class FakeView:
    id = 1
    path = None
    syntax = "php"
    is_dirty = False
    window = None
    project_root = None

    def __init__(self, text: str, syntax: str = "php") -> None:
        self._text = text
        self.syntax = syntax

    def text(self) -> str:
        return self._text

    def length(self) -> int:
        return len(self._text)


def _provider(enabled: bool = True) -> features.Definitions:
    ctx = SimpleNamespace(
        settings=SimpleNamespace(get_own=lambda key, default=None: enabled),
        project_files=lambda root=None: None,
    )
    return features.Definitions(ctx)


def test_the_definition_provider_answers_with_a_coroutine_and_respects_the_setting() -> None:
    import asyncio

    text = "<?php\nclass A { public function m() {} }\n$a = new A();\n$a->m();\n"
    view = FakeView(text)
    view.path = Path("loose") / "a.php"  # type: ignore[assignment]
    pos = text.rindex("m();") + 1
    assert _provider(False).provide(view, pos) is None  # type: ignore[arg-type]
    assert _provider().provide(FakeView(text, "python"), pos) is None  # type: ignore[arg-type]
    answer = _provider().provide(view, pos)  # type: ignore[arg-type]
    assert asyncio.iscoroutine(answer)
    (loc,) = asyncio.run(answer)
    assert (loc.line, loc.path) == (1, Path("loose") / "a.php")


class FakeTab:
    def __init__(self, ident: int, path: str | None, size: int, dirty: bool = True) -> None:
        self.id, self.is_dirty = ident, dirty
        self.path = Path(path) if path else None
        self._size = size

    def length(self) -> int:
        return self._size

    def text(self) -> str:
        return "x" * self._size


def test_unsaved_tabs_are_taken_up_to_a_total_and_the_open_one_counts_first() -> None:
    open_tab = FakeTab(1, "open.php", 900_000)
    tabs = [
        open_tab,
        FakeTab(2, "a.php", 600_000),
        FakeTab(3, "b.php", 600_000),  # 900k + 600k + 600k > 2M: left out
        FakeTab(4, "c.php", 300_000),
        FakeTab(5, "saved.php", 10, dirty=False),
        FakeTab(6, None, 10),
    ]
    open_tab.window = SimpleNamespace(views=lambda: tabs)  # type: ignore[attr-defined]
    provider = _provider()
    snap = provider.snapshot(open_tab, None)  # type: ignore[arg-type]
    assert sorted(Path(p).name for p in snap.overrides) == ["a.php", "c.php"]
    assert sum(len(t) for t in snap.overrides.values()) + 900_000 <= features.MAX_TABS_TOTAL


def test_a_project_the_editor_no_longer_has_is_forgotten_at_the_next_lookup() -> None:
    from php import defs_index

    ctx = SimpleNamespace(
        settings=SimpleNamespace(get_own=lambda key, default=None: True),
        project_files=lambda root=None: None,  # no window has any project
    )
    provider = features.Definitions(ctx)
    defs_index.Index(defs_index.Snapshot("C:/proj", ("a.php",), 1)).read("C:/proj/a.php")
    assert defs_index.kept_roots()
    provider.roots.add("C:/proj")
    provider.forget_closed()
    assert defs_index.kept_roots() == [] and not provider.roots
