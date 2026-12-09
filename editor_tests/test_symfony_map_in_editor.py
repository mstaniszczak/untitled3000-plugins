"""Symfony Map inside the real editor: the plugin starts for a Twig file of a Symfony
project, F12 on a route name opens the controller action, on a template name the template,
the entity diagram opens as a Markdown tab (the static reading: ``symfony_map.live`` is
off here).

Run from an editor checkout that has the PHP and Twig syntaxes (editor 0.8.2); older
editors skip it."""

from __future__ import annotations

import json
import shutil
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from conftest import pump
from untitled3000.core.syntax import all_syntaxes

pytestmark = pytest.mark.skipif(
    "twig" not in {s.id for s in all_syntaxes()},
    reason="symfony_map needs the PHP and Twig syntaxes (editor 0.8.2)",
)

REPO = Path(__file__).resolve().parent.parent
PLUGIN_SRC = REPO / "symfony_map"
FIXTURE = REPO / "tests" / "symfony_map" / "fixture_project"
MODULE = "u3k_plugins.symfony_map.main"
TIMEOUT = 30


@pytest.fixture
def sf_home(tmp_path: Path) -> Path:
    home = tmp_path / "home"
    data = home / "data"
    (data / "plugins").mkdir(parents=True)
    shutil.copytree(
        PLUGIN_SRC, data / "plugins" / "symfony_map", ignore=shutil.ignore_patterns("__pycache__")
    )
    (data / "plugins.json").write_text(json.dumps({"symfony_map": {"enabled": True}}))
    # the source only: the answers do not depend on a PHP being installed
    (home / "config").mkdir()
    (home / "config" / "settings.jsonc").write_text(json.dumps({"symfony_map": {"live": False}}))
    return home


@pytest.fixture
def frame(sf_home: Path, u3k: Any) -> Iterator[Any]:
    host = u3k.app.plugins
    host.start(defer=False)
    rec = host.records["symfony_map"]
    assert rec.state in ("inactive", "active"), rec.error
    yield u3k
    host.shutdown()
    for mod in [m for m in sys.modules if m.startswith("u3k_plugins")]:
        del sys.modules[mod]


def _open(frame: Any, path: Path) -> Any:
    frame.open_file(path)
    assert pump(lambda: frame.find_view(path.resolve()) is not None, timeout=TIMEOUT)
    view = frame.find_view(path.resolve())
    frame.focus_view(view)
    return view


def test_routes_templates_and_the_entity_diagram(frame: Any, tmp_path: Path) -> None:
    root = tmp_path / "shop"
    shutil.copytree(FIXTURE, root)
    frame.workspace.load(root)
    index = root / "templates" / "blog" / "index.html.twig"
    view = _open(frame, index)
    assert view.buffer.syntax == "twig"
    assert pump(
        lambda: MODULE in sys.modules and sys.modules[MODULE]._plugin is not None, timeout=TIMEOUT
    )
    sf = sys.modules[MODULE]._plugin

    controller = (root / "src" / "Controller" / "BlogController.php").resolve()
    view.GotoPos(view.GetText().index("blog_show") + 2)
    assert frame.run_command("lsp.goto_definition")
    assert pump(lambda: frame.find_view(controller) is not None, timeout=TIMEOUT)
    target = frame.find_view(controller)
    assert pump(lambda: target.GetCurrentLine() == 24, timeout=TIMEOUT)
    p = sf.project()
    assert p is not None and p.mode == "static" and len(p.routes) == 7

    frame.focus_view(target)
    target.GotoPos(target.GetText().index("blog/index.html.twig") + 2)
    assert frame.run_command("lsp.goto_definition")
    assert pump(lambda: frame.active_view() is view, timeout=TIMEOUT)

    before = len(frame.views())
    assert frame.run_command("symfony.show_entity_diagram")
    assert pump(lambda: len(frame.views()) == before + 1, timeout=TIMEOUT)
    diagram = frame.active_view()
    assert diagram.buffer.syntax == "markdown"
    assert "```mermaid\nerDiagram\n    Post {" in diagram.GetText()
