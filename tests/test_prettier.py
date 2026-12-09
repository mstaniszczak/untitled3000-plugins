"""The Prettier plugin: the generalised lookup (a tool that is not a Python one), the
command and the save participant against the fake tool, and the real ``prettier`` when it
is installed (``PATH``)."""

from __future__ import annotations

import asyncio
import json
import re
import stat
from pathlib import Path
from typing import Any

import pytest
from untitled3000.core.plugin_imports import scan_plugin
from untitled3000.core.plugin_manifest import validate_plugin_dir

from prettier_format import main as prettier
from prettier_format.formatkit import lookup
from prettier_format.formatkit.engine import (
    Failed,
    Formatted,
    ToolSettings,
    Unchanged,
    format_text,
    plan_invocation,
)
from prettier_format.formatkit.plugin import when_clause
from tests.conftest import fake_tool
from tests.fakes import FakeContext, FakeView, FakeWindow

REPO = Path(__file__).resolve().parent.parent
FOLDER = REPO / "prettier_format"
SPEC = prettier.SPEC
CMD = "prettier_format.format_file"
REAL = lookup.find_program("prettier")
needs_prettier = pytest.mark.skipif(REAL is None, reason="prettier is not on PATH")


def _tool(folder: Path, name: str = "prettier") -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    exe = folder / (f"{name}.cmd" if lookup.IS_WINDOWS else name)
    exe.write_text("@echo off\n" if lookup.IS_WINDOWS else "#!/bin/sh\n")
    exe.chmod(exe.stat().st_mode | stat.S_IXUSR)
    return exe


# == what it formats, where the tool comes from ================================================
def test_which_files() -> None:
    assert SPEC.handles("scss", None) and SPEC.handles("typescript", Path("a.ts"))
    assert SPEC.handles("plain", Path("App.vue")) and SPEC.handles(None, Path("x.JSON"))
    assert not SPEC.handles("python", Path("a.py")) and not SPEC.handles("php", Path("a.php"))
    assert not SPEC.handles("twig", Path("a.html.twig")) and not SPEC.handles("plain", None)
    assert when_clause(SPEC).startswith("syntax == 'javascript' || syntax == 'typescript'")


def test_arguments_and_failures() -> None:
    assert prettier.build_args("/p/a.ts", ["--tab-width", "4"]) == [
        "--tab-width", "4", "--stdin-filepath", "/p/a.ts",
    ]  # fmt: skip
    assert prettier.build_args(None, []) == []
    assert prettier.failure(0, "") is None
    err = "[error] a.js: SyntaxError: Unexpected token (3:7)\n[error]   1 | x"
    assert prettier.failure(2, err) == (
        "syntax",
        "cannot parse the file (line 3, column 7) — not formatted",
    )
    assert prettier.failure(2, "[error] No parser could be inferred for file: x.foo") == (
        "error",
        "prettier does not know this kind of file (save it under a name first)",
    )
    assert prettier.failure(1, "") == ("error", "prettier failed (exit 1): no message")


def test_the_projects_own_prettier_only_in_a_trusted_folder(tmp_path: Path) -> None:
    root = tmp_path / "proj"
    own = _tool(root / "node_modules" / ".bin")
    on_path = _tool(tmp_path / "bin")
    kw: dict[str, Any] = {"root": root, "search_path": str(on_path.parent)}
    kw |= {"bin_dirs": SPEC.project_bin_dirs, "uvx": False}
    r = lookup.resolve_native("prettier", **kw)
    assert (r.argv, r.source) == ((str(own),), "project")
    r = lookup.resolve_native("prettier", trusted=False, **kw)
    assert (r.argv, r.source) == ((str(on_path),), "path")
    # no uvx for a Node tool, and the message names where to install it
    _tool(tmp_path / "uv", "uvx")
    with pytest.raises(
        lookup.ToolNotFound, match=r"in the project \(node_modules/.bin\) or on PATH"
    ):
        lookup.resolve_native(
            "prettier",
            root=tmp_path,
            search_path=str(tmp_path / "uv"),
            bin_dirs=SPEC.project_bin_dirs,
            uvx=False,
        )
    inv = plan_invocation(
        SPEC, path=root / "src" / "a.ts", root=root, settings=ToolSettings(), search_path=""
    )
    assert inv.argv == (str(own), "--stdin-filepath", str(root / "src" / "a.ts"))
    assert inv.cwd == str(root) and inv.source == "project"


# == the plugin ================================================================================
def setup(mode: str, text: str, *, syntax: str, path: Path | None = None, **settings: Any):
    window = FakeWindow()
    ctx = FakeContext("prettier_format", window, {"tool_path": fake_tool(mode), **settings})
    prettier.activate(ctx)
    return ctx, window, FakeView(text, path=path, syntax=syntax)


