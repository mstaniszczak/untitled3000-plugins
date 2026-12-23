"""The plugin folder passes the editor's install checks, its manifest matches the code and
the README covers the commands and settings."""

from __future__ import annotations

import json
import re
from importlib.metadata import version
from pathlib import Path

from untitled3000.core.plugin_imports import scan_plugin
from untitled3000.core.plugin_manifest import validate_plugin_dir

from symfony_map import main as plugin

from .fakes_sf import SfContext, SfWindow

REPO = Path(__file__).resolve().parents[2]
FOLDER = REPO / "symfony_map"
EDITOR_VERSION = version("untitled3000")


def manifest_json() -> dict:
    return json.loads((FOLDER / "plugin.json").read_text(encoding="utf-8"))


def test_editor_accepts_the_plugin_folder() -> None:
    # the manifest names what only the editor's next release has (PHP / Twig syntaxes)
    editor = max(EDITOR_VERSION.split(".dev")[0], manifest_json()["min_editor_version"])
    m = validate_plugin_dir(FOLDER, editor_version=editor, expected_name="symfony_map")
    # "width" of the Routes pane is API 1.10.0 (editor 0.10.2): an older editor only warns
    # that it ignores the key - no other warning is allowed
    ignored = 'tree_views[0]: unknown key "width" ignored'
    allowed = (ignored,) if EDITOR_VERSION.split(".dev")[0] < "0.10.2" else ()
    assert set(m.warnings) <= set(allowed)
    assert m.tree_views[0].id == "routes"
    assert m.activates_on("on_syntax", "php") and m.activates_on("on_syntax", "twig")
    assert [(t.id, t.placement) for t in m.tree_views] == [("routes", "right")]
    assert "requires" not in manifest_json() and "backends" not in manifest_json()


def test_only_stdlib_and_the_api_are_imported() -> None:
    assert [str(f) for f in scan_plugin(FOLDER)] == []


def test_manifest_matches_the_code(tmp_path: Path) -> None:
    data = manifest_json()
    ctx = SfContext(SfWindow(tmp_path))
    plugin.SymfonyMap(ctx).activate()
    assert {c["id"] for c in data["contributes"]["commands"]} == set(ctx.commands.registered)
    assert all(c["title"].startswith("Symfony: ") for c in data["contributes"]["commands"])
    assert [t["id"] for t in data["contributes"]["tree_views"]] == [plugin.ROUTES_VIEW]
    assert data["name"] == plugin.NAME
    settings = data["contributes"]["settings"]
    defaults = SfContext(SfWindow(tmp_path), {k: v["default"] for k, v in settings.items()})
    assert plugin.SymfonyMap(defaults).config() == plugin.SymfonyMap(ctx).config()
    # what names a program to run is held back in folders that are not trusted
    assert {k for k, v in settings.items() if v.get("scope") == "machine"} == {
        "php",
        "console",
        "console_command",
    }


def test_settings_are_read_defensively(tmp_path: Path) -> None:
    def config(**own: object) -> plugin.Config:
        return plugin.SymfonyMap(SfContext(SfWindow(tmp_path), own)).config()

    assert config(php=["symfony", "php"]).php == ("symfony", "php")
    assert config(php="C:/Program Files/php 8/php.exe").php == ("C:/Program Files/php 8/php.exe",)
    assert config(php=3, console=[], timeout="x", command_timeout=-1, live="yes") == plugin.Config(
        live=False,
        php=("php",),
        command=(),
        console="bin/console",
        timeout=30.0,
        command_timeout=120.0,
    )


def test_docs_cover_commands_settings_and_version() -> None:
    data = manifest_json()
    readme = (FOLDER / "README.md").read_text(encoding="utf-8")
    for command in data["contributes"]["commands"]:
        assert command["title"].removesuffix("…") in readme, command["id"]
    for key in data["contributes"]["settings"]:
        assert f"`{key}`" in readme, key
    changelog = (FOLDER / "CHANGELOG.md").read_text(encoding="utf-8")
    sections = re.findall(r"^## \[([^\]]+)\]", changelog, re.MULTILINE)
    assert data["version"] in sections or sections[0] == "Unreleased"


def test_a_setting_has_the_type_of_its_default() -> None:
    """The editor reads a value of another type than the default's as a problem."""
    settings = manifest_json()["contributes"]["settings"]
    assert isinstance(settings["php"]["default"], str)
    assert settings["console_command"]["default"] == []


def test_console_command_is_the_whole_command(tmp_path: Path) -> None:
    full = ["docker", "compose", "exec", "-T", "php", "php", "bin/console"]
    ctx = SfContext(SfWindow(tmp_path), {"console_command": full, "php": "C:/php 8/php.exe"})
    config = plugin.SymfonyMap(ctx).config()
    assert config.command == tuple(full) and config.php == ("C:/php 8/php.exe",)
    bad = SfContext(SfWindow(tmp_path), {"console_command": ["docker", 3]})
    assert plugin.SymfonyMap(bad).config().command == ()
