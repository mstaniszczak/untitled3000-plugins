"""php/features.py: what the pack registers depends on the plugin API of the editor it runs
in. These tests run against the pinned editor 0.10.0 (API 1.8): ``api`` has none of the 1.9
names, so a stand-in for them is put in place where the 1.9 behaviour is tested."""

from __future__ import annotations

from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any

import pytest
from untitled3000 import api

from php import features, main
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


def test_nothing_is_registered_on_api_1_8() -> None:
    ctx = Ctx18()
    assert not hasattr(api, "OutlineItem")
    main.activate(ctx)  # type: ignore[arg-type]
    assert ctx.calls == []


def test_a_context_without_the_1_9_names_registers_nothing_even_with_the_method(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ctx = Ctx19()
    monkeypatch.setattr(features, "_api", SimpleNamespace())
    main.activate(ctx)  # type: ignore[arg-type]
    assert ctx.calls == []


def test_the_outline_provider_is_registered_for_php_before_the_servers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(features, "_api", SimpleNamespace(OutlineItem=FakeItem))
    ctx = Ctx19()
    main.activate(ctx)  # type: ignore[arg-type]
    ((name, (fn,), kwargs),) = ctx.calls
    assert name == "outline"
    assert kwargs == {"syntaxes": ["php"], "prefer": True}
    text = "<?php\nnamespace A;\nclass K { private int $x = 1; }\n"
    items = fn(SimpleNamespace(text=text, syntax="php", path=None))
    (ns,) = items
    assert (ns.kind, ns.name) == ("namespace", "A")
    (cls,) = ns.children
    (prop,) = cls.children
    assert (prop.kind, prop.visibility, prop.detail) == ("property", "private", ": int")
    assert [n.name for n in outline(text)] == ["A"]
