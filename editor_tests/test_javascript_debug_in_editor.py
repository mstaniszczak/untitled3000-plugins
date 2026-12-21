"""Node.js debugging inside the real editor (plugin API 1.8.0, editor 0.10.0): the pack's debugger
runs a script with F5, stops at a breakpoint and shows a variable.

Uses ``JS_DEBUG_NODE`` (the ``node`` executable) or else ``node`` from ``PATH``; skipped without
Node.js 18 or newer."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from conftest import pump
from untitled3000 import api

pytestmark = pytest.mark.skipif(
    not hasattr(api, "AdapterStart"), reason="the javascript pack needs plugin API 1.8.0 (0.10.0)"
)

REPO = Path(__file__).resolve().parent.parent
PLUGIN_SRC = REPO / "javascript"
TIMEOUT = 60.0


def _find_node() -> str:
    node = os.environ.get("JS_DEBUG_NODE") or shutil.which("node") or ""
    if not node or not Path(node).is_file():
        return ""
    try:
        out = subprocess.run([node, "--version"], capture_output=True, text=True, timeout=20).stdout
    except (OSError, subprocess.SubprocessError):
        return ""
    m = re.match(r"v(\d+)\.", out.strip())
    return node if m and int(m.group(1)) >= 18 else ""


NODE = _find_node()
SCRIPT = """\
function scale(v, k) {
  const r = v * k;
  return r;
}
const name = "Zażółć";
let total = 0;
for (const i of [1, 2, 3]) {
  total += scale(i, 10);
}
console.log("sum " + total);
"""


@pytest.fixture
def js_home(tmp_path: Path) -> Path:
    home = tmp_path / "home"
    data = home / "data"
    (data / "plugins").mkdir(parents=True)
    shutil.copytree(
        PLUGIN_SRC, data / "plugins" / "javascript", ignore=shutil.ignore_patterns("__pycache__")
    )
    (data / "plugins.json").write_text(json.dumps({"javascript": {"enabled": True}}))
    return home


@pytest.fixture
def frame(js_home: Path, u3k: Any) -> Iterator[Any]:
    host = u3k.app.plugins
    host.start(defer=False)
    rec = host.records["javascript"]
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


@pytest.mark.skipif(not NODE, reason="no Node.js 18 or newer")
def test_f5_stops_at_a_breakpoint_and_shows_a_variable(frame: Any, tmp_path: Path) -> None:
    from untitled3000.core.settings import parse_settings_object
    from untitled3000.ui.debug import gutter
    from untitled3000.ui.editor.styling import MARGIN_DEBUG

    u3k = frame
    root = tmp_path / "projekty żółte" / "demo shop"
    root.mkdir(parents=True)
    script = root / "run (1).js"
    script.write_bytes(SCRIPT.encode("utf-8"))
    (root / "package.json").write_text("{}", encoding="utf-8")
    launch = {
        "configurations": [
            {
                "name": "Node: run",
                "type": "node",
                "request": "launch",
                "program": "${workspaceFolder}/run (1).js",
                "cwd": "${workspaceFolder}",
            }
        ]
    }
    (root / ".untitled").mkdir()
    (root / ".untitled" / "launch.json").write_text(json.dumps(launch), encoding="utf-8")
    u3k.app.settings.set_layer(
        "user", parse_settings_object({"javascript": {"debug": {"node_executable": NODE}}})
    )
    u3k.workspace.load(root)
    u3k.open_file(script)
    assert pump(lambda: u3k.find_view(script.resolve()) is not None, timeout=TIMEOUT)
    view = u3k.find_view(script.resolve())
    u3k.focus_view(view)
    assert pump(lambda: u3k.active_view() is view)
    assert pump(lambda: view.GetMarginWidth(MARGIN_DEBUG) > 0)  # the pack's debugger
    view.GotoLine(1)  # const r = v * k; (0-based)
    assert u3k.run_command("debug.toggle_breakpoint")
    dbg = u3k.debug
    assert u3k.run_command("debug.start", {"name": "Node: run"})
    assert pump(lambda: dbg.stopped, timeout=TIMEOUT)
    assert pump(lambda: dbg.exec_mark is not None and dbg.exec_mark[1] == 1, timeout=10)
    assert pump(lambda: gutter.ENABLED in gutter.markers_on(view, 1))
    assert pump(lambda: any("scale" in t for t in _texts(dbg.panes.stack.tree)), timeout=10)
    variables = dbg.panes.variables
    assert pump(lambda: any(t.startswith("v = 1") for t in _texts(variables.vt.tree)), timeout=10)
    assert u3k.run_command("debug.remove_all_breakpoints")
    assert u3k.run_command("debug.start")  # F5 while paused = continue
    assert pump(lambda: dbg.sstate == "terminated", timeout=TIMEOUT)
    assert "sum 60" in dbg.panes.console.text()
