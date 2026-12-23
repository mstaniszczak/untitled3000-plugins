"""The php pack passes the editor's install checks; its hooks exist; file detection, the
servers' trust and the docs are what the pack promises."""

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

FOLDER = Path(__file__).resolve().parents[2] / "php"


def _data() -> dict:
    return json.loads((FOLDER / "plugin.json").read_text(encoding="utf-8"))


def _registry() -> SyntaxRegistry:
    m = validate_plugin_dir(FOLDER, editor_version=version("untitled3000"), expected_name="php")
    registry = SyntaxRegistry(())
    for lang in m.pack.languages:
        registry.register(lang, "php")
    return registry


def test_editor_accepts_the_plugin_folder() -> None:
    m = validate_plugin_dir(FOLDER, editor_version=version("untitled3000"), expected_name="php")
    # `can_pause` (plugin API 1.10.0, editor 0.10.2) is an unknown key to older editors: a
    # warning there, and the only one the pack may have
    assert [w for w in m.warnings if "can_pause" not in w] == []
    assert m.min_editor_version == "0.10.0"
    assert m.author == "bstaniszczak"  # the version is checked by tools/release_plugin.py
    assert [str(f) for f in scan_plugin(FOLDER)] == []
    assert {x.id for x in m.pack.languages} == {"php", "twig", "dotenv"}
    assert {x.language for x in m.pack.lexers} == {"php", "twig", "dotenv"}
    assert [s.name for s in m.pack.servers] == ["intelephense", "phpactor", "twiggy"]
    assert [d.type for d in m.pack.debuggers] == ["php"]
    assert [f.name for f in m.pack.formatters] == ["php-cs-fixer"]
    assert all(s.description for s in m.settings)
    assert m.recommends_packs == () and m.requires_packs == ()  # no other pack exists yet


def test_every_hook_exists() -> None:
    contributes = _data()["contributes"]
    refs = [
        h
        for k in ("lsp_servers", "debuggers")
        for s in contributes[k]
        for h in s.get("hooks", {}).values()
    ]
    assert sorted(refs) == [
        "debug:adapter_start",
        "hooks:intelephense_start",
        "hooks:phpactor_start",
        "hooks:twiggy_start",
    ]
    for ref in refs:
        module, func = ref.split(":")
        assert callable(getattr(importlib.import_module(f"php.{module}"), func)), ref


@pytest.mark.parametrize(
    ("name", "syntax"),
    [
        ("src/Controller/HomeController.php", "php"),
        ("INDEX.PHP", "php"),
        ("views/page.phtml", "php"),
        ("tests/Unit/FooTest.phpt", "php"),
        ("templates/base.html.twig", "twig"),
        ("templates/_form.twig", "twig"),
        (".env", "dotenv"),
        (".env.local", "dotenv"),
        (".env.test", "dotenv"),
        (".env.prod.local", "dotenv"),
        (".ENV.dist", "dotenv"),
        ("deploy/prod.env", "dotenv"),
        ("README.md", "plain"),
        ("config/.environment", "plain"),
    ],
)
def test_file_detection(name: str, syntax: str) -> None:
    assert _registry().detect(name) == syntax


def test_php_without_an_extension_by_shebang_and_first_line() -> None:
    r = _registry()
    assert r.detect("bin/console", first_line="#!/usr/bin/env php") == "php"
    assert r.detect("bin/tool", first_line="#!/usr/bin/php8.3") == "php"
    assert r.detect("script", first_line="<?php declare(strict_types=1);") == "php"
    assert r.detect("script", first_line="#!/bin/sh") == "plain"


def test_languages_comments_and_words() -> None:
    r = _registry()
    php, twig, env = r.get("php"), r.get("twig"), r.get("dotenv")
    assert php.line_comment == "//" and php.block_comment == ("/*", "*/")
    assert php.word_chars == "$"  # $name is one word
    assert twig.line_comment is None and twig.block_comment == ("{#", "#}")
    assert env.line_comment == "#" and env.block_comment is None


def test_server_trust_and_defaults() -> None:
    m = validate_plugin_dir(FOLDER, editor_version=version("untitled3000"), expected_name="php")
    by = {s.name: s for s in m.pack.servers}
    # intelephense only indexes: any folder. phpactor loads the project's autoloader: trusted
    # folders only, off by default, the project's vendor/bin first. twiggy runs bin/console:
    # any folder, but its hook forces "framework": "ignore" in an untrusted one
    assert (by["intelephense"].trusted_only, by["intelephense"].enabled) == (False, True)
    assert (by["phpactor"].trusted_only, by["phpactor"].enabled) == (True, False)
    assert (by["twiggy"].trusted_only, by["twiggy"].enabled) == (False, True)
    assert by["phpactor"].command.project_dirs == ("vendor/bin",)
    assert by["intelephense"].command.project_dirs == ()
    assert by["intelephense"].languages == by["phpactor"].languages == ("php",)
    assert by["twiggy"].languages == ("twig",)
    for s in m.pack.servers:
        assert s.install_hint and "\n" not in s.install_hint and len(s.install_hint) <= 200
    assert by["intelephense"].initialization_options is None  # a licence key is the user's


