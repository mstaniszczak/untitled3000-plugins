"""The plugin folder passes the editor's install checks; the docs cover commands and settings."""

from __future__ import annotations

import json
from importlib.metadata import version
from pathlib import Path

from untitled3000.core.plugin_imports import scan_plugin
from untitled3000.core.plugin_manifest import validate_plugin_dir

FOLDER = Path(__file__).resolve().parents[2] / "c64_asm"


def test_editor_accepts_the_plugin_folder() -> None:
    editor = version("untitled3000")
    m = validate_plugin_dir(FOLDER, editor_version=editor, expected_name="c64_asm")
    assert m.warnings == () and m.activates_on_startup()
    assert m.min_editor_version == "0.11.0" and m.api_major == 2
    assert [str(f) for f in scan_plugin(FOLDER)] == []


def test_docs_and_version() -> None:
    data = json.loads((FOLDER / "plugin.json").read_text(encoding="utf-8"))
    changelog = (FOLDER / "CHANGELOG.md").read_text(encoding="utf-8")
    assert "## [Unreleased]" in changelog  # released versions get dated sections below it
    readme = (FOLDER / "README.md").read_text(encoding="utf-8")
    for cmd in data["contributes"]["commands"]:
        assert cmd["title"] in readme and f"`{cmd['id']}`" in readme
    for key in data["contributes"]["settings"]:
        assert f"`c64_asm.{key}`" in readme


def test_program_settings_are_machine_scoped() -> None:
    """Editor 0.6.0 holds "scope": "machine" settings back from an untrusted project.json;
    the plugin reads them from the user settings as well (older editors)."""
    from c64_asm.main import PROGRAM_KEYS

    settings = json.loads((FOLDER / "plugin.json").read_text(encoding="utf-8"))["contributes"][
        "settings"
    ]
    machine = {k for k, v in settings.items() if v.get("scope") == "machine"}
    assert machine == PROGRAM_KEYS
