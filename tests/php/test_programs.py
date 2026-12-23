"""Finding and starting the servers' programs the way the editor does (its own
``resolve_command`` with the pack's manifest values): npm's ``.cmd`` shims, Composer's
``vendor/bin`` and trust. The Windows cases run on Windows only."""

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

FOLDER = Path(__file__).resolve().parents[2] / "php"
WINDOWS = sys.platform == "win32"
needs_windows = pytest.mark.skipif(not WINDOWS, reason="Windows batch files")


def _servers() -> dict:
    m = validate_plugin_dir(FOLDER, editor_version=version("untitled3000"), expected_name="php")
    return {s.name: s for s in m.pack.servers}


def _argv(name: str, os_key: str = "windows") -> tuple[str, ...]:
    paths = ToolPaths(node="node", python="python", plugin_dir=str(FOLDER))
    return substitute_tool(_servers()[name].command, os_key, paths)  # type: ignore[arg-type]


def _shim(folder: Path, name: str) -> Path:
    """A program of that name for this OS: a ``.cmd`` shim on Windows (as npm and Composer
    write them), an executable script elsewhere."""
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
        assert _argv("intelephense", os_key) == ("intelephense", "--stdio")
        assert _argv("phpactor", os_key) == ("phpactor", "language-server")
        assert _argv("twiggy", os_key) == ("twiggy-language-server", "--stdio")


def test_global_npm_shims_are_found_on_path(tmp_path: Path) -> None:
    npm = tmp_path / "Roaming Ünï" / "npm"  # %APPDATA%\npm, with a space and non-ASCII
    shims = {n: _shim(npm, n) for n in ("intelephense", "twiggy-language-server")}
    root = tmp_path / "proj"
    root.mkdir()
    for name, program in (("intelephense", "intelephense"), ("twiggy", "twiggy-language-server")):
        for trusted in (True, False):
            got = resolve_command(
                list(_argv(name)), root, search_path=str(npm), trusted=trusted,
                project_dirs=_servers()[name].command.project_dirs,
            )  # fmt: skip
            assert got is not None and Path(got[0]) == shims[program]
            assert got[1:] == list(_argv(name)[1:])


def test_a_project_copy_is_used_only_in_a_trusted_folder(tmp_path: Path) -> None:
    root = tmp_path / "proj"
    local = _shim(root / "node_modules" / ".bin", "intelephense")
    elsewhere = tmp_path / "global"
    glob = _shim(elsewhere, "intelephense")
    argv = list(_argv("intelephense"))
    trusted = resolve_command(argv, root, search_path=str(elsewhere), trusted=True)
    untrusted = resolve_command(argv, root, search_path=str(elsewhere), trusted=False)
    assert trusted is not None and Path(trusted[0]) == local
    assert untrusted is not None and Path(untrusted[0]) == glob


def test_phpactor_prefers_vendor_bin_in_a_trusted_folder_only(tmp_path: Path) -> None:
    root = tmp_path / "my shop" / "app"
    project = _shim(root / "vendor" / "bin", "phpactor")
    composer = tmp_path / "Composer" / "vendor" / "bin"
    glob = _shim(composer, "phpactor")
    command = _servers()["phpactor"].command
    argv = list(_argv("phpactor"))
    for trusted, want in ((True, project), (False, glob)):
        got = resolve_command(
            argv, root, search_path=str(composer), trusted=trusted,
            project_dirs=command.project_dirs,
        )  # fmt: skip
        assert got is not None and Path(got[0]) == want and got[1:] == ["language-server"]


def test_missing_programs_are_not_found(tmp_path: Path) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    for name in ("intelephense", "phpactor", "twiggy"):
        assert resolve_command(list(_argv(name)), tmp_path, search_path=str(empty)) is None


@needs_windows
def test_windows_finds_only_runnable_files_not_the_extensionless_script(tmp_path: Path) -> None:
    """Composer writes ``phpactor`` (a shell script) and ``phpactor.bat`` side by side:
    only the batch file can run on Windows."""
    bin_dir = tmp_path / "vendor" / "bin"
    bin_dir.mkdir(parents=True)
    (bin_dir / "phpactor").write_text("#!/usr/bin/env php\n", encoding="ascii")
    bat = bin_dir / "phpactor.bat"
    bat.write_text("@echo off\r\necho shim %*\r\n", encoding="ascii")
    got = resolve_command(
        list(_argv("phpactor")), tmp_path, trusted=True, project_dirs=("vendor/bin",)
    )
    assert got is not None and Path(got[0]) == bat


@needs_windows
@pytest.mark.parametrize("name", ["intelephense", "twiggy-language-server", "phpactor"])
def test_a_cmd_shim_really_starts_with_the_pack_arguments(tmp_path: Path, name: str) -> None:
    """The editor starts a ``.cmd`` shim through cmd.exe: found on PATH in a folder with a
    space and non-ASCII characters, run with the pack's own argument."""
    folder = tmp_path / "Użytkownik Ü" / "npm"
    shim = _shim(folder, name)
    server = {"twiggy-language-server": "twiggy"}.get(name, name)
    argv = list(_argv(server))
    found = resolve_command(argv, tmp_path, search_path=str(folder))
    assert found is not None and Path(found[0]) == shim

    async def run() -> str:
        proc = await process.spawn(found, env=dict(os.environ))
        assert proc.stdout is not None
        out = await asyncio.wait_for(proc.stdout.read(), 20)
        await proc.wait()
        return out.decode("utf-8", "replace")

    assert asyncio.run(run()).strip() == f"shim {argv[1]}"
