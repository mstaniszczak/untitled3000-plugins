"""The debug hooks (cpp/hooks.py lldb_start, gdb_start, templates): the adapter program,
the launch / attach arguments and the Python DLL of lldb-dap on Windows — what the editor's
own C / C++ debugging did until 0.9."""

from __future__ import annotations

import os
import sys
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import pytest
from untitled3000 import api

from cpp import hooks
from cpp.hooks import gdb_start, lldb_start, templates

IS_WINDOWS = sys.platform == "win32"
OS: api.OsName = "windows" if IS_WINDOWS else "linux"
PLUGIN_DIR = Path(__file__).resolve().parents[2] / "cpp"
LLDB_COMMAND = ("lldb-dap",)
GDB_COMMAND = ("gdb", "--interpreter=dap", "--quiet")


def _tool(folder: Path, name: str) -> str:
    folder.mkdir(parents=True, exist_ok=True)
    p = folder / (name + (".exe" if IS_WINDOWS else ""))
    p.write_bytes(b"")
    if not IS_WINDOWS:
        p.chmod(0o755)
    return str(p)


def _program(tmp_path: Path) -> Path:
    prog = tmp_path / "build" / ("app.exe" if IS_WINDOWS else "app")
    prog.parent.mkdir(parents=True, exist_ok=True)
    prog.write_bytes(b"")
    prog.chmod(0o755)  # POSIX: only an executable file is a program
    return prog


def _finder(found: Mapping[str, str]) -> Callable[..., str | None]:
    """The editor's lookup, faked: ``found`` by name; ``extra_dirs`` searched for real."""

    def find(*names: str, extra_dirs: Any = ()) -> str | None:
        for n in names:
            if n in found:
                return found[n]
        for d in extra_dirs:
            for n in names:
                p = Path(d) / (n + (".exe" if IS_WINDOWS else ""))
                if p.is_file():
                    return str(p)
        return None

    return find


def _start(
    arguments: Mapping[str, Any],
    *,
    type_: str = "lldb-dap",
    root: Path | None = None,
    settings: Mapping[str, Any] | None = None,
    found: Mapping[str, str] | None = None,
    stop_on_entry: bool = False,
    file: str | None = None,
    os_name: api.OsName = OS,
) -> api.AdapterStart:
    request = arguments.get("request", "launch")
    return api.AdapterStart(
        type=type_,
        label="C/C++ (lldb-dap)" if type_ == "lldb-dap" else "C/C++ (gdb)",
        plugin="cpp",
        request=request,
        arguments={"name": "x", "type": type_, "request": request, **arguments},
        command=LLDB_COMMAND if type_ == "lldb-dap" else GDB_COMMAND,
        transport="stdio",
        port=None,
        root=root,
        trusted=True,
        stop_on_entry=stop_on_entry,
        pack_settings={f"debug.{k}": v for k, v in (settings or {}).items()},
        plugin_dir=PLUGIN_DIR,
        os=os_name,
        file=file,
        find_program=_finder(found or {}),
    )


@pytest.fixture(autouse=True)
def no_python_dll(monkeypatch: pytest.MonkeyPatch) -> None:
    """The fake lldb-dap needs no Python DLL (a real LLVM on Windows does: tested below)."""
    monkeypatch.setattr(hooks.toolchain, "python_dll_needed", lambda _d: None)
    monkeypatch.setattr(hooks.toolchain, "llvm_bin_dirs", lambda: [])


def test_lldb_dap_launch_arguments(tmp_path: Path) -> None:
    exe = _tool(tmp_path / "llvm", "lldb-dap")
    prog = _program(tmp_path)
    out = lldb_start(
        _start(
            {
                "program": str(prog.with_suffix("")) if IS_WINDOWS else str(prog),  # + .exe
                "args": ["a b", "c"],
                "cwd": str(tmp_path),
                "env": {"APP_MODE": "test", "U3K_REMOVE_ME": None},
                "initCommands": ["version"],
                "debuggerPath": exe,
            },
            root=tmp_path,
        )
    )
    assert out is not None
    assert list(out.command) == [exe]
    assert dict(out.env) == {"U3K_REMOVE_ME": None}  # removed from the adapter's environment
    a = out.arguments
    assert a["program"] == str(prog)
    assert a["args"] == ["a b", "c"] and a["cwd"] == str(tmp_path)
    assert a["env"] == {"APP_MODE": "test"}
    assert a["stopOnEntry"] is False and a["initCommands"] == ["version"]
    assert "debuggerPath" not in a
    stop = lldb_start(
        _start({"program": str(prog)}, settings={"lldb_dap_path": exe}, stop_on_entry=True)
    )
    assert stop is not None and stop.arguments["stopOnEntry"] is True
    mine = lldb_start(_start({"program": str(prog), "stopOnEntry": False, "debuggerPath": exe}))
    assert mine is not None and mine.arguments["stopOnEntry"] is False


