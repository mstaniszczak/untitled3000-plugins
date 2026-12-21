"""The cpp pack passes the editor's install checks; its hooks exist; the docs cover its
commands and settings; the language and settings keep the ids and keys of editor 0.9."""

from __future__ import annotations

import importlib
import json
import re
from importlib.metadata import version
from pathlib import Path

from untitled3000.core.plugin_imports import scan_plugin
from untitled3000.core.plugin_manifest import validate_plugin_dir

FOLDER = Path(__file__).resolve().parents[2] / "cpp"


def _data() -> dict:
    return json.loads((FOLDER / "plugin.json").read_text(encoding="utf-8"))


def test_editor_accepts_the_plugin_folder() -> None:
    m = validate_plugin_dir(FOLDER, editor_version=version("untitled3000"), expected_name="cpp")
    assert m.warnings == () and m.min_editor_version == "0.10.0"
    assert [str(f) for f in scan_plugin(FOLDER)] == []


def test_every_hook_exists() -> None:
    c = _data()["contributes"]
    refs = [h for s in c["lsp_servers"] + c["debuggers"] for h in s.get("hooks", {}).values()]
    assert sorted(refs) == sorted(
        ["hooks:server_start", "hooks:lldb_start", "hooks:gdb_start", "hooks:templates"]
    )
    for ref in refs:
        module, func = ref.split(":")
        assert callable(getattr(importlib.import_module(f"cpp.{module}"), func)), ref


def test_ids_and_keys_of_editor_0_9_keep_working() -> None:
    c = _data()["contributes"]
    (lang,) = c["languages"]
    assert lang["id"] == "cpp" and lang["lsp_ids"] == {"c": "c"}
    assert set(lang["extensions"]) == {"c", "cc", "cpp", "cxx", "h", "hh", "hpp", "hxx", "ino"}
    assert [s["name"] for s in c["lsp_servers"]] == ["clangd"]
    assert c["lsp_servers"][0]["trusted_only"] is False  # it ran in untrusted folders too
    assert [d["type"] for d in c["debuggers"]] == ["lldb-dap", "gdb"]
    aliases = {a: k for k, s in c["settings"].items() for a in s.get("aliases", [])}
    old = [f"lsp.clangd.{k}" for k in (
        "path", "compile_commands_dir", "query_driver", "background_index",
        "header_insertion", "clang_tidy", "fallback_flags", "args",
    )] + ["debug.lldb_dap_path", "debug.lldb_python_dir", "debug.gdb_path"]  # fmt: skip
    assert sorted(aliases) == sorted(old)
    machine = {k for k, s in c["settings"].items() if s.get("scope") == "machine"}
    assert machine == {
        "clangd.path", "clangd.args", "clangd.query_driver",
        "debug.lldb_dap_path", "debug.lldb_python_dir", "debug.gdb_path",
    }  # fmt: skip
    (fmt,) = c["formatters"]  # new in 0.10 (Format: Format File); clangd formats too
    assert fmt["name"] == "clang-format" and fmt["languages"] == ["cpp"]
    assert fmt["on_save"] is False and "trusted_only" not in fmt  # untrusted: clangd only
    (cmd,) = c["commands"]
    assert cmd["id"] == "cpp.switch_header_source"
    assert cmd["aliases"] == ["lsp.switch_header_source"]
    assert c["keymap"] == [
        {"keys": ["alt+o"], "command": "cpp.switch_header_source", "when": "editor_focus"}
    ]


def test_the_starter_file_has_the_commented_examples() -> None:
    text = (FOLDER / "starter.jsonc").read_text(encoding="utf-8")
    assert "${value:program}" in text and '"type": "gdb"' in text and "ESP32" in text


def test_docs_and_version() -> None:
    data = _data()
    changelog = (FOLDER / "CHANGELOG.md").read_text(encoding="utf-8")
    assert "## [Unreleased]" in changelog
    readme = (FOLDER / "README.md").read_text(encoding="utf-8")
    for cmd in data["contributes"]["commands"]:
        assert cmd["title"] in readme and f"`{cmd['id']}`" in readme
    for key, spec in data["contributes"]["settings"].items():
        assert f"`cpp.{key}`" in readme, key
        for alias in spec.get("aliases", []):
            assert f"`{alias}`" in readme, alias
    assert re.fullmatch(r"\d+\.\d+\.\d+", data["version"])
