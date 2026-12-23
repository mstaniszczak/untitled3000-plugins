"""The javascript pack's Prettier formatter: its manifest entry, and (with ``PRETTIER_PREFIX``) a
real run."""

from __future__ import annotations

from pathlib import Path

import pytest
from untitled3000.core.pack_tools import os_key

from tests.prettier_real import AVAILABLE, format_text, pack_formatter, project_with_prettier

real = pytest.mark.skipif(not AVAILABLE, reason="no real Prettier (PRETTIER_PREFIX) / node")

JS_UGLY = "const a={b:1,c:[1,2]}\nfunction f(x){return x+1}\n"
JS_PRETTY = "const a = { b: 1, c: [1, 2] };\nfunction f(x) {\n  return x + 1;\n}\n"
TS_UGLY = "interface A{x:number}\nconst a:A={x:1}\n"
TS_PRETTY = "interface A {\n  x: number;\n}\nconst a: A = { x: 1 };\n"


def test_the_formatter_entry() -> None:
    f = pack_formatter("javascript", "prettier-javascript")
    assert f.title == "Prettier" and f.languages == ("javascript",)
    assert f.mode == "stdin" and f.exit_codes == (0,) and f.cwd == "project"
    assert f.command.for_os(os_key()) == ("prettier", "--stdin-filepath", "${file}")
    assert f.command.project_dirs == ("node_modules/.bin",)
    assert f.trusted_only is True
    assert f.on_save is False and f.enabled is True
    assert "npm install" in f.install_hint


def test_the_two_packs_do_not_share_a_formatter_name() -> None:
    """Formatter names are global: a name two packs declare would be one registry entry, so a
    file would lose (or double) its Prettier. Each pack has its own, a file gets one entry."""
    css = pack_formatter("css", "prettier-css")
    js = pack_formatter("javascript", "prettier-javascript")
    assert css.name != js.name
    assert not set(css.languages) & set(js.languages)


@real
@pytest.mark.parametrize(
    ("name", "ugly", "pretty"),
    [
        ("a.js", JS_UGLY, JS_PRETTY),
        ("a.mjs", JS_UGLY, JS_PRETTY),
        (
            "a.jsx",
            "const a=<div className='x'>hi</div>\n",
            'const a = <div className="x">hi</div>;\n',
        ),
        ("a.ts", TS_UGLY, TS_PRETTY),
        ("a.tsx", TS_UGLY, TS_PRETTY),
    ],
)
def test_real_prettier_formats_the_file(tmp_path: Path, name: str, ugly: str, pretty: str) -> None:
    root = project_with_prettier(tmp_path / "shop app")
    file = root / "src" / name
    file.parent.mkdir()
    file.write_text(ugly, encoding="utf-8")
    assert format_text("javascript", "prettier-javascript", root, file, ugly) == pretty


@real
def test_real_prettier_follows_the_project_configuration(tmp_path: Path) -> None:
    root = project_with_prettier(tmp_path / "app")
    (root / ".prettierrc").write_text('{"semi": false, "singleQuote": true}', encoding="utf-8")
    out = format_text("javascript", "prettier-javascript", root, root / "a.js", 'const a = "x";\n')
    assert out == "const a = 'x'\n"
