"""The ``cpp`` language pack inside the real editor (plugin API 1.8.0, editor 0.10.0): C / C++
files get the pack's syntax and the breakpoint margin; *C++: Switch Header / Source* (Alt+O,
and the old id ``lsp.switch_header_source``) finds the paired file without a language server
(the GUI tests start none); its Code menu entry sits after *Find References*; and, with
clang++ and lldb-dap installed, a C++ program is built and debugged through the debugger UI
(the launch.json ``build`` step, the margin, stop marks, panes, console, step, exit code).

Run from an editor checkout with API 1.8.0; older editors skip it. The debugging test skips
without clang++ / lldb-dap, on Windows without the python310.dll LLVM's lldb needs (set
``U3K_TEST_LLDB_PYTHON_DIR``), and on macOS while Developer Mode is off."""

from __future__ import annotations

import json
import os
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
    not hasattr(api, "AdapterStart"), reason="the cpp pack needs plugin API 1.8.0 (0.10.0)"
)

REPO = Path(__file__).resolve().parent.parent
PLUGIN_SRC = REPO / "cpp"
IS_WINDOWS = sys.platform == "win32"
TIMEOUT = 30.0
APP = """\
#include <cstdio>

static int scale(int v, int k) {
    int r = v * k;
    return r;
}

int main() {
    int total = 0;
    for (int i = 0; i < 4; ++i) {
        total += scale(i, 10);
    }
    std::printf("sum %d\\n", total);
    return 5;
}
"""


@pytest.fixture
def cpp_home(tmp_path: Path) -> Path:
    home = tmp_path / "home"
    data = home / "data"
    (data / "plugins").mkdir(parents=True)
    shutil.copytree(
        PLUGIN_SRC, data / "plugins" / "cpp", ignore=shutil.ignore_patterns("__pycache__")
    )
    (data / "plugins.json").write_text(json.dumps({"cpp": {"enabled": True}}))
    return home


@pytest.fixture
def frame(cpp_home: Path, u3k: Any) -> Iterator[Any]:
    host = u3k.app.plugins
    host.start(defer=False)
    rec = host.records["cpp"]
    assert rec.state in ("inactive", "active"), rec.error
    yield u3k
    host.shutdown()
    for mod in [m for m in sys.modules if m.startswith("u3k_plugins")]:
        del sys.modules[mod]


def _open(u3k: Any, path: Path) -> Any:
    u3k.open_file(path)
    assert pump(lambda: u3k.find_view(path.resolve()) is not None, timeout=TIMEOUT)
    view = u3k.find_view(path.resolve())
    u3k.focus_view(view)
    assert pump(lambda: u3k.active_view() is view)
    return view


def test_switch_header_source_without_a_server(frame: Any, tmp_path: Path) -> None:
    from untitled3000.ui.editor.styling import MARGIN_DEBUG

    u3k = frame
    root = tmp_path / "proj"
    (root / "src").mkdir(parents=True)
    (root / "include").mkdir()
    header = (root / "include" / "geometry.h").resolve()
    header.write_bytes(b"#pragma once\n")
    source = root / "src" / "geometry.cpp"
    source.write_bytes(b'#include "geometry.h"\n')
    u3k.workspace.load(root)
    view = _open(u3k, source)
    assert view.buffer.syntax == "cpp"
    assert pump(lambda: view.GetMarginWidth(MARGIN_DEBUG) > 0)  # the pack's debugger
    assert u3k.run_command("cpp.switch_header_source")
    assert pump(lambda: u3k.active_view() is not None and u3k.active_view() is not view, TIMEOUT)
    assert u3k.active_view().buffer.path == header
    # the old id (users' key bindings, menu entries) runs the pack's command
    assert u3k.run_command("lsp.switch_header_source")
    assert pump(lambda: u3k.active_view() is view, timeout=TIMEOUT)
    (root / "alone.cpp").write_bytes(b"int x;\n")
    alone = _open(u3k, root / "alone.cpp")
    assert u3k.run_command("cpp.switch_header_source")
    assert pump(
        lambda: "No header / source file found" in u3k.GetStatusBar().GetStatusText(), TIMEOUT
    )
    assert u3k.active_view() is alone


def test_the_menu_entry_sits_after_find_references(frame: Any) -> None:
    from untitled3000.core import jsonc
    from untitled3000.core.paths import package_data_dir

    host = frame.app.plugins
    spec = host.contributions.extend_menu(jsonc.load(package_data_dir() / "default_menu.jsonc"))
    code = next(t for t in spec if str(t["caption"]).replace("&", "") == "Code")
    ids = [c.get("command") if isinstance(c, dict) else c for c in code["children"]]
    assert ids[ids.index("lsp.find_references") + 1] == "cpp.switch_header_source"


# == a real C++ program (clang++ + lldb-dap) ======================================================
def _toolchain() -> Any:
    sys.path.insert(0, str(REPO))
    try:
        from cpp import toolchain
    finally:
        sys.path.remove(str(REPO))
    return toolchain


