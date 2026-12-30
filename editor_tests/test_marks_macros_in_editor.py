"""Marks, jumps and macros in the real editor: jumps to other tabs and files, macros that
replay text typed natively in insert mode, the recording indicator."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import wx
from conftest import press, pump, type_char, type_keys
from untitled3000 import api

pytestmark = pytest.mark.skipif(
    not hasattr(api, "PluginApiDeprecationWarning"),
    reason='vim declares "api": 2 and needs editor 0.11.0',
)


def open_text(frame: Any, text: str, pos: int = 0) -> Any:
    view = frame.new_file()
    view.SetText(text)
    view.GotoPos(pos)
    pump(lambda: False, timeout=0.05)
    return view


def line_col(view: Any) -> tuple[int, int]:
    p = view.GetCurrentPos()
    line = view.LineFromPosition(p)
    return line, view.CountCharacters(view.PositionFromLine(line), p)


def status(frame: Any) -> str:
    return frame.ext.status.text("plugin:vim.mode")


def type_insert(view: Any, text: str) -> None:
    """Typing in insert mode: the widget's own EVT_CHAR (Vim does not see these keys)."""
    for ch in text:
        type_char(view, ch)


def test_local_marks_and_jump_back(frame: Any) -> None:
    view = open_text(frame, "one\n  two\nthree\nfour")
    type_keys(frame, "jmaG")
    assert line_col(view) == (3, 0)
    type_keys(frame, "'a")
    assert line_col(view) == (1, 2)
    type_keys(frame, "''")
    assert line_col(view) == (3, 0)
    type_keys(frame, "d'a")
    assert view.GetText() == "one"


def test_global_mark_jumps_to_another_tab(frame: Any) -> None:
    one = open_text(frame, "first\n  marked line")
    type_keys(frame, "jmA")
    two = open_text(frame, "second")
    assert frame.active_view() is two
    type_keys(frame, "'A")
    pump(lambda: frame.active_view() is one, timeout=2)
    assert frame.active_view() is one
    assert line_col(one) == (1, 2)


def test_global_mark_reopens_a_closed_file(frame: Any, tmp_path: Path) -> None:
    path = tmp_path / "marked.txt"
    path.write_text("a\nb\nc target\n")
    open_text(frame, "x")
    type_keys(frame, f":e {path}\n")
    pump(lambda: (frame.active_view().GetText() or "").startswith("a\n"), timeout=3)
    view = frame.active_view()
    type_keys(frame, "jjwmF")
    other = open_text(frame, "elsewhere")
    assert frame.active_view() is other
    type_keys(frame, "`F")
    pump(lambda: frame.active_view() is view, timeout=3)
    assert frame.active_view() is view
    assert line_col(view) == (2, 2)


def test_ctrl_o_returns_to_the_previous_tab(frame: Any) -> None:
    one = open_text(frame, "1\n2\n3\n4")
    type_keys(frame, "G")  # a jump in tab one, from line 1
    open_text(frame, "other")
    view = frame.active_view()
    if wx.Platform == "__WXMAC__":  # Vim's Ctrl: the physical Control key
        evt = wx.KeyEvent(wx.wxEVT_CHAR_HOOK)
        evt.SetKeyCode(ord("O"))
        evt.SetRawControlDown(True)
        evt.SetEventObject(view)
        view.ProcessWindowEvent(evt)
    else:
        press(frame, "o", ctrl=True)
    pump(lambda: frame.active_view() is one, timeout=2)
    assert frame.active_view() is one
    assert line_col(one)[0] == 0  # where the jump in tab one (G) started


def test_macro_replays_text_typed_in_insert_mode(frame: Any) -> None:
    view = open_text(frame, "a\nb\nc")
    type_keys(frame, "qq")
    assert "recording @q" in status(frame)
    type_keys(frame, "A")
    type_insert(view, "!;")
    press(frame, "", code=wx.WXK_ESCAPE)
    type_keys(frame, "jq")
    assert "recording" not in status(frame)
    assert view.GetText() == "a!;\nb\nc"
    type_keys(frame, "2@q")
    assert view.GetText() == "a!;\nb!;\nc!;"
    type_keys(frame, "u")  # the whole 2@q is one undo step
    assert view.GetText() == "a!;\nb\nc"


def test_macro_with_search_and_substitute(frame: Any) -> None:
    view = open_text(frame, "x = 1\ny = 2\nx = 3")
    type_keys(frame, "qa/x\n:s/x/z/\nq")
    assert view.GetText() == "x = 1\ny = 2\nz = 3"
    type_keys(frame, "@a")
    assert view.GetText() == "z = 1\ny = 2\nz = 3"


def test_marks_listing(frame: Any) -> None:
    open_text(frame, "alpha\nbeta")
    before = len(frame.views())
    type_keys(frame, "jmb:marks\n")
    pump(lambda: len(frame.views()) > before, timeout=2)
    listing = frame.active_view().GetText()
    assert " b      2" in listing and "beta" in listing
