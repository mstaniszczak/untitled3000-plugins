"""The ``css`` pack inside the real editor (plugin API 1.8.0, editor 0.10.0): SCSS and Less
files are detected and coloured, the CSS server is registered; with API 1.9 (0.10.1) the
Outline pane and F12 work without a server. Older editors skip what they lack."""

from __future__ import annotations

import json
import shutil
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from conftest import pump
from untitled3000 import api

pytestmark = pytest.mark.skipif(
    not hasattr(api, "AdapterStart"), reason="the css pack needs plugin API 1.8.0 (0.10.0)"
)

PLUGIN_SRC = Path(__file__).resolve().parent.parent / "css"
TIMEOUT = 30.0
SCSS = "$gap: 4px; // note\n.card {\n  margin: $gap;\n  &-x { color: red; }\n}\n"


@pytest.fixture
def css_home(tmp_path: Path) -> Path:
    home = tmp_path / "home"
    data = home / "data"
    (data / "plugins").mkdir(parents=True)
    shutil.copytree(
        PLUGIN_SRC, data / "plugins" / "css", ignore=shutil.ignore_patterns("__pycache__")
    )
    (data / "plugins.json").write_text(json.dumps({"css": {"enabled": True}}))
    return home


@pytest.fixture
def frame(css_home: Path, u3k: Any) -> Iterator[Any]:
    host = u3k.app.plugins
    host.start(defer=False)
    rec = host.records["css"]
    assert rec.state in ("inactive", "active"), rec.error
    yield u3k
    host.shutdown()
    for mod in [m for m in sys.modules if m.startswith("u3k_plugins")]:
        del sys.modules[mod]


def _open(u3k: Any, path: Path, text: str) -> Any:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8"))
    u3k.open_file(path)
    assert pump(lambda: u3k.find_view(path.resolve()) is not None, timeout=TIMEOUT)
    view = u3k.find_view(path.resolve())
    u3k.focus_view(view)
    assert pump(lambda: u3k.active_view() is view)
    view.Colourise(0, -1)
    return view


def test_scss_and_less_are_detected_and_coloured(frame: Any, tmp_path: Path) -> None:
    view = _open(frame, tmp_path / "a.scss", SCSS)
    assert view.buffer.syntax == "scss"
    var = view.GetStyleAt(0)  # "$gap"
    comment = view.GetStyleAt(SCSS.index("// note") + 3)
    assert var != comment and comment != view.GetStyleAt(SCSS.index("margin"))
    less = _open(frame, tmp_path / "b.less", "@c: red; // note\n.a { color: @c; }\n")
    assert less.buffer.syntax == "less"
    assert less.GetStyleAt(0) != less.GetStyleAt(len("@c: red; // n"))


def test_css_files_stay_the_editors_own(frame: Any, tmp_path: Path) -> None:
    view = _open(frame, tmp_path / "a.css", ".a { color: red; }\n")
    assert view.buffer.syntax == "css"


def test_the_css_server_is_registered_for_every_folder(frame: Any) -> None:
    servers = frame.app.settings.get("lsp.servers")
    assert "css" in servers and list(servers["css"]["languages"]) == ["css", "scss", "less"]


def _project(tmp_path: Path) -> Path:
    root = tmp_path / "shop"
    root.mkdir()
    (root / "_vars.scss").write_text("$brand: red;\n$gap: 1px;\n", encoding="utf-8")
    return root


@pytest.mark.skipif(not hasattr(api, "OutlineItem"), reason="needs plugin API 1.9.0")
def test_the_outline_pane_lists_the_stylesheet_without_a_server(frame: Any, tmp_path: Path) -> None:
    view = _open(frame, tmp_path / "a.scss", SCSS)
    outline = frame.outline
    assert pump(
        lambda: outline.view is view and [s.name for s in outline.symbols] == ["$gap", ".card"],
        20,
    )
    card = outline.symbols[1]
    assert [c.name for c in card.children] == ["&-x"]


@pytest.mark.skipif(not hasattr(api, "OutlineItem"), reason="needs plugin API 1.9.0")
def test_f12_without_a_server_follows_a_variable_into_another_file(
    frame: Any, tmp_path: Path
) -> None:
    from tests.ui.conftest import wait_project

    root = _project(tmp_path)
    frame.open_folder(root)
    wait_project(frame, timeout=20)
    assert pump(lambda: "_vars.scss" in frame.project_index.index.snapshot()[1], 20)
    text = '@use "vars";\n.a { color: vars.$gap; }\n'
    view = _open(frame, root / "main.scss", text)
    pos = len(text[: text.index("$gap")].encode()) + 2
    view.SetSelection(pos, pos)
    assert frame.run_command("lsp.goto_definition")
    target = (root / "_vars.scss").resolve()
    assert pump(lambda: (v := frame.active_view()) is not None and v.buffer.path == target, 20)
    v = frame.active_view()
    assert v.LineFromPosition(v.GetCurrentPos()) == 1


CSS_ONLY = ":root {\n  --space: 8px;\n}\n.card {\n  margin: var(--space);\n}\n"


@pytest.mark.skipif(not hasattr(api, "OutlineItem"), reason="needs plugin API 1.9.0")
def test_a_project_with_only_css_files_gets_the_outline_and_f12(frame: Any, tmp_path: Path) -> None:
    """CSS is the editor's language, not the pack's: the pack activates on it all the same."""
    from tests.ui.conftest import wait_project

    root = tmp_path / "plain"
    root.mkdir()
    (root / "tokens.css").write_text(":root {\n  --gap: 1px;\n}\n", encoding="utf-8")
    frame.open_folder(root)
    wait_project(frame, timeout=20)
    assert pump(lambda: "tokens.css" in frame.project_index.index.snapshot()[1], 20)
    view = _open(frame, root / "site.css", CSS_ONLY)
    assert view.buffer.syntax == "css"
    outline = frame.outline
    assert pump(
        lambda: outline.view is view and [s.name for s in outline.symbols] == [":root", ".card"],
        20,
    )
    assert [c.name for c in outline.symbols[0].children] == ["--space"]
    pos = len(CSS_ONLY[: CSS_ONLY.index("--space);")].encode()) + 2
    view.SetSelection(pos, pos)
    assert frame.run_command("lsp.goto_definition")
    assert pump(lambda: view.LineFromPosition(view.GetCurrentPos()) == 1, 20)
