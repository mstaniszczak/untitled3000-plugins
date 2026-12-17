"""clangd's start hook (cpp/hooks.py server_start): the cpp.clangd.* settings as clangd's
flags, the compilation database, LLVM's folders — what the editor did for clangd until 0.9."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest
from untitled3000 import api

from cpp import hooks
from cpp.hooks import clangd_args, is_clangd, server_start, with_compile_commands_dir

PLUGIN_DIR = Path(__file__).resolve().parents[2] / "cpp"


def _start(
    root: Path,
    command: tuple[str, ...] = ("clangd",),
    settings: Mapping[str, Any] | None = None,
    *,
    init: Any = None,
    trusted: bool = True,
) -> api.ServerStart:
    return api.ServerStart(
        server="clangd",
        plugin="cpp",
        command=command,
        settings={},
        initialization_options=init,
        env={},
        root=root,
        single_file=False,
        trusted=trusted,
        pack_settings=dict(settings or {}),
        plugin_dir=PLUGIN_DIR,
        os="windows",
    )


def _settings(**kw: Any) -> dict[str, Any]:
    return {f"clangd.{k}": v for k, v in kw.items()}


def test_clangd_args_from_settings() -> None:
    assert clangd_args({}) == ["--background-index", "--header-insertion=never"]
    args = clangd_args(
        _settings(
            background_index=False,
            header_insertion="iwyu",
            clang_tidy=True,
            query_driver=["**/xtensa-esp32-elf-*", "C:/arm/bin/arm-none-eabi-g++.exe"],
            compile_commands_dir="build/debug",
            args=["--log=verbose", 3],
        )
    )
    assert args == [
        "--background-index=false",
        "--header-insertion=iwyu",
        "--clang-tidy",
        "--query-driver=**/xtensa-esp32-elf-*,C:/arm/bin/arm-none-eabi-g++.exe",
        "--compile-commands-dir=build/debug",
        "--log=verbose",
    ]
    assert "--query-driver=/x/gcc" in clangd_args(_settings(query_driver="/x/gcc"))


def test_the_default_settings_give_the_default_flags(tmp_path: Path) -> None:
    import json

    data = json.loads((PLUGIN_DIR / "plugin.json").read_text(encoding="utf-8"))
    defaults = {k: v["default"] for k, v in data["contributes"]["settings"].items()}
    out = server_start(_start(tmp_path, settings=defaults))
    assert out is not None
    assert list(out.command) == ["clangd", "--background-index", "--header-insertion=never"]
    assert out.initialization_options is None and list(out.notes) == []


def test_settings_change_the_command(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    llvm = tmp_path / "LLVM" / "bin"
    monkeypatch.setattr(hooks.toolchain, "llvm_bin_dirs", lambda: [llvm])
    out = server_start(
        _start(
            tmp_path,
            ("clangd", "--header-insertion=iwyu"),
            _settings(path="C:/LLVM/bin/clangd.exe", fallback_flags=["-std=c++20"], args=["-j=2"]),
        )
    )
    assert out is not None
    # the command's own flag (the user's lsp.servers.clangd.command) wins; path replaces it
    assert list(out.command) == [
        "C:/LLVM/bin/clangd.exe",
        "--header-insertion=iwyu",
        "--background-index",
        "-j=2",
    ]
    assert out.initialization_options == {"fallbackFlags": ["-std=c++20"]}
    assert list(out.search_dirs) == [llvm]  # LLVM's install folders, after PATH
    own = server_start(
        _start(tmp_path, init={"fallbackFlags": []}, settings=_settings(fallback_flags=["-x"]))
    )
    assert own is not None and own.initialization_options == {"fallbackFlags": []}
    assert server_start(_start(tmp_path, init=[1], settings=_settings(fallback_flags=["-x"])))


def test_a_command_that_is_not_clangd_is_left_alone(tmp_path: Path) -> None:
    assert server_start(_start(tmp_path, ("ccls",), _settings(path="x"))) is None
    assert is_clangd("/usr/bin/clangd-18") and is_clangd("C:/LLVM/bin/clangd.exe")
    assert not is_clangd("ccls")


def test_the_compilation_database_is_found(tmp_path: Path) -> None:
    argv = ["clangd", "--background-index"]
    assert with_compile_commands_dir(argv, tmp_path) == (argv, [])  # nothing to find
    tree = tmp_path / "out" / "build" / "x64-Debug"
    tree.mkdir(parents=True)
    (tree / "compile_commands.json").write_text("[]", encoding="utf-8")
    out, notes = with_compile_commands_dir(argv, tmp_path)
    assert out == [*argv, f"--compile-commands-dir={tree}"]
    assert notes == [f"compile_commands.json: {tree}"]
    rel = ["clangd", "--compile-commands-dir=build/rel"]
    assert with_compile_commands_dir(rel, tmp_path) == (
        ["clangd", f"--compile-commands-dir={tmp_path / 'build' / 'rel'}"],
        [],
    )
    # clangd finds <root>/build/compile_commands.json by itself: no flag
    (tmp_path / "build").mkdir()
    (tmp_path / "build" / "compile_commands.json").write_text("[]", encoding="utf-8")
    assert with_compile_commands_dir(argv, tmp_path) == (argv, [])


def test_the_hook_passes_the_database_and_a_configured_folder(tmp_path: Path) -> None:
    tree = tmp_path / "cmake-build-debug"
    tree.mkdir()
    (tree / "compile_commands.json").write_text("[]", encoding="utf-8")
    out = server_start(_start(tmp_path))
    assert out is not None and f"--compile-commands-dir={tree}" in out.command
    assert list(out.notes) == [f"compile_commands.json: {tree}"]
    out = server_start(_start(tmp_path, settings=_settings(compile_commands_dir="build/debug")))
    assert out is not None
    assert f"--compile-commands-dir={tmp_path / 'build' / 'debug'}" in out.command
    assert list(out.notes) == []


def test_an_untrusted_folder_gets_the_same_command(tmp_path: Path) -> None:
    """clangd runs in untrusted folders as before (trusted_only false): the hook only reads
    files; the program settings are machine settings (a project cannot set them there)."""
    trusted = server_start(_start(tmp_path))
    untrusted = server_start(_start(tmp_path, trusted=False))
    assert trusted is not None and untrusted is not None
    assert list(trusted.command) == list(untrusted.command)
