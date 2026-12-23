"""The ``php`` pack's outline and go to definition without a server inside the real editor
(plugin API 1.9.0, editor 0.10.1): the Outline pane of a PHP file, F12 with no language server,
and no second list when something else already answered. Older editors skip it."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from conftest import pump
from test_php_in_editor import _open, frame, php_home  # noqa: F401 - fixtures and helper
from untitled3000 import api

pytestmark = pytest.mark.skipif(
    not hasattr(api, "OutlineItem"), reason="needs plugin API 1.9.0 (editor 0.10.1)"
)

CONTROLLER = """<?php
namespace App\\Controller;

use App\\Repository\\PostRepository;

final class BlogController
{
    public function __construct(private PostRepository $posts) {}

    public function index(int $page): array
    {
        return $this->posts->findLatest($page);
    }
}
"""
REPOSITORY = """<?php
namespace App\\Repository;

class PostRepository
{
    public function findLatest(int $n): array
    {
        return [];
    }
}
"""


def _project(tmp_path: Path) -> Path:
    root = tmp_path / "shop"
    (root / "src/Controller").mkdir(parents=True)
    (root / "src/Repository").mkdir(parents=True)
    (root / "composer.json").write_text('{"autoload": {"psr-4": {"App\\\\": "src/"}}}')
    (root / "src/Repository/PostRepository.php").write_text(REPOSITORY, encoding="utf-8")
    return root


def _open_project(frame: Any, root: Path) -> None:  # noqa: F811
    """Open ``root`` as the project and wait until the editor's file index has its files."""
    from tests.ui.conftest import wait_project

    frame.open_folder(root)
    wait_project(frame, timeout=20)
    wanted = "src/Repository/PostRepository.php"
    assert pump(lambda: wanted in frame.project_index.index.snapshot()[1], 20)


def test_the_outline_pane_shows_a_php_file_without_a_server(frame: Any, tmp_path: Path) -> None:  # noqa: F811
    root = _project(tmp_path)
    view, _style = _open(frame, root / "src/Controller/BlogController.php", CONTROLLER)
    outline = frame.outline
    assert pump(
        lambda: outline.view is view and [s.name for s in outline.symbols] == ["App\\Controller"],
        20,
    )
    ns = outline.symbols[0]
    (cls,) = ns.children
    labels = {c.name: (c.kind_label, c.visibility) for c in cls.children}
    assert labels["index"] == ("method", "public")
    assert labels["posts"] == ("property", "private")  # promoted constructor property


def test_f12_without_a_server_finds_the_method(frame: Any, tmp_path: Path) -> None:  # noqa: F811
    root = _project(tmp_path)
    _open_project(frame, root)
    target = (root / "src/Repository/PostRepository.php").resolve()
    view, _style = _open(frame, root / "src/Controller/BlogController.php", CONTROLLER)
    pos = len(CONTROLLER[: CONTROLLER.index("findLatest")].encode()) + 2
    view.SetSelection(pos, pos)
    assert frame.run_command("lsp.goto_definition")
    assert pump(lambda: (v := frame.active_view()) is not None and v.buffer.path == target, 20)
    v = frame.active_view()
    assert v.LineFromPosition(v.GetCurrentPos()) == 5


def test_an_answering_provider_means_no_second_list(frame: Any, tmp_path: Path) -> None:  # noqa: F811
    from untitled3000.ui.plugins.host import PluginRecord
    from untitled3000.ui.plugins.wx_api import PluginRuntime

    root = _project(tmp_path)
    _open_project(frame, root)
    other = tmp_path / "other.txt"
    other.write_text("x\n", encoding="utf-8")
    rt = PluginRuntime(frame.app.plugins, PluginRecord("exact", tmp_path / "e", builtin=False))
    try:
        rt.definition_provider(lambda v, p: [api.Location(other, 0)], syntaxes=["php"])
        view, _style = _open(frame, root / "src/Controller/BlogController.php", CONTROLLER)
        pos = len(CONTROLLER[: CONTROLLER.index("findLatest")].encode()) + 2
        view.SetSelection(pos, pos)
        assert frame.run_command("lsp.goto_definition")
        assert pump(
            lambda: (v := frame.active_view()) is not None and v.buffer.path == other.resolve(), 20
        )
    finally:
        rt.dispose()
