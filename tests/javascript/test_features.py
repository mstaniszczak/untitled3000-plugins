"""javascript/features.py: what is registered depends on the plugin API of the editor."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from untitled3000 import api

from javascript import defs, features


class Ctx18:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.settings = SimpleNamespace(get_own=lambda key, default: default)

    def on_dispose(self, fn: Any) -> None:
        self.calls.append(("dispose", {}))


class Ctx19(Ctx18):
    def definition_provider(self, fn: Any, **kwargs: Any) -> None:
        self.calls.append(("definition", kwargs))

    def project_files(self, root: Any = None) -> None:
        return None


def test_nothing_is_registered_on_api_1_8() -> None:
    ctx = Ctx18()
    features.register(ctx)  # type: ignore[arg-type]
    assert ctx.calls == []


def test_the_definition_provider_is_a_fallback_on_api_1_9(monkeypatch: Any) -> None:
    monkeypatch.setattr(features._api, "OutlineItem", object, raising=False)
    ctx = Ctx19()
    features.register(ctx)  # type: ignore[arg-type]
    (name, kwargs), _dispose = ctx.calls
    assert name == "definition" and kwargs["fallback"] is True
    assert kwargs["syntaxes"] == ["javascript"] and kwargs["timeout"] == features.PROVIDER_TIMEOUT


def test_a_lookup_returns_api_locations(tmp_path: Path) -> None:
    (tmp_path / "a.js").write_text("export function f() {}\n", encoding="utf-8")
    main = tmp_path / "main.js"
    text = "import { f } from './a.js';\nf();\n"
    main.write_text(text, encoding="utf-8")
    provider = features.Definitions(Ctx19())
    req = defs.Request("javascript", text, text.index("f()"), str(main))
    got = asyncio.run(provider.lookup(req, defs.Snapshot(str(tmp_path))))
    assert [(Path(x.path).name, x.line) for x in got] == [("a.js", 0)]
    assert isinstance(got[0], api.Location)
