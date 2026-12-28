"""The css pack passes the editor's install checks; file detection, the server and the docs are
what the pack promises."""

from __future__ import annotations

import importlib
import json
import re
from importlib.metadata import version
from pathlib import Path

import pytest
from untitled3000.core.plugin_imports import scan_plugin
from untitled3000.core.plugin_manifest import validate_plugin_dir
from untitled3000.core.syntax import SyntaxRegistry

FOLDER = Path(__file__).resolve().parents[2] / "css"


def _data() -> dict:
    return json.loads((FOLDER / "plugin.json").read_text(encoding="utf-8"))


def _manifest():
    return validate_plugin_dir(FOLDER, editor_version=version("untitled3000"), expected_name="css")


def _registry() -> SyntaxRegistry:
    registry = SyntaxRegistry(())
    for lang in _manifest().pack.languages:
        registry.register(lang, "css")
    return registry


def test_editor_accepts_the_plugin_folder() -> None:
    m = _manifest()
    assert m.warnings == () and m.min_editor_version == "0.10.0"
    assert m.author == "bstaniszczak"  # the version is checked by tools/release_plugin.py
    assert [str(f) for f in scan_plugin(FOLDER)] == []
    assert {x.id for x in m.pack.languages} == {"scss", "less"}
    assert {x.language for x in m.pack.lexers} == {"scss", "less"}
    assert [s.name for s in m.pack.servers] == ["css"]
    assert m.pack.debuggers == ()
    assert [f.name for f in m.pack.formatters] == ["prettier-css"]
    assert all(s.description for s in m.settings)


def test_the_pack_defines_nothing_the_editor_has() -> None:
    """``css`` is the editor's own language, lexer and (no) server: the pack adds SCSS and Less
    and a server for all three, so disabling the pack leaves CSS as it was."""
    m = _manifest()
    assert "css" not in {x.id for x in m.pack.languages}
    assert "css" not in {x.language for x in m.pack.lexers}
    assert all(x.extends == "css" for x in m.pack.languages)


def test_every_hook_exists() -> None:
    refs = [h for s in _data()["contributes"]["lsp_servers"] for h in s.get("hooks", {}).values()]
    assert refs == ["hooks:css_start"]
    module, func = refs[0].split(":")
    assert callable(getattr(importlib.import_module(f"css.{module}"), func))


@pytest.mark.parametrize(
    ("name", "syntax"),
    [
        ("src/app.scss", "scss"),
        ("APP.SCSS", "scss"),
        ("_vars.scss", "scss"),
        ("theme.less", "less"),
        ("a.css", "plain"),  # CSS itself is the editor's: not this registry's
    ],
)
def test_file_detection(name: str, syntax: str) -> None:
    assert _registry().detect(name) == syntax


def test_languages_comments_and_words() -> None:
    r = _registry()
    scss, less = r.get("scss"), r.get("less")
    for lang in (scss, less):
        assert lang.line_comment == "//" and lang.block_comment == ("/*", "*/")
    assert scss.word_chars == "-$" and less.word_chars == "-@"  # $gap-large / @brand-color


def test_the_server_is_on_for_every_folder_and_never_installed_for_you() -> None:
    (server,) = _manifest().pack.servers
    assert (server.trusted_only, server.enabled) == (False, True)
    assert server.languages == ("css", "scss", "less")
    assert server.command.argv["default"] == ("vscode-css-language-server", "--stdio")
    assert "npm install -g vscode-langservers-extracted" in server.install_hint
    assert "\n" not in server.install_hint and len(server.install_hint) <= 200
    # the settings and options come from the hook (the pack's settings below the user's)
    assert server.settings is None or server.settings == {}
    assert server.initialization_options is None


def test_only_the_settings_that_name_a_program_are_the_machines() -> None:
    settings = _data()["contributes"]["settings"]
    machine = {k for k, s in settings.items() if s.get("scope", "project") == "machine"}
    assert machine == {"stylelint.extra_args", "stylelint.tool_path"}
    assert set(settings) == {
        "validate",
        "provide_formatter",
        "lint.unknown_properties",
        "lint.unknown_at_rules",
        "lint.empty_rules",
        "lint.duplicate_properties",
        "lint.vendor_prefix",
        "lint.important",
        "lint.id_selector",
        "lint.zero_units",
        "builtin_definitions",
        "stylelint.on_open",
        "stylelint.on_save",
        "stylelint.timeout_s",
        "stylelint.extra_args",
        "stylelint.tool_path",
    }


def test_lexers_cover_scss_and_less() -> None:
    by = {x.language: x for x in _manifest().pack.lexers}
    assert by["scss"].lexer == by["less"].lexer == "STC_LEX_CSS"
    assert by["scss"].properties["lexer.css.scss.language"] == "1"
    assert by["less"].properties["lexer.css.less.language"] == "1"
    assert by["scss"].styles["STC_CSS_VARIABLE"] == "identifier.variable"


def test_docs_and_version() -> None:
    data = _data()
    changelog = (FOLDER / "CHANGELOG.md").read_text(encoding="utf-8")
    sections = re.findall(r"^## \[([^\]]+)\]", changelog, re.MULTILINE)
    assert sections and (sections[0] == "Unreleased" or sections[0] == data["version"])
    readme = (FOLDER / "README.md").read_text(encoding="utf-8")
    assert "bstaniszczak" in readme and "bstaniszczak" in changelog
    for key in _data()["contributes"]["settings"]:
        assert f"css.{key}" in readme, key


def test_the_pack_activates_on_css_files_too() -> None:
    """CSS is the editor's language, not the pack's: without this a project with only
    ``.css`` files would never get the outline or go to definition."""
    m = _manifest()
    for syntax in ("css", "scss", "less"):
        assert m.activates_on("on_syntax", syntax), syntax