def test_settings_naming_programs_are_machine_settings() -> None:
    settings = _data()["contributes"]["settings"]
    machine = {k for k, s in settings.items() if s.get("scope") == "machine"}
    assert machine == {
        "twiggy.php_executable",
        "twiggy.symfony_console_path",
        "twiggy.vanilla_twig_environment_path",
        "debug.php_executable",
        "phpstan.extra_args",
        "phpstan.tool_path",
    }
    assert set(settings) == {
        "builtin_definitions",
        "intelephense.php_version",
        "intelephense.max_file_size",
        "twiggy.framework",
        "phpstan.on_save",
        "phpstan.timeout_s",
        "phpstan.severity",
        *machine,
    }


def test_the_php_cs_fixer_formatter() -> None:
    m = validate_plugin_dir(FOLDER, editor_version=version("untitled3000"), expected_name="php")
    (fmt,) = m.pack.formatters
    # php-cs-fixer cannot write the fixed text to stdout (`fix -` only reports): it fixes a
    # copy in place. It reads the project's configuration (code): trusted folders only. Off on
    # save: it rewrites more than layout (risky rules, imports, ordering) and starts slowly
    assert (fmt.mode, fmt.trusted_only, fmt.on_save, fmt.enabled) == (
        "temp_file",
        True,
        False,
        True,
    )
    assert fmt.languages == ("php",) and fmt.exit_codes == (0,)
    assert fmt.command.project_dirs == ("vendor/bin", "tools/php-cs-fixer/vendor/bin")
    argv = fmt.command.argv["default"]
    assert argv[0] == "php-cs-fixer" and argv[-1] == "${file}" and "--using-cache=no" in argv
    assert fmt.install_hint and "\n" not in fmt.install_hint


def test_phpstan_commands_are_declared_and_exist() -> None:
    ids = [c["id"] for c in _data()["contributes"]["commands"]]
    assert ids == ["php.phpstan_analyse_file", "php.phpstan_analyse_project", "php.phpstan_clear"]
    assert all(c["title"] and c["description"] for c in _data()["contributes"]["commands"])


def test_the_texts_name_the_setting_for_ctrl_click_and_pause_is_off() -> None:
    # Ctrl+click adds a caret unless `editor.ctrl_click` is `definition` (editor 0.10.2)
    for name in ("plugin.json", "README.md"):
        text = (FOLDER / name).read_text(encoding="utf-8")
        assert "Ctrl+click" not in text or "editor.ctrl_click" in text, name
    (debugger,) = _data()["contributes"]["debuggers"]
    assert debugger["can_pause"] is False  # Xdebug cannot interrupt a running script


def test_lexers_use_the_html_lexer_with_php_and_twig_keywords() -> None:
    lexers = {x["language"]: x for x in _data()["contributes"]["lexers"]}
    assert lexers["php"]["lexer"] == lexers["twig"]["lexer"] == "STC_LEX_HTML"
    assert lexers["dotenv"]["lexer"] == "STC_LEX_PROPERTIES"
    php, twig = lexers["php"]["keywords"], lexers["twig"]["keywords"]
    assert len(php) == len(twig) == 6  # HTML, JavaScript, VBScript, Python (Twig), PHP, SGML
    assert "function" in php[4].split() and "foreach" in php[4].split() and twig[4] == ""
    assert "endblock" in twig[3].split() and php[3] == ""
    assert lexers["twig"]["properties"]["lexer.html.django"] == "1"
    assert "lexer.html.django" not in lexers["php"]["properties"]


def test_docs_and_version() -> None:
    data = _data()
    changelog = (FOLDER / "CHANGELOG.md").read_text(encoding="utf-8")
    assert "## [Unreleased]" in changelog and "bstaniszczak" in changelog
    readme = (FOLDER / "README.md").read_text(encoding="utf-8")
    assert "bstaniszczak" in readme and "untitled3000#10" in readme
    for key in data["contributes"]["settings"]:
        assert f"`php.{key}`" in readme, key
    for name in ("intelephense", "phpactor", "twiggy"):
        assert name in readme
    assert re.fullmatch(r"\d+\.\d+\.\d+", data["version"])
    top = (FOLDER.parent / "README.md").read_text(encoding="utf-8")
    assert "(php/README.md)" in top