def test_relative_paths_start_at_the_project_or_the_active_file(tmp_path: Path) -> None:
    exe = _tool(tmp_path / "llvm", "lldb-dap")
    prog = _program(tmp_path)
    rel = "build/app" if not IS_WINDOWS else "build/app.exe"
    out = lldb_start(_start({"program": rel, "debuggerPath": exe}, root=tmp_path))
    assert out is not None
    assert out.arguments["program"] == str(prog) and out.arguments["cwd"] == str(tmp_path)
    sub = lldb_start(_start({"program": "app", "cwd": "build", "debuggerPath": exe}, root=tmp_path))
    assert sub is not None and sub.arguments["cwd"] == str(tmp_path / "build")
    assert sub.arguments["program"] == str(prog)  # relative to cwd, .exe added on Windows
    # without a project: the active file's folder
    no_project = lldb_start(
        _start({"program": rel, "debuggerPath": exe}, file=str(tmp_path / "main.cpp"))
    )
    assert no_project is not None and no_project.arguments["program"] == str(prog)
    assert no_project.arguments["cwd"] == str(tmp_path)
    with pytest.raises(api.HookError, match="relative and there is no project"):
        lldb_start(_start({"program": rel, "debuggerPath": exe}))


def test_lldb_dap_is_found_in_the_llvm_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    exe = _tool(tmp_path / "LLVM" / "bin", "lldb-dap")
    monkeypatch.setattr(hooks.toolchain, "llvm_bin_dirs", lambda: [tmp_path / "LLVM" / "bin"])
    prog = str(_program(tmp_path))
    out = lldb_start(_start({"program": prog}))
    assert out is not None and Path(out.command[0]) == Path(exe)
    old = lldb_start(_start({"program": prog}, found={"lldb-vscode": "/llvm17/lldb-vscode"}))
    assert old is not None and out.command[0] != old.command[0]  # LLVM 17 and older
    assert old.command[0] == "/llvm17/lldb-vscode"
    monkeypatch.setattr(hooks.toolchain, "llvm_bin_dirs", lambda: [])
    with pytest.raises(api.HookError, match="lldb-dap not found: install LLVM"):
        lldb_start(_start({"program": prog}))
    with pytest.raises(api.HookError, match=r"cpp\.debug\.lldb_dap_path"):
        lldb_start(_start({"program": prog}, settings={"lldb_dap_path": str(tmp_path / "no")}))


def test_launch_errors(tmp_path: Path) -> None:
    settings = {"lldb_dap_path": _tool(tmp_path / "llvm", "lldb-dap")}
    with pytest.raises(api.HookError, match="program not found"):
        lldb_start(_start({"program": str(tmp_path / "x")}, settings=settings))
    with pytest.raises(api.HookError, match='needs "program"'):
        lldb_start(_start({"module": "m"}, settings=settings))
    prog = str(_program(tmp_path))
    for bad, message in (
        ({"args": "-v"}, '"args" must be a list'),
        ({"args": [1]}, '"args" must be a list of strings'),
        ({"env": {"A": 1}}, '"env" must be an object'),
        ({"stopOnEntry": "yes"}, '"stopOnEntry" must be true or false'),
        ({"debuggerPath": 3}, '"debuggerPath" must be a string'),
        ({"cwd": 3}, '"cwd" must be a string'),
    ):
        with pytest.raises(api.HookError, match=message):
            lldb_start(_start({"program": prog, **bad}, settings=settings))
    with pytest.raises(api.HookError, match="process id"):
        lldb_start(_start({"request": "attach", "pid": "x1"}, settings=settings))
    with pytest.raises(api.HookError, match='needs "pid"'):
        lldb_start(_start({"request": "attach"}, settings=settings))


def test_lldb_dap_attach_arguments(tmp_path: Path) -> None:
    settings = {"lldb_dap_path": _tool(tmp_path / "llvm", "lldb-dap")}
    out = lldb_start(_start({"request": "attach", "pid": " 4242 "}, settings=settings))
    assert out is not None
    assert out.arguments["pid"] == 4242 and out.arguments["type"] == "lldb-dap"
    by_id = lldb_start(_start({"request": "attach", "processId": 7}, settings=settings))
    assert by_id is not None and by_id.arguments["pid"] == 7
    assert "processId" not in by_id.arguments
    wait = lldb_start(
        _start(
            {"request": "attach", "program": "app", "waitFor": True},
            settings=settings,
            root=tmp_path,
        )
    )
    assert wait is not None
    args = wait.arguments
    assert args["waitFor"] is True and args["program"] == str(tmp_path / "app")
    assert "pid" not in args
    gone = lldb_start(
        _start(
            {"request": "attach", "pid": 1, "env": {"X": None, "Y": "1"}, "cwd": "c"},
            settings=settings,
        )
    )
    assert gone is not None and dict(gone.env) == {"X": None}
    assert "env" not in gone.arguments and "cwd" not in gone.arguments
    # a relative "program" starts at "cwd" (itself relative to the project), as in 0.9
    sub = lldb_start(
        _start(
            {"request": "attach", "program": "app", "cwd": "build", "waitFor": True},
            settings=settings,
            root=tmp_path,
        )
    )
    assert sub is not None and sub.arguments["program"] == str(tmp_path / "build" / "app")
    assert "cwd" not in sub.arguments


