"""Finding and starting the CSS server's program the way the editor does (its own
``resolve_command`` with the pack's manifest values): npm's ``.cmd`` shim, the project's copy
in a trusted folder only, and no program found by the current folder."""

from __future__ import annotations

import asyncio
import os
import sys
from importlib.metadata import version
from pathlib import Path

import pytest
from untitled3000.core.language_packs import ToolPaths, substitute_tool
from untitled3000.core.plugin_manifest import validate_plugin_dir
from untitled3000.services import process
from untitled3000.services.lsp.servers import resolve_command

FOLDER = Path(__file__).resolve().parents[2] / "css"
WINDOWS = sys.platform == "win32"
needs_windows = pytest.mark.skipif(not WINDOWS, reason="Windows batch files")
NAME = "vscode-css-language-server"


def _server():
    m = validate_plugin_dir(FOLDER, editor_version=version("untitled3000"), expected_name="css")
    return m.pack.servers[0]


def _argv(os_key: str = "windows") -> list[str]:
    paths = ToolPaths(node="node", python="python", plugin_dir=str(FOLDER))
    return list(substitute_tool(_server().command, os_key, paths))  # type: ignore[arg-type]


def _shim(folder: Path, name: str = NAME) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    if WINDOWS:
        path = folder / f"{name}.cmd"
        path.write_text("@echo off\r\necho shim %*\r\n", encoding="ascii")
    else:
        path = folder / name
        path.write_text('#!/bin/sh\necho shim "$@"\n', encoding="ascii")
        path.chmod(0o755)
    return path


def test_argv_is_the_same_on_every_os() -> None:
    for os_key in ("windows", "macos", "linux"):
        assert _argv(os_key) == [NAME, "--stdio"]


def test_a_global_npm_shim_is_found_on_path(tmp_path: Path) -> None:
    npm = tmp_path / "Roaming Ünï" / "npm"  # %APPDATA%\npm, with a space and non-ASCII
    shim = _shim(npm)
    root = tmp_path / "proj"
    root.mkdir()
    for trusted in (True, False):
        got = resolve_command(_argv(), root, search_path=str(npm), trusted=trusted)
        assert got is not None and Path(got[0]) == shim and got[1:] == ["--stdio"]


def test_a_project_copy_is_used_only_in_a_trusted_folder(tmp_path: Path) -> None:
    root = tmp_path / "proj"
    local = _shim(root / "node_modules" / ".bin")
    elsewhere = tmp_path / "global"
    glob = _shim(elsewhere)
    trusted = resolve_command(_argv(), root, search_path=str(elsewhere), trusted=True)
    untrusted = resolve_command(_argv(), root, search_path=str(elsewhere), trusted=False)
    assert trusted is not None and Path(trusted[0]) == local
    assert untrusted is not None and Path(untrusted[0]) == glob


def test_a_program_in_the_project_folder_itself_is_never_found(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Windows looks in the current folder first (our shells set
    ``NoDefaultCurrentDirectoryInExePath=1``, which hides that): a planted program in an
    untrusted project must not be started."""
    monkeypatch.delenv("NoDefaultCurrentDirectoryInExePath", raising=False)
    root = tmp_path / "proj"
    planted = _shim(root)
    empty = tmp_path / "empty"
    empty.mkdir()
    monkeypatch.chdir(root)
    for trusted in (False, True):
        got = resolve_command(_argv(), root, search_path=str(empty), trusted=trusted)
        assert got is None or Path(got[0]) != planted


def test_a_missing_program_is_not_found(tmp_path: Path) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    assert resolve_command(_argv(), tmp_path, search_path=str(empty)) is None


@needs_windows
def test_a_cmd_shim_really_starts_with_the_pack_arguments(tmp_path: Path) -> None:
    folder = tmp_path / "Użytkownik Ü" / "npm"
    shim = _shim(folder)
    found = resolve_command(_argv(), tmp_path, search_path=str(folder))
    assert found is not None and Path(found[0]) == shim

    async def run() -> str:
        proc = await process.spawn(found, env=dict(os.environ))
        assert proc.stdout is not None
        out = await asyncio.wait_for(proc.stdout.read(), 20)
        await proc.wait()
        return out.decode("utf-8", "replace")

    assert asyncio.run(run()).strip() == "shim --stdio"
