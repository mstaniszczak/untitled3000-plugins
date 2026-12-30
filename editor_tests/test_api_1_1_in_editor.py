"""What the plugin does through plugin API 1.1, in the real editor: block caret and overtype,
undo of an insert session, typed text (Option / AltGr letters, dead keys), scrolling and
what the editor gets back when the plugin is switched off.

Run from an editor checkout (see ``test_vim_in_editor``)."""

from __future__ import annotations

import sys
from typing import Any

import pytest
import wx
from conftest import press, pump, type_char, type_keys
from untitled3000 import api

pytestmark = pytest.mark.skipif(
    not hasattr(api, "PluginApiDeprecationWarning"),
    reason='vim declares "api": 2 and needs editor 0.11.0',
)

CARET_LINE = 1  # SC_CARETSTYLE_LINE
CARET_BLOCK = 2  # SC_CARETSTYLE_BLOCK
FIELDS = ("plugin:vim.mode", "plugin:vim.cmdline")


def esc(frame: Any) -> None:
    press(frame, "", code=wx.WXK_ESCAPE)


def ctrl(frame: Any, view: Any, ch: str) -> None:
    """Vim's Ctrl+``ch``: the physical Control key on macOS, Ctrl elsewhere."""
    if sys.platform != "darwin":
        press(frame, ch, ctrl=True)
        return
    evt = wx.KeyEvent(wx.wxEVT_CHAR_HOOK)
    evt.SetKeyCode(ord(ch.upper()))
    evt.SetRawControlDown(True)
    evt.SetEventObject(view)
    view.ProcessWindowEvent(evt)
    pump(lambda: False, timeout=0.05)


def new_view(frame: Any, text: str, pos: int = 0) -> Any:
    view = frame.new_file()
    view.SetText(text)
    view.GotoPos(pos)
    pump(lambda: False, timeout=0.05)
    press(frame, "l")  # the plugin takes the view: normal mode
    view.GotoPos(pos)
    return view


def mode_text(frame: Any) -> str:
    return frame.ext.status.text(FIELDS[0])


def test_block_caret_outside_insert_and_overtype_in_replace(frame: Any) -> None:
    view = new_view(frame, "abcdef")
    assert view.GetCaretStyle() == CARET_BLOCK
    press(frame, "i")
    assert view.GetCaretStyle() == CARET_LINE
    assert not view.GetOvertype()
    esc(frame)
    assert view.GetCaretStyle() == CARET_BLOCK
    press(frame, "r", shift=True)  # R
    assert view.GetCaretStyle() == CARET_LINE
    assert view.GetOvertype()
    type_char(view, "X")
    type_char(view, "Y")
    assert view.GetText() == "XYcdef"
    esc(frame)
    assert not view.GetOvertype()
    assert view.GetCaretStyle() == CARET_BLOCK
    press(frame, "v")
    assert view.GetCaretStyle() == CARET_BLOCK


def test_a_new_tab_gets_its_own_mode_and_caret(frame: Any) -> None:
    first = new_view(frame, "one")
    press(frame, "i")
    assert frame.context_keys()["vim.mode"] == "insert"
    second = new_view(frame, "two")  # activating the new tab ends the first insert session
    assert frame.context_keys()["vim.mode"] == "normal"
    assert second.GetCaretStyle() == CARET_BLOCK
    assert first.GetCaretStyle() == CARET_BLOCK
    assert mode_text(frame) == "NORMAL"


def test_an_insert_session_is_one_undo_step(frame: Any) -> None:
    view = new_view(frame, "abc")
    press(frame, "i")
    for ch in "xyz":
        type_char(view, ch)
    type_char(view, "w")
    esc(frame)
    assert view.GetText() == "xyzwabc"
    press(frame, "u")
    assert view.GetText() == "abc"  # all of it, in one step
    ctrl(frame, view, "r")
    assert view.GetText() == "xyzwabc"


def test_dot_repeats_an_insert_and_a_macro_replays_it(frame: Any) -> None:
    view = new_view(frame, "a\nb\nc")
    press(frame, "a", shift=True)  # A
    type_char(view, "!")
    esc(frame)
    press(frame, "j")
    type_keys(frame, ".")
    assert view.GetText() == "a!\nb!\nc"
    type_keys(frame, "qq")
    assert "recording @q" in mode_text(frame)
    type_keys(frame, "j")
    press(frame, "a", shift=True)
    type_char(view, "?")
    esc(frame)
    type_keys(frame, "q")
    assert "recording" not in mode_text(frame)
    view.GotoPos(0)
    type_keys(frame, "@q")
    assert view.GetText().splitlines()[1].endswith("!?")
    press(frame, "u")  # the macro is one undo step: its `?` is gone, the `.` repeat stays
    assert view.GetText().splitlines()[1] == "b!"


def test_option_letters_in_normal_mode_insert_nothing(frame: Any) -> None:
    view = new_view(frame, "abc")
    for ch in "ąęśł":  # Option (macOS) / AltGr letters
        type_char(view, ch)
    assert view.GetText() == "abc"
    assert frame.context_keys()["vim.mode"] == "normal"
    press(frame, "v")
    type_char(view, "å")
    assert view.GetText() == "abc"
    esc(frame)
    press(frame, "i")  # insert mode: the editor takes the letters
    type_char(view, "q")
    assert view.GetText() == "qabc"


