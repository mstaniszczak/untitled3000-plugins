"""The start hook (css/hooks.py): the server is sent its complete settings and options, the
pack's settings below the user's; every result goes through the editor's own check of a hook
result (``check_server_launch``)."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from untitled3000 import api
from untitled3000.core.pack_hooks import check_server_launch

from css import hooks

PLUGIN_DIR = Path(__file__).resolve().parents[2] / "css"
DEFAULTS = {
    "validate": True,
    "provide_formatter": True,
    "lint.unknown_properties": "warning",
    "lint.unknown_at_rules": "warning",
    "lint.empty_rules": "warning",
    "lint.duplicate_properties": "ignore",
    "lint.vendor_prefix": "warning",
    "lint.important": "ignore",
    "lint.id_selector": "ignore",
    "lint.zero_units": "ignore",
}


def _start(
    tmp_path: Path,
    *,
    settings: Mapping[str, Any] | None = None,
    pack: Mapping[str, Any] | None = None,
    init: Any = None,
) -> api.ServerStart:
    return api.ServerStart(
        server="css",
        plugin="css",
        command=("vscode-css-language-server", "--stdio"),
        settings=dict(settings or {}),
        initialization_options=init,
        env={},
        root=tmp_path,
        single_file=False,
        trusted=False,
        pack_settings={**DEFAULTS, **(pack or {})},
        plugin_dir=PLUGIN_DIR,
        os="windows",
    )


def _run(start: api.ServerStart) -> Any:
    return check_server_launch(hooks.css_start(start), start)


def test_the_server_gets_a_complete_section_for_every_language(tmp_path: Path) -> None:
    out = _run(_start(tmp_path))
    assert set(out.settings) == {"css", "scss", "less"}
    for section in out.settings.values():
        assert section["validate"] is True
        assert section["lint"] == hooks.LINT_DEFAULTS
        assert section["hover"] == {"documentation": True, "references": True}
        assert section["completion"]["completePropertyWithSemicolon"] is True
        assert section["importAliases"] == {}
    assert out.initialization_options == {"provideFormatter": True, "handledSchemas": ["file"]}
    assert out.command == ("vscode-css-language-server", "--stdio")
    assert out.notes == ()


def test_every_lint_rule_of_the_server_is_in_the_tree() -> None:
    """The names are the server's (vscode-css-languageservice lintRules)."""
    assert len(hooks.LINT_DEFAULTS) == 20
    assert set(hooks.LINT_KEYS.values()) <= set(hooks.LINT_DEFAULTS)
    levels = {v for v in hooks.LINT_DEFAULTS.values() if isinstance(v, str)}
    assert levels <= {"ignore", "warning", "error"}
    assert hooks.LINT_DEFAULTS["validProperties"] == []  # a list of names, not a string


def test_the_packs_settings_apply_to_all_three_languages(tmp_path: Path) -> None:
    pack = {
        "validate": False,
        "lint.unknown_properties": "error",
        "lint.important": " Warning ",
        "provide_formatter": False,
    }
    out = _run(_start(tmp_path, pack=pack))
    for section in out.settings.values():
        assert section["validate"] is False
        assert section["lint"]["unknownProperties"] == "error"
        assert section["lint"]["important"] == "warning"
        assert section["lint"]["emptyRules"] == "warning"
    assert out.initialization_options["provideFormatter"] is False


def test_the_users_settings_win_and_reach_only_their_language(tmp_path: Path) -> None:
    mine = {
        "scss": {"lint": {"unknownAtRules": "ignore"}, "validate": False},
        "css": {"hover": {"documentation": False}},
        "extra": {"x": 1},
    }
    out = _run(_start(tmp_path, settings=mine, pack={"lint.unknown_at_rules": "error"}))
    assert out.settings["scss"]["lint"]["unknownAtRules"] == "ignore"
    assert out.settings["scss"]["validate"] is False
    assert out.settings["less"]["lint"]["unknownAtRules"] == "error"  # the pack's value
    assert out.settings["css"]["hover"] == {"documentation": False, "references": True}
    assert out.settings["extra"] == {"x": 1}  # kept, whatever it is


def test_the_users_initialization_options_win(tmp_path: Path) -> None:
    init = {"provideFormatter": False, "dataPaths": ["a.json"]}
    out = _run(_start(tmp_path, init=init, pack={"provide_formatter": True}))
    assert out.initialization_options == {
        "provideFormatter": False,
        "handledSchemas": ["file"],
        "dataPaths": ["a.json"],
    }


def test_wrong_values_are_ignored_with_a_note(tmp_path: Path) -> None:
    pack = {"validate": "yes", "lint.empty_rules": "loud", "provide_formatter": 3}
    out = _run(_start(tmp_path, pack=pack))
    assert out.settings["css"]["validate"] is True
    assert out.settings["css"]["lint"]["emptyRules"] == "warning"
    assert out.initialization_options["provideFormatter"] is True
    assert len(out.notes) == 3 and all("ignored" in n for n in out.notes)


def test_a_foreign_shape_of_the_users_section_is_left_alone(tmp_path: Path) -> None:
    out = _run(_start(tmp_path, settings={"css": "not an object", "scss": None}))
    assert out.settings["css"]["validate"] is True and out.settings["scss"]["validate"] is True


def test_the_input_is_never_changed(tmp_path: Path) -> None:
    mine = {"css": {"lint": {"emptyRules": "ignore"}}}
    start = _start(tmp_path, settings=mine)
    _run(start)
    assert mine == {"css": {"lint": {"emptyRules": "ignore"}}}
    assert hooks.section_defaults() == hooks.section_defaults()
    assert hooks.section_defaults()["lint"] is not hooks.LINT_DEFAULTS


def test_a_scalar_where_the_server_expects_an_object_is_ignored_with_a_note(
    tmp_path: Path,
) -> None:
    mine = {"css": {"lint": "loud", "hover": 3, "completion": None}, "scss": "nope"}
    out = _run(_start(tmp_path, settings=mine))
    for section in out.settings.values():
        assert section["lint"] == hooks.LINT_DEFAULTS and section["hover"]["references"] is True
        assert section["completion"]["completePropertyWithSemicolon"] is True
    notes = "\n".join(out.notes)
    for part in ("css.lint", "css.hover", "css.completion", "scss"):
        assert f"settings.{part}" in notes or part in notes
    assert out.settings["css"]["lint"]["validProperties"] == []
