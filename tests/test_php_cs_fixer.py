"""The PHP CS Fixer plugin: a tool that rewrites a file (formatkit ``in_place``) against the
stand-in ``fake_php_cs_fixer.py`` — the real php-cs-fixer is not a dependency of the tests."""

from __future__ import annotations

import asyncio
import json
import stat
import sys
import tempfile
from pathlib import Path
from typing import Any

from untitled3000.core.plugin_imports import scan_plugin
from untitled3000.core.plugin_manifest import validate_plugin_dir

from php_cs_fixer_format import main as fixer
from php_cs_fixer_format.formatkit import lookup
from php_cs_fixer_format.formatkit.engine import (
    Failed,
    Formatted,
    ToolSettings,
    Unchanged,
    format_text,
    plan_invocation,
)
from php_cs_fixer_format.formatkit.plugin import when_clause
from tests.fakes import FakeContext, FakeView, FakeWindow

REPO = Path(__file__).resolve().parent.parent
FOLDER = REPO / "php_cs_fixer_format"
FAKE = Path(__file__).with_name("fake_php_cs_fixer.py")
SPEC = fixer.SPEC
CMD = "php_cs_fixer_format.format_file"


def fake(mode: str) -> list[str]:
    return [sys.executable, str(FAKE), mode]


def fmt(mode: str, text: str, path: Path | None, root: Path | None, **kw: Any):
    settings = ToolSettings(timeout_s=30, tool_path=tuple(fake(mode)), **kw.pop("settings", {}))
    return asyncio.run(format_text(SPEC, text, path=path, root=root, settings=settings, **kw))


def _copies() -> set[str]:
    return {p.name for p in Path(tempfile.gettempdir()).glob("u3k-php-cs-fixer-*")}


# == the spec ==================================================================================
def test_which_files() -> None:
    assert SPEC.handles("php", None) and SPEC.handles("plain", Path("view.PHTML"))
    assert not SPEC.handles("twig", Path("a.html.twig")) and not SPEC.handles("javascript", None)
    assert when_clause(SPEC) == "syntax == 'php'"
    assert SPEC.in_place and SPEC.config_is_code and not SPEC.uvx


def test_arguments_and_failures() -> None:
    assert fixer.build_args("/tmp/x/A.php", ["--rules=@Symfony"]) == [
        "fix", "--no-interaction", "--no-ansi", "--using-cache=no", "--rules=@Symfony",
        "/tmp/x/A.php",
    ]  # fmt: skip
    assert fixer.failure(0, "PHP CS Fixer 3.64.0\nFixed 1 of 1 files") is None
    lint = "Files that were not fixed due to errors reported during linting before fixing:\n 1) a"
    assert fixer.failure(0, lint) == ("syntax", "the file has a syntax error — not formatted")
    said = "PHP CS Fixer 3.64.0 by Fabien\nLoaded config default.\nThe rules contain unknown fixers"
    assert fixer.failure(16, said) == (
        "error",
        "php-cs-fixer configuration error: The rules contain unknown fixers",
    )
    assert fixer.failure(1, "") == ("error", "php-cs-fixer failed (exit 1): no message")


def test_the_projects_own_tool_only_in_a_trusted_folder(tmp_path: Path) -> None:
    root = tmp_path / "proj"
    folder = root / "tools" / "php-cs-fixer" / "vendor" / "bin"
    folder.mkdir(parents=True)
    own = folder / ("php-cs-fixer.cmd" if lookup.IS_WINDOWS else "php-cs-fixer")
    own.write_text("@echo off\n" if lookup.IS_WINDOWS else "#!/bin/sh\n")
    own.chmod(own.stat().st_mode | stat.S_IXUSR)
    copy = tmp_path / "copy" / "A.php"
    inv = plan_invocation(
        SPEC,
        path=root / "src" / "A.php",
        root=root,
        settings=ToolSettings(),
        search_path="",
        copy=copy,
    )
    assert inv.argv[0] == str(own) and inv.argv[-1] == str(copy)
    assert inv.cwd == str(root) and inv.source == "project"


# == one run ===================================================================================
def test_formats_a_copy_and_never_the_file(tmp_path: Path) -> None:
    root = tmp_path / "proj"
    (root / "src").mkdir(parents=True)
    file = root / "src" / "A.php"
    file.write_text("<?php\n// on disk\n", encoding="utf-8")
    before = _copies()
    out = fmt("format", "<?php\r\n$a=1;\r\n$zażółć=2;\r\n", file, root)
    assert isinstance(out, Formatted)
    assert out.text == "<?php\r\n$a = 1;\r\n$zażółć = 2;\r\n"  # CRLF and UTF-8 survive
    assert file.read_text(encoding="utf-8") == "<?php\n// on disk\n"
    assert isinstance(fmt("format", "<?php\n$a = 1;\n", file, root), Unchanged)
    assert _copies() == before  # the temporary folders are gone


def test_the_copy_has_the_files_name_and_the_tool_runs_in_the_project(tmp_path: Path) -> None:
    root = tmp_path / "proj"
    (root / "src").mkdir(parents=True)
    out = fmt(
        "args",
        "<?php\n",
        root / "src" / "UserController.php",
        root,
        settings={"extra_args": ("--rules=@PSR12",)},
    )
    assert isinstance(out, Formatted)
    info = json.loads(out.text)
    assert info["name"] == "UserController.php"  # psr_autoloading looks at the name
    assert Path(info["cwd"]) == root  # where .php-cs-fixer.dist.php is
    assert info["args"] == [
        "fix", "--no-interaction", "--no-ansi", "--using-cache=no", "--rules=@PSR12",
    ]  # fmt: skip
    out = fmt("args", "<?php\n", None, root)  # a tab that was never saved
    assert isinstance(out, Formatted) and json.loads(out.text)["name"] == "buffer.php"


