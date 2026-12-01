"""The plugin folder passes the editor's install checks, imports only what it may, and the
docs cover the commands and settings."""

from __future__ import annotations

import ast
import json
import re
import sys
from importlib.metadata import version
from pathlib import Path

from untitled3000.core.plugin_imports import scan_plugin
from untitled3000.core.plugin_manifest import validate_plugin_dir

REPO = Path(__file__).resolve().parents[2]
FOLDER = REPO / "esp_pin_doctor"


def manifest() -> dict:
    return json.loads((FOLDER / "plugin.json").read_text(encoding="utf-8"))


def test_editor_accepts_the_plugin_folder() -> None:
    m = validate_plugin_dir(FOLDER, editor_version=version("untitled3000"),
                            expected_name="esp_pin_doctor")  # fmt: skip
    assert m.warnings == ()
    assert m.activates_on("on_syntax", "python")
    assert [(b.name, b.module, b.envs) for b in m.backends] == [
        ("flasher", "flasher.server", ("plugin",))
    ]
    assert [(p.id, p.entry, p.placement) for p in m.panes] == [
        ("pinout", "web/pinout.html", "right")
    ]
    assert m.min_editor_version == "0.5.0"


def test_imports() -> None:
    assert [str(f) for f in scan_plugin(FOLDER, skip=["flasher"])] == []
    for f in (FOLDER / "flasher").glob("*.py"):  # the backend: stdlib (pyserial lazily)
        tree = ast.parse(f.read_text(encoding="utf-8"), feature_version=(3, 10))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                assert node.module.split(".")[0] in sys.stdlib_module_names, node.module
            if isinstance(node, ast.Import):
                for a in node.names:
                    assert a.name.split(".")[0] in sys.stdlib_module_names, a.name


def test_docs_and_version() -> None:
    data = manifest()
    changelog = (FOLDER / "CHANGELOG.md").read_text(encoding="utf-8")
    assert "## [Unreleased]" in changelog and data["version"] == "0.1.0"
    assert not re.findall(r"^## \[\d", changelog, re.M)  # not released yet
    readme = (FOLDER / "README.md").read_text(encoding="utf-8")
    for cmd in data["contributes"]["commands"]:
        assert cmd["title"] in readme and f"`{cmd['id']}`" in readme
    for key in data["contributes"]["settings"]:
        assert f"`esp_pin_doctor.{key}`" in readme
