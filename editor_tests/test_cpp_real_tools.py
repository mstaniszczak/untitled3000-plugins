"""The cpp pack's hooks against the real tools, without windows: the editor's LSP and debug
services drive clangd and lldb-dap through the pack's start hooks, as the plugin host would
(the pack's manifest registered, its hooks published).

* clangd (skipped without it): found through the hook's LLVM ``search_dirs`` in a folder that
  is not trusted (the editor's own ``PATH`` emptied, when clangd is in an LLVM install
  folder); the ``compile_commands.json`` discovery (``build/debug``, a folder clangd does not
  search itself) seen in the command and in the diagnostics; ``.c`` files announced as
  ``c``; *Switch Header / Source* as the pack asks it (``{"uri": …}`` with
  ``text_document=False``, what ``ctx.lsp.uri`` + ``ctx.lsp.request`` send).
* lldb-dap (skipped without clang++ / lldb-dap; on Windows without the python3XY.dll LLVM's
  lldb needs — set ``U3K_TEST_LLDB_PYTHON_DIR``; on macOS while Developer Mode is off):
  breakpoints, variables, step, exit code; ``stopOnEntry``; ``"env"`` with ``null``
  removing a variable; attach by pid + detach; a missing program.

Run from an editor checkout with API 1.8.0 (``vim/README.md#tests``); ``-p tests.conftest``
keeps the editor's test-process memory cap::

    uv run python -m pytest -p tests.conftest -c <this repo>/editor_tests/pytest.ini \\
        <this repo>/editor_tests/test_cpp_real_tools.py
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from untitled3000 import api

pytestmark = pytest.mark.skipif(
    not hasattr(api, "AdapterStart"), reason="the cpp pack needs plugin API 1.8.0 (0.10.0)"
)

REPO = Path(__file__).resolve().parent.parent
PLUGIN = REPO / "cpp"
IS_WINDOWS = sys.platform == "win32"
EXE = ".exe" if IS_WINDOWS else ""
TIMEOUT = 30.0


def _pack_modules() -> tuple[Any, Any]:
    """The pack's ``hooks`` and ``toolchain`` modules from this repository."""
    sys.path.insert(0, str(REPO))
    try:
        from cpp import hooks, toolchain
    finally:
        sys.path.remove(str(REPO))
    return hooks, toolchain


class Recorder:
    """A thread-safe event sink: tests wait for an event of a kind matching a predicate."""

    def __init__(self) -> None:
        self.events: list[Any] = []
        self._cond = threading.Condition()

    def __call__(self, ev: Any) -> None:
        with self._cond:
            self.events.append(ev)
            self._cond.notify_all()

    def of[E](self, kind: type[E]) -> list[E]:
        with self._cond:
            return [e for e in self.events if isinstance(e, kind)]

    def wait[E](
        self, kind: type[E], pred: Callable[[E], bool] = lambda e: True, timeout: float = TIMEOUT
    ) -> E:
        deadline = time.monotonic() + timeout
        with self._cond:
            while True:
                for e in self.events:
                    if isinstance(e, kind) and pred(e):
                        return e
                left = deadline - time.monotonic()
                if left <= 0:
                    raise TimeoutError(f"no {kind.__name__} event: {self.events[-5:]}")
                self._cond.wait(left)


