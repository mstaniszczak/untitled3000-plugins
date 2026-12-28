"""The javascript pack passes the editor's install checks; its hooks exist."""

from __future__ import annotations

import importlib
import json
from importlib.metadata import version
from pathlib import Path

from untitled3000.core.plugin_imports import scan_plugin
from untitled3000.core.plugin_manifest import validate_plugin_dir

FOLDER = Path(__file__).resolve().parents[2] / "javascript"


def test_editor_accepts_the_plugin_folder() -> None:
    m = validate_plugin_dir(
        FOLDER, editor_version=version("untitled3000"), expected_name="javascript"
    )
    assert m.warnings == () and m.min_editor_version == "0.10.0"
    assert m.author == "bstaniszczak"  # the version is checked by tools/release_plugin.py
    assert [str(f) for f in scan_plugin(FOLDER)] == []
    # the editor's own javascript / typescript syntax and server are used, none is declared twice
    assert m.pack.languages == () and m.pack.lexers == () and m.pack.servers == ()
    assert [d.type for d in m.pack.debuggers] == ["node"]
    assert m.pack.debuggers[0].languages == ("javascript",)
    assert [f.name for f in m.pack.formatters] == ["prettier-javascript"]
    assert all(s.description for s in m.settings)


def test_every_setting_is_in_the_readme() -> None:
    data = json.loads((FOLDER / "plugin.json").read_text(encoding="utf-8"))
    readme = (FOLDER / "README.md").read_text(encoding="utf-8")
    settings = data["contributes"]["settings"]
    assert [k for k in settings if f"javascript.{k}" not in readme] == []
    machine = {k for k, s in settings.items() if s.get("scope") == "machine"}
    assert machine == {"debug.node_executable", "eslint.extra_args", "eslint.tool_path"}


def test_every_hook_exists() -> None:
    data = json.loads((FOLDER / "plugin.json").read_text(encoding="utf-8"))
    refs = [h for d in data["contributes"]["debuggers"] for h in d.get("hooks", {}).values()]
    assert refs == ["debug:adapter_start"]
    for ref in refs:
        module, func = ref.split(":")
        assert callable(getattr(importlib.import_module(f"javascript.{module}"), func)), ref


def test_the_starter_file_and_the_templates_are_valid_jsonc() -> None:
    from untitled3000.core.jsonc import loads

    text = (FOLDER / "starter.jsonc").read_text(encoding="utf-8")
    configs = loads("[" + text + "]")
    assert [c["request"] for c in configs] == ["launch", "attach", "launch", "attach"]
    assert all(c["type"] == "node" for c in configs)


def test_the_adapter_runs_without_the_editor_package() -> None:
    """``python -I node_bridge.py`` has no editor on its path: nothing of the adapter imports
    ``untitled3000`` or ``wx``."""
    for source in (FOLDER / "nodedebug").glob("*.py"):
        text = source.read_text(encoding="utf-8")
        assert "untitled3000" not in text.replace("untitled3000_", ""), source.name
        assert "import wx" not in text, source.name
