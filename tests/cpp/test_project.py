"""The pack's project helpers (cpp/project.py): compile_commands.json discovery, header ↔
source, the program a project builds; and the debugger's project markers (plugin.json)."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from untitled3000.core.launch import has_marker

from cpp.project import (
    clangd_finds_itself,
    counterpart_candidates,
    find_compile_commands_dir,
    find_counterpart,
    guess_program,
    is_header,
    is_source,
)

MANIFEST = Path(__file__).resolve().parents[2] / "cpp" / "plugin.json"


def is_cpp_project(root: Path) -> bool:
    """The lldb-dap debugger's project_markers, as the editor checks them."""
    data = json.loads(MANIFEST.read_text(encoding="utf-8"))
    lldb = next(d for d in data["contributes"]["debuggers"] if d["type"] == "lldb-dap")
    return has_marker(root, lldb["project_markers"])


IS_WINDOWS = sys.platform == "win32"


def _db(folder: Path, mtime: float | None = None) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    f = folder / "compile_commands.json"
    f.write_text("[]", encoding="utf-8")
    if mtime is not None:
        os.utime(f, (mtime, mtime))
    return folder


def test_compile_commands_where_clangd_looks_itself(tmp_path: Path) -> None:
    assert find_compile_commands_dir(tmp_path) is None
    assert not clangd_finds_itself(tmp_path)
    _db(tmp_path / "out" / "build" / "x64-Debug")
    _db(tmp_path / "build")  # clangd's own search covers <root>/build
    assert clangd_finds_itself(tmp_path)
    assert find_compile_commands_dir(tmp_path) is None


def test_compile_commands_in_build_trees_newest_wins(tmp_path: Path) -> None:
    vs = _db(tmp_path / "out" / "build" / "x64-Debug", mtime=1000)
    assert find_compile_commands_dir(tmp_path) == vs
    clion = _db(tmp_path / "cmake-build-debug", mtime=3000)
    preset = _db(tmp_path / "build" / "debug", mtime=2000)
    assert find_compile_commands_dir(tmp_path) == clion
    os.utime(preset / "compile_commands.json", (4000, 4000))
    assert find_compile_commands_dir(tmp_path) == preset
    meson = _db(tmp_path / "builddir", mtime=5000)
    assert find_compile_commands_dir(tmp_path) == meson


def test_compile_flags_txt_is_found_by_clangd(tmp_path: Path) -> None:
    _db(tmp_path / "build" / "debug")
    (tmp_path / "compile_flags.txt").write_text("-std=c++20\n", encoding="utf-8")
    assert find_compile_commands_dir(tmp_path) is None


def test_counterpart_candidates(tmp_path: Path) -> None:
    src = tmp_path / "src" / "geometry.cpp"
    cands = counterpart_candidates(src)
    assert cands[0] == tmp_path / "src" / "geometry.h"
    assert tmp_path / "include" / "geometry.hpp" in cands
    assert cands.index(tmp_path / "src" / "geometry.hpp") < cands.index(
        tmp_path / "include" / "geometry.h"
    )
    header = tmp_path / "include" / "geometry.h"
    assert counterpart_candidates(header)[0] == tmp_path / "include" / "geometry.c"
    assert tmp_path / "src" / "geometry.cpp" in counterpart_candidates(header)
    assert counterpart_candidates(tmp_path / "notes.md") == []
    assert is_header("a.HPP") and is_source("a.cc") and not is_header("a.cc")


def test_find_counterpart(tmp_path: Path) -> None:
    (tmp_path / "src").mkdir()
    (tmp_path / "include").mkdir()
    cpp = tmp_path / "src" / "geometry.cpp"
    h = tmp_path / "include" / "geometry.h"
    cpp.write_text("", encoding="utf-8")
    assert find_counterpart(cpp) is None
    h.write_text("", encoding="utf-8")
    assert find_counterpart(cpp) == h
    assert find_counterpart(h) == cpp
    local = tmp_path / "src" / "geometry.hpp"
    local.write_text("", encoding="utf-8")
    assert find_counterpart(cpp) == local  # the same folder first


def test_is_cpp_project(tmp_path: Path) -> None:
    """The markers say what the editor's is_cpp_project said in 0.9."""
    assert not is_cpp_project(tmp_path)
    (tmp_path / "app.py").write_text("", encoding="utf-8")
    assert not is_cpp_project(tmp_path)
    (tmp_path / "main").mkdir()
    (tmp_path / "main" / "app_main.c").write_text("", encoding="utf-8")  # ESP-IDF layout
    assert is_cpp_project(tmp_path)
    other = tmp_path / "other"
    other.mkdir()
    (other / "CMakeLists.txt").write_text("", encoding="utf-8")
    assert is_cpp_project(other)
    for name in ("meson.build", ".clangd", "compile_flags.txt", "src/x.cc", "a.ino", "b.cu"):
        one = tmp_path / name.replace("/", "_").replace(".", "_")
        (one / name).parent.mkdir(parents=True, exist_ok=True)
        (one / name).write_text("", encoding="utf-8")
        assert is_cpp_project(one), name
    db = tmp_path / "db"
    (db / "build").mkdir(parents=True)
    (db / "build" / "compile_commands.json").write_text("[]", encoding="utf-8")
    assert is_cpp_project(db)
    objc = tmp_path / "objc"
    objc.mkdir()
    (objc / "a.m").write_text("", encoding="utf-8")  # Objective-C alone is not C / C++
    assert not is_cpp_project(objc)


def _program(folder: Path, name: str, mtime: float) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    p = folder / (name + (".exe" if IS_WINDOWS else ""))
    p.write_bytes(b"")
    if not IS_WINDOWS:
        p.chmod(0o755)
    os.utime(p, (mtime, mtime))
    return p


def test_guess_program(tmp_path: Path) -> None:
    exe = ".exe" if IS_WINDOWS else ""
    assert guess_program(tmp_path) == f"build/{tmp_path.name}{exe}"
    _program(tmp_path / "build", "old", 1000)
    assert guess_program(tmp_path) == f"build/old{exe}"
    _program(tmp_path / "build" / "Debug", "hello", 2000)  # multi-config generators
    assert guess_program(tmp_path) == f"build/Debug/hello{exe}"
    (tmp_path / "build" / "notes.txt").write_text("", encoding="utf-8")
    _program(tmp_path / "out" / "build" / "x64-Debug", "app", 3000)
    assert guess_program(tmp_path) == f"out/build/x64-Debug/app{exe}"