def wait_until(cond: Callable[[], bool], timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    while not cond():
        if time.monotonic() > deadline:
            raise TimeoutError("condition not met")
        time.sleep(0.05)


@pytest.fixture(scope="module")
def pack() -> Iterator[tuple[Any, Any]]:
    """The cpp pack registered as the plugin host does: its language, server, debuggers and
    published hooks (its settings: what each test sets with ``HOOKS.set_settings``)."""
    from untitled3000.core.language_packs import ToolPaths
    from untitled3000.core.pack_hooks import HOOKS
    from untitled3000.core.pack_tools import PACK_DEBUGGERS, PACK_SERVERS, PackDebugger, PackServer
    from untitled3000.core.plugin_manifest import parse_manifest
    from untitled3000.core.syntax import REGISTRY

    hooks, toolchain = _pack_modules()
    manifest = parse_manifest(json.loads((PLUGIN / "plugin.json").read_text(encoding="utf-8")))
    lp = manifest.pack
    paths = ToolPaths("node", sys.executable, str(PLUGIN))
    regs = [REGISTRY.register(d, "cpp", (0, "cpp")) for d in lp.languages]
    regs += [PACK_SERVERS.register(s.name, PackServer("cpp", paths, s), "cpp") for s in lp.servers]
    regs += [
        PACK_DEBUGGERS.register(d.type, PackDebugger("cpp", paths, d), "cpp") for d in lp.debuggers
    ]
    refs = {h for x in (*lp.servers, *lp.debuggers) for h in x.hooks.values()}
    HOOKS.publish("cpp", {r: getattr(hooks, r.split(":")[1]) for r in refs})
    yield hooks, toolchain
    HOOKS.forget("cpp")
    for r in regs:
        r.dispose()


def _find(toolchain: Any, name: str) -> str | None:
    found = shutil.which(name)
    if found:
        return found
    for d in toolchain.llvm_bin_dirs():
        found = shutil.which(name, path=str(d))
        if found:
            return found
    return None


# == clangd ==================================================================================
HEADER = """\
#pragma once

namespace geo {

struct Point {
    int x;
    int y;
};

int manhattan(const Point& a, const Point& b);

}  // namespace geo
"""
GEOMETRY = """\
#include "geometry.h"

namespace geo {

int manhattan(const Point& a, const Point& b) {
    int dx = a.x - b.x;
    int dy = a.y - b.y;
    return (dx < 0 ? -dx : dx) + (dy < 0 ? -dy : dy);
}

}  // namespace geo
"""
MAIN = """\
#include "geometry.h"

int main() {
    geo::Point a{1, 2};
    geo::Point b{4, 6};
    int d = geo::manhattan(a, b);
    return d + undefined_name;
}
"""


class Clangd:
    def __init__(self, m: Any, rec: Recorder, root: Path, llvm_dir: Path | None) -> None:
        self.m = m
        self.rec = rec
        self.root = root
        self.llvm_dir = llvm_dir  # clangd's LLVM install folder (PATH emptied), else None

    def uri(self, rel: str) -> str:
        from untitled3000.services.lsp.uris import path_to_uri

        return path_to_uri(self.root / rel)


@pytest.fixture(scope="module")
def clangd(pack: tuple[Any, Any], tmp_path_factory: pytest.TempPathFactory) -> Iterator[Clangd]:
    from untitled3000.core.async_bridge import AsyncRuntime
    from untitled3000.services.lsp.events import ServerStateEvent
    from untitled3000.services.lsp.manager import LspManager
    from untitled3000.services.lsp.servers import ServerSpec
    from untitled3000.services.lsp.uris import path_to_uri

    _hooks, toolchain = pack
    llvm_dir = next((d for d in toolchain.llvm_bin_dirs() if (d / f"clangd{EXE}").is_file()), None)
    if llvm_dir is None and shutil.which("clangd") is None:
        pytest.skip("clangd not installed")
    root = tmp_path_factory.mktemp("cppproj")
    (root / "src").mkdir()
    (root / "include").mkdir()
    (root / "include" / "geometry.h").write_text(HEADER, encoding="utf-8")
    (root / "src" / "geometry.cpp").write_text(GEOMETRY, encoding="utf-8")
    (root / "src" / "main.cpp").write_text(MAIN, encoding="utf-8")
    db = root / "build" / "debug"
    db.mkdir(parents=True)
    entries = [
        {
            "directory": str(root),
            "file": str(root / "src" / name),
            "arguments": ["clang++", "-std=c++20", "-Iinclude", "-c", f"src/{name}"],
        }
        for name in ("main.cpp", "geometry.cpp")
    ]
    entries.append(
        {
            "directory": str(root),
            "file": str(root / "src" / "util.c"),
            "arguments": ["clang", "-std=c11", "-c", "src/util.c"],
        }
    )
    (db / "compile_commands.json").write_text(json.dumps(entries), encoding="utf-8")
    spec = ServerSpec(
        name="clangd",
        command=("clangd",),
        languages=("cpp",),
        hook="hooks:server_start",
        pack_settings={"clangd.background_index": False, "clangd.header_insertion": "never"},
    )
    rt = AsyncRuntime("clangd-pack").start()
    rec = Recorder()
    # not trusted (clangd's trusted_only is false); PATH emptied: only the LLVM folder the
    # hook names as search_dirs can find clangd
    m = LspManager(
        rt, root, [spec], rec, trusted=False, search_path="" if llvm_dir is not None else None
    )
    for rel in ("src/main.cpp", "src/geometry.cpp", "include/geometry.h"):
        m.open(path_to_uri(root / rel), "cpp", (root / rel).read_text(encoding="utf-8"))
    rec.wait(ServerStateEvent, lambda e: e.state in ("running", "missing", "crashed"))
    yield Clangd(m, rec, root, llvm_dir)
    m.stop().result(TIMEOUT)
    rt.shutdown()


def _details(c: Clangd) -> Any:
    (d,) = c.m.describe().result(TIMEOUT)
    return d


def test_clangd_starts_in_an_untrusted_folder_from_the_llvm_folder(clangd: Clangd) -> None:
    from untitled3000.services.lsp.events import ServerStateEvent

    ev = clangd.rec.wait(ServerStateEvent, lambda e: e.state not in ("starting", "initializing"))
    assert ev.state == "running", ev
    d = _details(clangd)
    if clangd.llvm_dir is None:
        pytest.skip("clangd is not in an LLVM install folder (found on PATH)")
    assert Path(d.command[0]).parent == clangd.llvm_dir  # PATH was empty: the search_dirs


def test_the_compile_commands_discovery(clangd: Clangd) -> None:
    from untitled3000.services.lsp.events import DiagnosticsEvent

    d = _details(clangd)
    db = clangd.root / "build" / "debug"
    assert f"--compile-commands-dir={db}" in d.command
    main = clangd.uri("src/main.cpp")
    ev = clangd.rec.wait(DiagnosticsEvent, lambda e: e.uri == main and bool(e.diagnostics))
    assert [x for x in ev.diagnostics if "undefined_name" in x["message"]]
    # the include path came from build/debug/compile_commands.json
    assert not [x for x in ev.diagnostics if "geometry.h" in x["message"]]


def test_switch_header_source_as_the_pack_asks_it(clangd: Clangd) -> None:
    """``{"uri": …}`` without the editor's ``textDocument``: what ``main.switch`` sends with
    ``ctx.lsp.uri(view)`` and ``ctx.lsp.request(…, text_document=False)``."""
    from untitled3000.services.lsp.uris import uri_key

    src, header = clangd.uri("src/geometry.cpp"), clangd.uri("include/geometry.h")
    for here, there in ((src, header), (header, src)):
        fut = clangd.m.custom_request(
            here,
            "textDocument/switchSourceHeader",
            {"uri": here},
            owned=("clangd",),  # the pack's own server (what ctx.lsp passes)
            text_document=False,
        )
        server, answer, _uri = fut.result(TIMEOUT)
        assert server == "clangd"
        assert isinstance(answer, str) and uri_key(answer) == uri_key(there)


def test_a_c_file_is_announced_and_parsed_as_c(clangd: Clangd) -> None:
    from untitled3000.services.lsp.events import DiagnosticsEvent
    from untitled3000.services.lsp.servers import wire_language_id

    f = clangd.root / "src" / "util.c"  # compiled with "clang -std=c11"
    text = "int twice(int class) {\n    return class * 2;\n}\n"  # C, not C++
    f.write_text(text, encoding="utf-8")
    uri = clangd.uri("src/util.c")
    assert wire_language_id("cpp", uri) == "c"  # the pack's lsp_ids
    clangd.m.open(uri, "cpp", text)
    ev = clangd.rec.wait(DiagnosticsEvent, lambda e: e.uri == uri)
    assert ev.diagnostics == []  # "class" is a valid identifier in C
    clangd.m.close(uri)


# == lldb-dap ================================================================================
APP = """\
#include <cstdio>
#include <cstdlib>

struct Point {
    int x;
    int y;
};

static int scale(int v, int k) {
    int r = v * k;
    return r;
}

int main(int argc, char** argv) {
    Point p{3, 4};
    int total = 0;
    for (int i = 0; i < 5; ++i) {
        total += scale(i, p.x);
    }
    const char* gone = std::getenv("U3K_CPP_GONE");
    std::printf("total=%d argc=%d gone=%s\\n", total, argc, gone ? gone : "<unset>");
    return total == 30 ? 7 : 1;
}
"""
LINE_SCALE_BODY = 9  # int r = v * k;  (0-based)
LINE_LOOP_BODY = 17  # total += scale(i, p.x);

WAITER = """\
#include <chrono>
#include <cstdio>
#include <thread>

int main() {
    volatile long counter = 0;
    for (int i = 0; i < 1200; ++i) {
        counter = counter + 1;
        std::this_thread::sleep_for(std::chrono::milliseconds(50));
    }
    std::printf("done %ld\\n", counter);
    return 0;
}
"""
LINE_WAITER_BODY = 7  # counter = counter + 1;


def _debugging_allowed() -> None:
    if sys.platform != "darwin":
        return
    try:
        out = subprocess.run(
            ["/usr/sbin/DevToolsSecurity", "-status"], capture_output=True, text=True, timeout=10
        )
    except (OSError, subprocess.SubprocessError):
        return
    if "disabled" in (out.stdout + out.stderr).lower():
        pytest.skip("macOS Developer Mode is off: lldb-dap may not control a process")


@pytest.fixture(scope="module")
def programs(pack: tuple[Any, Any], tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, str]:
    """The test programs built with ``clang++ -g -O0`` and the folder with the Python DLL
    lldb-dap needs ("" when it finds it itself)."""
    _hooks, toolchain = pack
    clang, lldb_dap = _find(toolchain, "clang++"), _find(toolchain, "lldb-dap")
    if clang is None or lldb_dap is None:
        pytest.skip("clang++ / lldb-dap not installed")
    python_dir = ""
    dll = toolchain.python_dll_needed(Path(lldb_dap).parent) if IS_WINDOWS else None
    if dll is not None and toolchain.find_dll_dir(dll)[0] is None:
        extra = os.environ.get("U3K_TEST_LLDB_PYTHON_DIR")
        if not extra or not (Path(extra) / dll).is_file():
            pytest.skip(f"lldb-dap needs {dll} (set U3K_TEST_LLDB_PYTHON_DIR)")
        python_dir = extra
    root = tmp_path_factory.mktemp("cppdbg")
    for name, text in (("app.cpp", APP), ("waiter.cpp", WAITER)):
        (root / name).write_text(text, encoding="utf-8")
        r = subprocess.run(
            [clang, "-g", "-O0", name, "-o", Path(name).stem + EXE],
            cwd=root,
            capture_output=True,
            text=True,
            timeout=120,
        )
        if r.returncode != 0:
            pytest.skip(f"clang++ cannot build a test program: {r.stderr[-500:]}")
    return root, python_dir


@pytest.fixture
def debug(pack: tuple[Any, Any], programs: tuple[Path, str]) -> Iterator[tuple[Any, Recorder]]:
    """A DebugManager of the programs' folder, the pack's settings set as the host would."""
    from untitled3000.core.async_bridge import AsyncRuntime
    from untitled3000.core.pack_hooks import HOOKS
    from untitled3000.services.dap.config import DebugSettings
    from untitled3000.services.dap.manager import DebugManager

    root, python_dir = programs
    HOOKS.set_settings("cpp", {"debug.lldb_python_dir": python_dir})
    rt = AsyncRuntime("lldb-pack").start()
    rec = Recorder()
    settings = DebugSettings(adapter_timeout_s=TIMEOUT, request_timeout_s=TIMEOUT)
    m = DebugManager(rt, rec, settings=settings, root=root)
    yield m, rec
    m.shutdown().result(15)
    rt.shutdown()


def _config(raw: dict[str, Any]) -> Any:
    from untitled3000.core.launch import config_from_json
    from untitled3000.services.dap.adapters import known_types

    return config_from_json({"type": "lldb-dap", **raw}, known_types=known_types())


def _start(
    m: Any, root: Path, cfg: Any, breakpoints: tuple[tuple[str, int], ...] = (), **inputs: str
) -> int:
    from untitled3000.core.breakpoints import BreakpointStore
    from untitled3000.core.launch import LaunchVariables

    store = BreakpointStore()
    for path, line in breakpoints:
        store.add(path, line)
    m.set_all_breakpoints(store.snapshot())
    return m.start(cfg, LaunchVariables(str(root), None, inputs=inputs)).result(TIMEOUT)


def _output(rec: Recorder, sid: int) -> str:
    from untitled3000.services.dap.events import OutputEvent

    return "".join(e.output for e in rec.of(OutputEvent) if e.session_id == sid)


def test_breakpoint_variables_step_and_exit_code(
    debug: tuple[Any, Recorder], programs: tuple[Path, str]
) -> None:
    from untitled3000.services.dap.events import (
        ExitedEvent,
        SessionStateEvent,
        StoppedEvent,
    )

    _debugging_allowed()
    m, rec = debug
    root, _ = programs
    src = str(root / "app.cpp")
    cfg = _config({"name": "app", "program": "app", "args": ["one", "two"]})  # relative + .exe
    sid = _start(m, root, cfg, ((src, LINE_SCALE_BODY),))
    stopped = rec.wait(StoppedEvent)
    assert stopped.reason == "breakpoint"
    page = m.stack_trace().result(TIMEOUT)
    top, caller = page.frames[0], page.frames[1]
    assert "scale" in top.name and top.line == LINE_SCALE_BODY
    assert "main" in caller.name and caller.line == LINE_LOOP_BODY
    scopes = m.scopes(top.id).result(TIMEOUT)
    local = next(s for s in scopes if s.presentation_hint == "locals" or s.name == "Locals")
    variables = {v.name: v for v in m.variables(local.variables_reference).result(TIMEOUT)}
    assert variables["v"].value == "0" and variables["k"].value == "3"
    m.next().result(TIMEOUT)
    assert rec.wait(StoppedEvent, lambda e: e.reason == "step").reason == "step"
    assert m.stack_trace(levels=1).result(TIMEOUT).frames[0].line == LINE_SCALE_BODY + 1
    m.set_breakpoints(src, [])
    m.continue_().result(TIMEOUT)
    assert rec.wait(ExitedEvent).exit_code == 7
    rec.wait(SessionStateEvent, lambda e: e.state == "terminated")
    assert "total=30 argc=3" in _output(rec, sid)


def test_env_null_removes_a_variable(
    debug: tuple[Any, Recorder], programs: tuple[Path, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    from untitled3000.services.dap.events import SessionStateEvent

    m, rec = debug
    root, _ = programs
    monkeypatch.setenv("U3K_CPP_GONE", "still-here")  # the editor's environment has it
    cfg = _config({"name": "env", "program": "app", "env": {"U3K_CPP_GONE": None}})
    sid = _start(m, root, cfg)
    rec.wait(SessionStateEvent, lambda e: e.state == "terminated")
    out = _output(rec, sid)
    assert "gone=<unset>" in out and "still-here" not in out
    # without the null the program sees it: the debuggee inherits the adapter's environment
    sid = _start(m, root, _config({"name": "env2", "program": "app"}))
    rec.wait(SessionStateEvent, lambda e: e.state == "terminated" and e.session_id == sid)
    assert "gone=still-here" in _output(rec, sid)


def test_stop_on_entry_and_terminate(
    debug: tuple[Any, Recorder], programs: tuple[Path, str]
) -> None:
    from untitled3000.services.dap.events import SessionStateEvent, StoppedEvent

    _debugging_allowed()
    m, rec = debug
    root, _ = programs
    _start(m, root, _config({"name": "entry", "program": "waiter", "stopOnEntry": True}))
    stopped = rec.wait(StoppedEvent)
    assert stopped.reason in ("entry", "exception", "breakpoint", "signal")
    info = m.active_session()
    assert info is not None and info.debuggee_pid
    pid = info.debuggee_pid
    m.terminate().result(TIMEOUT)
    rec.wait(SessionStateEvent, lambda e: e.state == "terminated")
    wait_until(lambda: not _alive(pid), 10)


def _alive(pid: int) -> bool:
    if IS_WINDOWS:
        out = subprocess.run(
            ["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True
        ).stdout
        return str(pid) in out
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def test_attach_by_pid_then_detach(debug: tuple[Any, Recorder], programs: tuple[Path, str]) -> None:
    from untitled3000.services.dap.events import SessionStateEvent, StoppedEvent

    _debugging_allowed()
    m, rec = debug
    root, _ = programs
    proc = subprocess.Popen([str(root / ("waiter" + EXE))], stdout=subprocess.DEVNULL)
    try:
        time.sleep(0.3)
        cfg = _config({"name": "attach", "request": "attach", "pid": "${input:pid}"})
        bp = ((str(root / "waiter.cpp"), LINE_WAITER_BODY),)
        _start(m, root, cfg, bp, pid=str(proc.pid))
        stopped = rec.wait(StoppedEvent, lambda e: e.reason == "breakpoint")
        assert stopped.hit_breakpoint_ids
        assert m.stack_trace(levels=1).result(TIMEOUT).frames[0].line == LINE_WAITER_BODY
        m.terminate().result(TIMEOUT)  # attach: disconnect, the program keeps running
        rec.wait(SessionStateEvent, lambda e: e.state == "terminated")
        time.sleep(0.3)
        assert proc.poll() is None
    finally:
        proc.kill()
        proc.wait(10)


def test_a_missing_program_is_a_readable_error(
    debug: tuple[Any, Recorder], programs: tuple[Path, str]
) -> None:
    from untitled3000.core.launch import LaunchError

    m, _rec = debug
    root, _ = programs
    with pytest.raises(LaunchError, match="program not found"):
        _start(m, root, _config({"name": "x", "program": "nope"}))