def option_letter(frame: Any, view: Any, key: str, produced: str) -> None:
    """Option+``key`` as macOS delivers it: the key hook with Alt down (the frame routes it
    first), then the character ``produced`` as ``EVT_CHAR`` on the editor."""
    hook = wx.KeyEvent(wx.wxEVT_CHAR_HOOK)
    hook.SetKeyCode(ord(key.upper()))
    hook.SetUnicodeKey(ord(produced))
    hook.SetAltDown(True)
    hook.SetEventObject(view)
    frame._on_char_hook(hook)
    type_char(view, produced)
    pump(lambda: False, timeout=0.02)


def test_option_letter_key_events_insert_nothing_and_work_in_f_t_r(frame: Any) -> None:
    view = new_view(frame, "aåb åc")
    option_letter(frame, view, "a", "å")  # Option+A in normal mode
    assert view.GetText() == "aåb åc"
    assert frame.context_keys()["vim.mode"] == "normal"
    type_keys(frame, "f")
    option_letter(frame, view, "a", "å")  # f + Option+A: on the first å
    assert view.GetColumn(view.GetCurrentPos()) == 1
    type_keys(frame, "r")
    option_letter(frame, view, "a", "å")  # r + Option+A replaces the å by å
    type_keys(frame, "t")
    option_letter(frame, view, "a", "å")  # t: before the next one
    assert view.GetColumn(view.GetCurrentPos()) == 3
    assert view.GetText() == "aåb åc"
    type_keys(frame, ":")
    option_letter(frame, view, "a", "å")
    assert frame.ext.status.text(FIELDS[1]) == ":å▏"
    esc(frame)


def test_dead_key_compositions_are_swallowed_in_normal_mode(frame: Any) -> None:
    view = new_view(frame, "abc")
    for ch in "éñü":  # what a dead key + letter delivers
        type_char(view, ch)
    assert view.GetText() == "abc"


def test_option_letters_on_the_command_line_and_in_a_search(frame: Any) -> None:
    view = new_view(frame, "zażółć\nfoo")
    type_keys(frame, ":")
    for ch in "s/ż/ó":
        type_char(view, ch)
    assert frame.ext.status.text(FIELDS[1]) == ":s/ż/ó▏"
    assert view.GetText() == "zażółć\nfoo"  # nothing leaked into the text
    esc(frame)
    assert frame.ext.status.text(FIELDS[1]) == ""
    type_keys(frame, "/")
    type_char(view, "ł")
    assert frame.ext.status.text(FIELDS[1]) == "/ł▏"
    esc(frame)


def test_f_t_r_take_option_letters(frame: Any) -> None:
    view = new_view(frame, "zażółć gęślą")
    col = lambda: view.GetColumn(view.GetCurrentPos())  # noqa: E731
    type_keys(frame, "f")
    type_char(view, "ó")  # f + an Option letter
    assert col() == 3
    type_keys(frame, "0")
    type_keys(frame, "t")
    type_char(view, "ć")  # t: up to before it
    assert col() == 4
    type_keys(frame, "0")
    type_keys(frame, "r")
    type_char(view, "ą")  # r + an Option letter replaces the character
    assert view.GetText() == "ąażółć gęślą"
    assert frame.context_keys()["vim.mode"] == "normal"


def test_scroll_commands_move_the_view_not_only_the_cursor(frame: Any) -> None:
    view = new_view(frame, "\n".join(f"line {i}" for i in range(400)))
    view.GotoPos(view.PositionFromLine(100))
    pump(lambda: False, timeout=0.05)
    page = view.LinesOnScreen()
    type_keys(frame, "zt")
    assert view.GetFirstVisibleLine() == 100
    type_keys(frame, "zz")
    assert abs(view.GetFirstVisibleLine() - (100 - page // 2)) <= 1
    type_keys(frame, "zb")
    assert view.GetFirstVisibleLine() + page - 1 >= 100 >= view.GetFirstVisibleLine()
    assert view.LineFromPosition(view.GetCurrentPos()) == 100  # zt / zz / zb keep the cursor
    first = view.GetFirstVisibleLine()
    ctrl(frame, view, "e")
    assert view.GetFirstVisibleLine() == first + 1
    ctrl(frame, view, "y")
    assert view.GetFirstVisibleLine() == first
    line = view.LineFromPosition(view.GetCurrentPos())
    ctrl(frame, view, "d")
    moved = view.LineFromPosition(view.GetCurrentPos())
    assert moved > line
    assert view.GetFirstVisibleLine() <= moved < view.GetFirstVisibleLine() + page
    ctrl(frame, view, "u")
    assert view.LineFromPosition(view.GetCurrentPos()) == line
    ctrl(frame, view, "f")
    assert view.LineFromPosition(view.GetCurrentPos()) > line + page // 2
    ctrl(frame, view, "b")
    first = view.GetFirstVisibleLine()
    now = view.LineFromPosition(view.GetCurrentPos())
    assert first <= now < first + page


def field_names(frame: Any) -> list[str]:
    return [f.name for f in frame.ext.status.fields]


def test_switching_the_plugin_off_gives_the_editor_back(frame: Any) -> None:
    view = new_view(frame, "abc")
    press(frame, "v")
    assert view.GetCaretStyle() == CARET_BLOCK
    assert all(name in field_names(frame) for name in FIELDS)
    assert frame.context_keys().get("vim.on") is True
    frame.app.plugins.disable("vim")
    pump(lambda: False, timeout=0.1)
    assert view.GetCaretStyle() == CARET_LINE
    assert not view.GetOvertype()
    keys = frame.context_keys()
    assert "vim.on" not in keys and "vim.mode" not in keys
    assert not any(name in field_names(frame) for name in FIELDS)
    esc(frame)  # not Vim's any more
    type_char(view, "x")  # nothing swallows typing
    assert "x" in view.GetText()