def test_command_formats_a_web_file_and_refuses_others() -> None:
    ctx, window, view = setup("format", "a=b\nkeep = 1\n", syntax="javascript")
    assert ctx.commands.registered[CMD].when == when_clause(SPEC)
    ctx.run_command(CMD, view)
    ctx.drain()
    assert view.text() == "a = b\nkeep = 1\n"
    assert window.statuses[-1] == "prettier: formatted (1 change)"
    ctx, window, view = setup("format", "a=b\n", syntax="python")
    ctx.run_command(CMD, view)
    ctx.drain()
    assert view.text() == "a=b\n"
    assert window.statuses[-1].startswith("prettier: not a web (JavaScript, TypeScript")


def test_a_markdown_heading_is_not_a_python_coding_cookie() -> None:
    ctx, _window, view = setup("format", "# Decoding: latin-1\na=b\n", syntax="markdown")
    ctx.run_command(CMD, view)
    ctx.drain()
    assert view.text() == "# Decoding: latin-1\na = b\n"


def test_on_save_only_for_its_files(tmp_path: Path) -> None:
    ctx, _window, _view = setup("format", "", syntax="css", on_save=True)
    assert [list(p.languages or ()) for p in ctx.chain.participants] == [list(prettier.SYNTAXES)]
    assert ctx.chain.save("a=b\n", path=tmp_path / "a.scss", syntax="scss") == "a = b\n"
    assert ctx.chain.save("a=b\n", path=tmp_path / "a.py", syntax="python") == "a=b\n"


def test_an_untrusted_folder_is_never_formatted(tmp_path: Path) -> None:
    """prettier.config.js is code prettier would run, whichever prettier it is."""
    settings = ToolSettings(tool_path=tuple(fake_tool("format")))
    out = asyncio.run(
        format_text(
            SPEC, "a=b\n", path=tmp_path / "a.js", root=tmp_path, settings=settings, trusted=False
        )
    )
    assert isinstance(out, Failed) and out.kind == "untrusted" and "not trusted" in out.message


# == the real prettier =========================================================================
def fmt(text: str, path: Path | None, root: Path | None):
    settings = ToolSettings(timeout_s=60, tool_path=(str(REAL),))
    return asyncio.run(format_text(SPEC, text, path=path, root=root, settings=settings))


@needs_prettier
def test_prettier_uses_the_config_found_from_the_file(tmp_path: Path) -> None:
    root = tmp_path / "proj"
    (root / "src").mkdir(parents=True)
    (root / ".prettierrc").write_text('{"singleQuote": true, "semi": false}', encoding="utf-8")
    out = fmt('const  s = "zażółć" ;\n', root / "src" / "a.js", root)
    assert isinstance(out, Formatted) and out.text == "const s = 'zażółć'\n"
    assert isinstance(fmt("const s = 'x'\n", root / "src" / "a.js", root), Unchanged)
    out = fmt("a{color:red}\r\n", root / "src" / "a.scss", root)
    assert isinstance(out, Formatted) and out.text == "a {\r\n  color: red;\r\n}\r\n"
    out = fmt('{"a":1,\n"b":[1,2]}\n', root / "data.json", root)
    assert isinstance(out, Formatted) and out.text == '{ "a": 1, "b": [1, 2] }\n'
    (root / ".prettierignore").write_text("src/generated.js\n", encoding="utf-8")
    assert isinstance(fmt("const  s=1\n", root / "src" / "generated.js", root), Unchanged)


@needs_prettier
def test_prettier_failures(tmp_path: Path) -> None:
    out = fmt("const = ;\n", tmp_path / "a.js", tmp_path)
    assert isinstance(out, Failed) and out.kind == "syntax"
    assert re.fullmatch(
        r"cannot parse the file \(line 1, column \d+\) — not formatted", out.message
    )
    out = fmt("x\n", tmp_path / "a.unknownkind", tmp_path)
    assert isinstance(out, Failed) and "does not know this kind of file" in out.message
    out = fmt("const  a = 1\n", None, tmp_path)  # an untitled buffer: no parser
    assert isinstance(out, Failed) and "does not know this kind of file" in out.message


# == the folder ================================================================================
def test_editor_accepts_the_plugin_folder() -> None:
    data = json.loads((FOLDER / "plugin.json").read_text(encoding="utf-8"))
    m = validate_plugin_dir(
        FOLDER, editor_version=data["min_editor_version"], expected_name="prettier_format"
    )
    assert m.warnings == ()
    assert {a.removeprefix("on_syntax:") for a in data["activation"]} == set(prettier.SYNTAXES)
    assert [(c.id, c.kind, c.when) for c in m.commands] == [(CMD, "text", when_clause(SPEC))]
    defaults = {s.key: s.default for s in m.settings}
    assert ToolSettings.from_lookup(lambda k, d: defaults.get(k, d)) == ToolSettings()
    machine = {k for k, v in data["contributes"]["settings"].items() if v.get("scope") == "machine"}
    assert machine == {"extra_args", "tool_path"}
    assert [str(f) for f in scan_plugin(FOLDER)] == []
    readme = (FOLDER / "README.md").read_text(encoding="utf-8")
    assert all(f"`{key}`" in readme for key in defaults)
    assert data["version"] in (FOLDER / "CHANGELOG.md").read_text(encoding="utf-8")