def _which(toolchain: Any, name: str) -> str | None:
    found = shutil.which(name)
    if found:
        return found
    for d in toolchain.llvm_bin_dirs():
        found = shutil.which(name, path=str(d))
        if found:
            return found
    return None


def _debugging_allowed() -> bool:
    if sys.platform != "darwin":
        return True
    try:
        out = subprocess.run(
            ["DevToolsSecurity", "-status"], capture_output=True, text=True, timeout=10
        )
    except (OSError, subprocess.SubprocessError):
        return True
    return "disabled" not in (out.stdout + out.stderr).lower()


def _tools() -> tuple[str, str]:
    toolchain = _toolchain()
    clang, lldb_dap = _which(toolchain, "clang++"), _which(toolchain, "lldb-dap")
    if clang is None or lldb_dap is None:
        pytest.skip("clang++ / lldb-dap not installed")
    if not _debugging_allowed():
        pytest.skip("macOS Developer Mode is off: lldb-dap may not control a process")
    python_dir = ""
    dll = toolchain.python_dll_needed(Path(lldb_dap).parent) if IS_WINDOWS else None
    if dll is not None and toolchain.find_dll_dir(dll)[0] is None:
        extra = os.environ.get("U3K_TEST_LLDB_PYTHON_DIR")
        if not extra or not (Path(extra) / dll).is_file():
            pytest.skip(f"lldb-dap needs {dll} (set U3K_TEST_LLDB_PYTHON_DIR)")
        python_dir = extra
    return clang, python_dir


def _texts(tree: Any, item: Any = None) -> list[str]:
    item = item if item is not None else tree.GetRootItem()
    out: list[str] = []
    child, cookie = tree.GetFirstChild(item)
    while child.IsOk():
        out.append(tree.GetItemText(child))
        out += _texts(tree, child)
        child, cookie = tree.GetNextChild(item, cookie)
    return out


def test_build_and_debug_a_cpp_program(frame: Any, tmp_path: Path) -> None:
    from untitled3000.core.settings import parse_settings_object
    from untitled3000.ui.debug import gutter
    from untitled3000.ui.editor.styling import MARGIN_DEBUG

    clang, python_dir = _tools()
    u3k = frame
    root = tmp_path / "cppapp"
    root.mkdir()
    (root / "app.cpp").write_bytes(APP.encode("utf-8"))
    exe = "app.exe" if IS_WINDOWS else "app"
    launch = {
        "configurations": [
            {
                "name": "C++: app",
                "type": "lldb-dap",
                "request": "launch",
                "program": "${workspaceFolder}/app",
                "build": [clang, "-g", "-O0", "app.cpp", "-o", exe],
            }
        ]
    }
    (root / ".untitled").mkdir()
    (root / ".untitled" / "launch.json").write_text(json.dumps(launch), encoding="utf-8")
    u3k.app.settings.set_layer(
        "user", parse_settings_object({"cpp": {"debug": {"lldb_python_dir": python_dir}}})
    )
    u3k.workspace.load(root)
    view = _open(u3k, root / "app.cpp")
    assert pump(lambda: view.GetMarginWidth(MARGIN_DEBUG) > 0)
    view.GotoLine(3)  # int r = v * k;
    assert u3k.run_command("debug.toggle_breakpoint")
    dbg = u3k.debug
    assert u3k.run_command("debug.start", {"name": "C++: app"})
    assert pump(lambda: dbg.stopped, timeout=60)  # the build runs first (about 1-2 s)
    assert (root / exe).is_file()
    assert pump(lambda: dbg.exec_mark is not None and dbg.exec_mark[1] == 3)
    assert pump(lambda: gutter.ENABLED in gutter.markers_on(view, 3))
    console = dbg.panes.console
    assert "> " in console.text() and "Build finished" in console.text()
    assert pump(lambda: any("scale" in t for t in _texts(dbg.panes.stack.tree)), timeout=10)
    variables = dbg.panes.variables
    assert pump(lambda: "v = 0" in _texts(variables.vt.tree), timeout=10)
    assert "k = 10" in _texts(variables.vt.tree)
    dbg.add_watch("v + k")
    assert pump(lambda: any("v + k = " in t for t in _texts(dbg.panes.watch.vt.tree)), timeout=10)
    assert u3k.run_command("debug.step_over")
    assert pump(lambda: dbg.stopped and dbg.exec_mark is not None and dbg.exec_mark[1] == 4)
    assert u3k.run_command("debug.remove_all_breakpoints")  # else it stops 3 more times
    assert u3k.run_command("debug.start")  # F5 while paused = continue
    assert pump(lambda: dbg.sstate == "terminated", timeout=TIMEOUT)
    text = console.text()
    assert "sum 60" in text
    assert "exit code 5" in text