def test_failures_change_nothing(tmp_path: Path) -> None:
    file = tmp_path / "a.php"
    before = _copies()
    out = fmt("lint", "<?php\n$a=;\n", file, tmp_path)
    assert isinstance(out, Failed) and out.kind == "syntax"
    out = fmt("config", "<?php\n$a=1;\n", file, tmp_path)
    assert isinstance(out, Failed)
    assert out.message == (
        "php-cs-fixer configuration error: The rules contain unknown fixers: no_such_rule."
    )
    out = fmt("fail", "<?php\n$a=1;\n", file, tmp_path)
    assert isinstance(out, Failed) and out.message == (
        "php-cs-fixer failed (exit 1): PHP needs to be a minimum version of PHP 7.4.0."
    )
    assert _copies() == before


def test_an_untrusted_folder_is_never_formatted(tmp_path: Path) -> None:
    """.php-cs-fixer.php is PHP the tool would run: whichever php-cs-fixer it is."""
    root = tmp_path / "proj"
    root.mkdir()
    out = fmt("format", "<?php\n$a=1;\n", root / "a.php", root, trusted=False)
    assert isinstance(out, Failed) and out.kind == "untrusted"
    assert "not trusted" in out.message and "Trust This Folder" in out.message
    # a file outside the project: its own folder decides
    other = tmp_path / "other" / "b.php"
    other.parent.mkdir()
    out = fmt("format", "<?php\n$a=1;\n", other, root, trusted=True, folder_trusted=False)
    assert isinstance(out, Failed) and out.kind == "untrusted"
    out = fmt("format", "<?php\n$a=1;\n", other, root, trusted=True, folder_trusted=True)
    assert isinstance(out, Formatted)


# == the plugin ================================================================================
def setup(mode: str, text: str, *, syntax: str = "php", trusted: bool = True, **settings: Any):
    window = FakeWindow()
    ctx = FakeContext(
        "php_cs_fixer_format", window, {"tool_path": fake(mode), **settings}, trusted=trusted
    )
    fixer.activate(ctx)
    return ctx, window, FakeView(text, path=None, syntax=syntax)


def test_command_formats_php_and_refuses_others() -> None:
    ctx, window, view = setup("format", "<?php\n$a=1;\n$keep = 2;\n")
    assert ctx.commands.registered[CMD].when == "syntax == 'php'"
    ctx.run_command(CMD, view)
    ctx.drain()
    assert view.text() == "<?php\n$a = 1;\n$keep = 2;\n"
    assert window.statuses[-1] == "php-cs-fixer: formatted (1 change)"
    ctx, window, view = setup("format", "$a=1;\n", syntax="javascript")
    ctx.run_command(CMD, view)
    ctx.drain()
    assert view.text() == "$a=1;\n" and window.statuses[-1] == "php-cs-fixer: not a PHP file"


def test_on_save(tmp_path: Path) -> None:
    ctx, _window, _view = setup("format", "", on_save=True)
    assert [list(p.languages or ()) for p in ctx.chain.participants] == [["php"]]
    assert ctx.chain.save("<?php\n$a=1;\n", path=tmp_path / "a.php", syntax="php") == (
        "<?php\n$a = 1;\n"
    )
    assert ctx.chain.save("$a=1;\n", path=tmp_path / "a.js", syntax="javascript") == "$a=1;\n"


def test_untrusted_folder_says_why_and_saves_as_is(tmp_path: Path) -> None:
    ctx, window, view = setup("format", "<?php\n$a=1;\n", trusted=False, on_save=True)
    ctx.run_command(CMD, view)
    ctx.drain()
    assert view.text() == "<?php\n$a=1;\n"
    assert "not trusted" in window.errors[-1]
    assert ctx.chain.save("<?php\n$a=1;\n", path=tmp_path / "a.php", syntax="php") == (
        "<?php\n$a=1;\n"
    )


# == the folder ================================================================================
def test_editor_accepts_the_plugin_folder() -> None:
    data = json.loads((FOLDER / "plugin.json").read_text(encoding="utf-8"))
    m = validate_plugin_dir(
        FOLDER, editor_version=data["min_editor_version"], expected_name="php_cs_fixer_format"
    )
    assert m.warnings == ()
    assert data["activation"] == ["on_syntax:php"]
    assert [(c.id, c.kind, c.when) for c in m.commands] == [(CMD, "text", when_clause(SPEC))]
    defaults = {s.key: s.default for s in m.settings}
    assert ToolSettings.from_lookup(lambda k, d: defaults.get(k, d)) == ToolSettings(timeout_s=10)
    machine = {k for k, v in data["contributes"]["settings"].items() if v.get("scope") == "machine"}
    assert machine == {"extra_args", "tool_path"}
    assert [str(f) for f in scan_plugin(FOLDER)] == []
    readme = (FOLDER / "README.md").read_text(encoding="utf-8")
    assert all(f"`{key}`" in readme for key in defaults)
    assert data["version"] in (FOLDER / "CHANGELOG.md").read_text(encoding="utf-8")
