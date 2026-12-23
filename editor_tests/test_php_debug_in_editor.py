"""PHP debugging with Xdebug inside the real editor (plugin API 1.8.0, editor 0.10.0): the pack's
debugger runs a script with F5, stops at a breakpoint and shows a variable.

Skipped without PHP with Xdebug 3: set ``PHP_XDEBUG_PHP`` (the ``php`` executable) and, when
Xdebug is loaded by a ``php.ini`` of its own, ``PHP_XDEBUG_INI_DIR`` (its folder, used as
``PHPRC``). Run from an editor checkout with API 1.8.0; older editors skip it."""

from __future__ import annotations

import json
import os
import shutil
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from conftest import pump
from untitled3000 import api

pytestmark = pytest.mark.skipif(
    not hasattr(api, "AdapterStart"), reason="the php pack needs plugin API 1.8.0 (0.10.0)"
)

REPO = Path(__file__).resolve().parent.parent
PLUGIN_SRC = REPO / "php"
TIMEOUT = 60.0
PHP = os.environ.get("PHP_XDEBUG_PHP", "")
SCRIPT = """\
<?php
function scale(int $v, int $k): int {
    $r = $v * $k;
    return $r;
}
$name = "Zażółć";
$total = 0;
foreach ([1, 2, 3] as $i) {
    $total += scale($i, 10);
}
echo "sum $total\\n";
"""


@pytest.fixture
def php_home(tmp_path: Path) -> Path:
    home = tmp_path / "home"
    data = home / "data"
    (data / "plugins").mkdir(parents=True)
    shutil.copytree(
        PLUGIN_SRC, data / "plugins" / "php", ignore=shutil.ignore_patterns("__pycache__")
    )
    (data / "plugins.json").write_text(json.dumps({"php": {"enabled": True}}))
    return home


@pytest.fixture
def frame(php_home: Path, u3k: Any) -> Iterator[Any]:
    host = u3k.app.plugins
    host.start(defer=False)
    rec = host.records["php"]
    assert rec.state in ("inactive", "active"), rec.error
    yield u3k
    host.shutdown()
    for mod in [m for m in sys.modules if m.startswith("u3k_plugins")]:
        del sys.modules[mod]


def _texts(tree: Any, item: Any = None) -> list[str]:
    item = item if item is not None else tree.GetRootItem()
    out: list[str] = []
    child, cookie = tree.GetFirstChild(item)
    while child.IsOk():
        out.append(tree.GetItemText(child))
        out += _texts(tree, child)
        child, cookie = tree.GetNextChild(item, cookie)
    return out


@pytest.mark.skipif(not PHP or not Path(PHP).is_file(), reason="no PHP with Xdebug 3")
def test_f5_stops_at_a_breakpoint_and_shows_a_variable(
    frame: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from untitled3000.core.settings import parse_settings_object
    from untitled3000.ui.debug import gutter
    from untitled3000.ui.editor.styling import MARGIN_DEBUG

    ini = os.environ.get("PHP_XDEBUG_INI_DIR")
    if ini:
        monkeypatch.setenv("PHPRC", ini)
    u3k = frame
    root = tmp_path / "projekty żółte" / "demo shop"
    root.mkdir(parents=True)
    script = root / "run.php"
    script.write_bytes(SCRIPT.encode("utf-8"))
    (root / "composer.json").write_text("{}", encoding="utf-8")
    launch = {
        "configurations": [
            {
                "name": "PHP: run",
                "type": "php",
                "request": "launch",
                "program": "${workspaceFolder}/run.php",
                "cwd": "${workspaceFolder}",
            }
        ]
    }
    (root / ".untitled").mkdir()
    (root / ".untitled" / "launch.json").write_text(json.dumps(launch), encoding="utf-8")
    u3k.app.settings.set_layer(
        "user", parse_settings_object({"php": {"debug": {"php_executable": PHP}}})
    )
    u3k.workspace.load(root)
    u3k.open_file(script)
    assert pump(lambda: u3k.find_view(script.resolve()) is not None, timeout=TIMEOUT)
    view = u3k.find_view(script.resolve())
    u3k.focus_view(view)
    assert pump(lambda: u3k.active_view() is view)
    assert pump(lambda: view.GetMarginWidth(MARGIN_DEBUG) > 0)  # the pack's debugger
    view.GotoLine(3)  # $r = $v * $k;
    assert u3k.run_command("debug.toggle_breakpoint")
    dbg = u3k.debug
    assert u3k.run_command("debug.start", {"name": "PHP: run"})
    assert pump(lambda: dbg.stopped, timeout=TIMEOUT)
    assert pump(lambda: dbg.exec_mark is not None and dbg.exec_mark[1] == 3, timeout=10)
    assert pump(lambda: gutter.ENABLED in gutter.markers_on(view, 3))
    assert pump(lambda: any("scale" in t for t in _texts(dbg.panes.stack.tree)), timeout=10)
    variables = dbg.panes.variables
    assert pump(lambda: any(t.startswith("$v = 1") for t in _texts(variables.vt.tree)), timeout=10)
    assert u3k.run_command("debug.remove_all_breakpoints")
    assert u3k.run_command("debug.start")  # F5 while paused = continue
    assert pump(lambda: dbg.sstate == "terminated", timeout=TIMEOUT)
    assert "sum 60" in dbg.panes.console.text()
