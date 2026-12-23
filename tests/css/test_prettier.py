"""The css pack's Prettier formatter: its manifest entry, and (with ``PRETTIER_PREFIX``) a real
run."""

from __future__ import annotations

from pathlib import Path

import pytest
from untitled3000.core.pack_tools import os_key
from untitled3000.services.formatting import FormatFailed, FormatterMissing

from tests.prettier_real import AVAILABLE, format_text, pack_formatter, project_with_prettier

real = pytest.mark.skipif(not AVAILABLE, reason="no real Prettier (PRETTIER_PREFIX) / node")

UGLY = "a{color:red;margin:0 auto}\n.b   >  .c{padding:1px}\n"
PRETTY = "a {\n  color: red;\n  margin: 0 auto;\n}\n.b > .c {\n  padding: 1px;\n}\n"
SCSS_UGLY = "$c:red;\n.a{.b{color:$c}}\n"
SCSS_PRETTY = "$c: red;\n.a {\n  .b {\n    color: $c;\n  }\n}\n"


def test_the_formatter_entry() -> None:
    f = pack_formatter("css", "prettier-css")
    assert f.title == "Prettier" and f.languages == ("css", "scss", "less")
    assert f.mode == "stdin" and f.exit_codes == (0,) and f.cwd == "project"
    assert f.command.for_os(os_key()) == ("prettier", "--stdin-filepath", "${file}")
    assert f.command.project_dirs == ("node_modules/.bin",)
    # configuration is code (prettier.config.js, plugins): never in an untrusted folder
    assert f.trusted_only is True
    # not on save by default: a project without a Prettier configuration would be restyled
    assert f.on_save is False and f.enabled is True
    assert "npm install" in f.install_hint


@real
@pytest.mark.parametrize(
    ("name", "ugly", "pretty"),
    [("a.css", UGLY, PRETTY), ("a.scss", SCSS_UGLY, SCSS_PRETTY)],
)
def test_real_prettier_formats_the_file(tmp_path: Path, name: str, ugly: str, pretty: str) -> None:
    root = project_with_prettier(tmp_path / "shop app")
    file = root / "src" / name
    file.parent.mkdir()
    file.write_text(ugly, encoding="utf-8")
    assert format_text("css", "prettier-css", root, file, ugly) == pretty


@real
def test_real_prettier_follows_the_project_configuration(tmp_path: Path) -> None:
    root = project_with_prettier(tmp_path / "app")
    (root / ".prettierrc").write_text('{"tabWidth": 4}', encoding="utf-8")
    file = root / "a.less"
    out = format_text("css", "prettier-css", root, file, "@c:red;\n.a{color:@c}\n")
    assert out == "@c: red;\n.a {\n    color: @c;\n}\n"


@real
def test_real_prettier_reports_a_syntax_error(tmp_path: Path) -> None:
    root = project_with_prettier(tmp_path / "app")
    with pytest.raises(FormatFailed, match="exit code 2"):
        format_text("css", "prettier-css", root, root / "a.css", "a{color:\n")


@real
def test_the_project_copy_is_not_used_in_an_untrusted_folder(tmp_path: Path) -> None:
    root = project_with_prettier(tmp_path / "app")
    with pytest.raises(FormatterMissing, match="npm install"):
        format_text("css", "prettier-css", root, root / "a.css", UGLY, trusted=False)