def test_a_launch_never_passes_a_pid(tmp_path: Path) -> None:
    exe = _tool(tmp_path / "llvm", "lldb-dap")
    prog = _program(tmp_path)
    out = lldb_start(_start({"program": str(prog), "pid": 3, "processId": 4, "debuggerPath": exe}))
    assert out is not None
    assert "pid" not in out.arguments and "processId" not in out.arguments


def test_gdb(tmp_path: Path) -> None:
    gdb = _tool(tmp_path / "esp", "xtensa-esp32-elf-gdb")
    prog = str(_program(tmp_path))
    out = gdb_start(
        _start(
            {"program": prog, "args": ["-x"], "debuggerPath": gdb,
             "stopAtBeginningOfMainSubprogram": True},
            type_="gdb",
        )
    )  # fmt: skip
    assert out is not None
    assert list(out.command) == [gdb, "--interpreter=dap", "--quiet"]
    assert out.arguments["program"] == prog and out.arguments["args"] == ["-x"]
    assert out.arguments["stopAtBeginningOfMainSubprogram"] is True
    assert "debuggerPath" not in out.arguments
    remote = gdb_start(
        _start(
            {"request": "attach", "program": prog, "target": "localhost:3333"},
            type_="gdb",
            settings={"gdb_path": gdb},
        )
    )
    assert remote is not None
    assert dict(remote.arguments) == {
        "name": "x",
        "type": "gdb",
        "request": "attach",
        "program": prog,
        "target": "localhost:3333",
    }
    with pytest.raises(api.HookError, match='"pid" or "target"'):
        gdb_start(_start({"request": "attach"}, type_="gdb", settings={"gdb_path": gdb}))
    with pytest.raises(api.HookError, match="gdb not found: install GDB 14"):
        gdb_start(_start({"program": prog}, type_="gdb"))
    on_path = gdb_start(_start({"program": prog}, type_="gdb", found={"gdb": "/usr/bin/gdb"}))
    assert on_path is not None and on_path.command[0] == "/usr/bin/gdb"


def test_lldb_dap_python_dll_on_windows(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(hooks.toolchain, "python_dll_needed", lambda _d: "python310.dll")
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    monkeypatch.delenv("PYTHONHOME", raising=False)
    exe = _tool(tmp_path / "llvm", "lldb-dap")
    prog = str(_program(tmp_path))
    py = tmp_path / "Python310"
    py.mkdir()
    settings = {"lldb_dap_path": exe, "lldb_python_dir": str(py)}
    with pytest.raises(api.HookError, match=r"needs Python 3\.10.*cpp\.debug\.lldb_python_dir"):
        lldb_start(_start({"program": prog}, settings=settings, os_name="windows"))
    (py / "python310.dll").write_bytes(b"")
    out = lldb_start(_start({"program": prog}, settings=settings, os_name="windows"))
    assert out is not None
    path_key = next(k for k in out.env if k.upper() == "PATH")
    value = out.env[path_key]
    assert value is not None and value.split(os.pathsep)[0] == str(py)
    assert "PYTHONHOME" not in out.env
    (py / "Lib").mkdir()
    (py / "Lib" / "os.py").write_text("", encoding="utf-8")
    out = lldb_start(_start({"program": prog}, settings=settings, os_name="windows"))
    assert out is not None and out.env["PYTHONHOME"] == str(py)  # a full install: its stdlib
    assert any("python310.dll" in n for n in out.notes)
    # elsewhere no DLL is looked for
    linux = lldb_start(_start({"program": prog}, settings=settings, os_name="linux"))
    assert linux is not None and dict(linux.env) == {}


def _query(root: Path | None, file: str | None = None) -> api.TemplatesQuery:
    return api.TemplatesQuery(
        type="lldb-dap",
        plugin="cpp",
        root=root,
        language="cpp",
        trusted=True,
        inputs={"program": "", "pid": ""},
        pack_settings={},
        plugin_dir=PLUGIN_DIR,
        os=OS,
        file=file,
    )


def test_templates_offer_the_program_the_project_builds(tmp_path: Path) -> None:
    exe = ".exe" if IS_WINDOWS else ""
    out = templates(_query(tmp_path))
    assert out is not None and out.configurations is None  # the manifest's templates
    assert dict(out.inputs) == {"program": f"build/{tmp_path.name}{exe}"}
    assert dict(out.values) == {"program": f"build/{tmp_path.name}{exe}"}
    _program(tmp_path)
    out = templates(_query(tmp_path))
    assert out is not None and out.inputs["program"] == f"build/app{exe}"
    folder = tmp_path / "loose"
    folder.mkdir()
    loose = templates(_query(None, str(folder / "main.cpp")))
    assert loose is not None and loose.inputs["program"] == f"build/loose{exe}"
    assert templates(_query(None)) is None
