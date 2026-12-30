"""surround, commentary (the editor's comment token for the file's syntax), insert-mode
CTRL-R / CTRL-O and :make with the quickfix list — in the real editor."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pytest
from conftest import press, pump, type_keys
from untitled3000 import api

pytestmark = pytest.mark.skipif(
    not hasattr(api, "PluginApiDeprecationWarning"),
    reason='vim declares "api": 2 and needs editor 0.11.0',
)


def open_file(frame: Any, path: Path, text: str) -> Any:
    path.write_text(text, encoding="utf-8")
    frame.open_file(path)
    assert pump(lambda: frame.find_view(path.resolve()) is not None)
    view = frame.find_view(path.resolve())
    frame.focus_view(view)
    view.GotoPos(0)
    pump(lambda: False, timeout=0.05)
    return view


def text_of(view: Any) -> str:
    return view.GetText().replace("\r\n", "\n")


def ctrl(frame: Any, letter: str) -> None:
    frame.run_command(
        "vim.feed", {"key": f"{'super' if sys.platform == 'darwin' else 'ctrl'}+{letter}"}
    )
    pump(lambda: False, timeout=0.02)


def test_surround_and_dot(frame: Any, tmp_path: Path) -> None:
    view = open_file(frame, tmp_path / "s.txt", "one two")
    type_keys(frame, "ysiw)")
    assert text_of(view) == "(one) two"
    type_keys(frame, "W.")
    assert text_of(view) == "(one) (two)"
    type_keys(frame, "cs)]")
    assert text_of(view) == "(one) [two]"
    type_keys(frame, "ds]")
    assert text_of(view) == "(one) two"
    type_keys(frame, "u")
    assert text_of(view) == "(one) [two]"  # cs / ds are one undo step each


def test_commentary_uses_the_syntax(frame: Any, tmp_path: Path) -> None:
    view = open_file(frame, tmp_path / "c.py", "a = 1\nb = 2\n")
    type_keys(frame, "gcj")
    assert text_of(view) == "# a = 1\n# b = 2\n"
    type_keys(frame, "gcc")
    assert text_of(view) == "a = 1\n# b = 2\n"
    view = open_file(frame, tmp_path / "c.js", "x();\n")
    type_keys(frame, "gcc")
    assert text_of(view) == "// x();\n"


def test_insert_ctrl_r_and_ctrl_o(frame: Any, tmp_path: Path) -> None:
    view = open_file(frame, tmp_path / "i.txt", "word")
    type_keys(frame, "yiwA")
    assert frame.context_keys()["vim.mode"] == "insert"
    ctrl(frame, "r")
    assert frame.context_keys()["vim.mode"] == "insert_key"  # the next key comes to Vim
    type_keys(frame, "0")
    assert text_of(view) == "wordword"
    assert frame.context_keys()["vim.mode"] == "insert"
    ctrl(frame, "o")
    type_keys(frame, "0")
    assert frame.context_keys()["vim.mode"] == "insert"
    assert view.GetCurrentPos() == 0
    press(frame, "", code=27)


def test_make_fills_the_quickfix_list(frame: Any, tmp_path: Path) -> None:
    target = tmp_path / "bad.c"
    target.write_text("int a;\nint bb c;\nint d;\n", encoding="utf-8")
    script = tmp_path / "make.py"
    script.write_text(
        f"import sys\nprint({str(target)!r} + ':2:6: error: expected ;', file=sys.stderr)\n"
        "sys.exit(2)\n",
        encoding="utf-8",
    )
    view = open_file(frame, tmp_path / "main.txt", "x")
    prg = f"{sys.executable} {script}".replace(" ", "\\ ")
    type_keys(frame, f":set mp={prg}\n")
    type_keys(frame, ":make\n")
    assert pump(lambda: frame.find_view(target.resolve()) is not None, timeout=15)
    jumped = frame.find_view(target.resolve())
    assert pump(lambda: frame.active_view() is jumped)
    assert pump(lambda: jumped.LineFromPosition(jumped.GetCurrentPos()) == 1)
    assert jumped.GetColumn(jumped.GetCurrentPos()) == 5
    assert "(1 of 1): error: expected ;" in frame.status.GetStatusText(0)
    assert view is not jumped
