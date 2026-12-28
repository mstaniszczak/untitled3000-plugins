"""css/features.py: what the pack registers depends on the plugin API of the editor it runs in.
These tests run against the pinned editor 0.10.0 (API 1.8): ``api`` has none of the 1.9 names,
so a stand-in for them is put in place where the 1.9 behaviour is tested."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from css import features, main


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
    calls: list[tuple[str, tuple[Any, ...], dict[str, Any]]] = field(default_factory=list)


class Ctx19(Ctx18):
    def outline_provider(self, fn: Any, **kwargs: Any) -> None:
        self.calls.append(("outline", (fn,), kwargs))

    def definition_provider(self, fn: Any, **kwargs: Any) -> None:
        self.calls.append(("definition", (fn,), kwargs))

    def project_files(self, root: Any = None) -> None:
        return None

    @property
    def settings(self) -> Any:
        return SimpleNamespace(get_own=lambda key, default=None: default)

    def on_dispose(self, fn: Any) -> None:
        self.calls.append(("dispose", (fn,), {}))


@pytest.fixture(autouse=True)
def no_linter(monkeypatch: pytest.MonkeyPatch) -> None:
    """Stylelint is registered on every API (``tests/lintkit``): not what these tests are about."""
    nothing = SimpleNamespace(activate=lambda: None)
    monkeypatch.setattr(main, "Checker", lambda *_args: nothing)


def test_nothing_is_registered_on_api_1_8(monkeypatch: pytest.MonkeyPatch) -> None:
    ctx = Ctx18()
    monkeypatch.setattr(features, "_api", SimpleNamespace())  # 1.8: no OutlineItem either
    main.activate(ctx)  # type: ignore[arg-type]
    assert ctx.calls == []


def test_a_context_without_the_1_9_names_registers_nothing_even_with_the_method(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ctx = Ctx19()
    monkeypatch.setattr(features, "_api", SimpleNamespace())
    main.activate(ctx)  # type: ignore[arg-type]
    assert ctx.calls == []


def test_the_providers_are_registered_after_the_server_and_as_a_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(features, "_api", SimpleNamespace(OutlineItem=FakeItem))
    ctx = Ctx19()
    main.activate(ctx)  # type: ignore[arg-type]
    name, (fn,), kwargs = ctx.calls[0]
    assert (name, kwargs) == ("outline", {"syntaxes": ["css", "scss", "less"]})  # not prefer
    _, _, dkw = ctx.calls[1]
    assert dkw["fallback"] is True and dkw["syntaxes"] == ["css", "scss", "less"]
    assert dkw["timeout"] > features.LOOKUP_DEADLINE
    text = "$gap: 4px;\n.card { @include x; }\n"
    items = fn(SimpleNamespace(text=text, syntax="scss", path=None))
    assert [(i.kind, i.name) for i in items] == [("variable", "$gap"), ("class", ".card")]


class FakeView:
    id = 1
    path: Path | None = None
    is_dirty = False
    window = None
    project_root = None

    def __init__(self, text: str, syntax: str = "scss") -> None:
        self._text, self.syntax = text, syntax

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
    text = "$gap: 1;\n.a { b: $gap; }\n"
    view = FakeView(text)
    view.path = Path("loose") / "a.scss"
    pos = text.rindex("$gap") + 2
    assert _provider(False).provide(view, pos) is None  # type: ignore[arg-type]
    assert _provider().provide(FakeView(text, "python"), pos) is None  # type: ignore[arg-type]
    answer = _provider().provide(view, pos)  # type: ignore[arg-type]
    assert asyncio.iscoroutine(answer)
    (loc,) = asyncio.run(answer)
    assert (loc.line, loc.path) == (0, Path("loose") / "a.scss")
