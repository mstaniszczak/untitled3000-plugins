"""The plugin inside the real editor (its test fixtures): installed into an isolated
U3K_HOME, keys sent through ``MainFrame._on_char_hook`` like real key presses.

Run from an editor checkout with its dev environment (wxPython, ``tests.ui.conftest``)::

    cd <editor checkout>
    uv run python -m pytest -c <this repo>/editor_tests/pytest.ini <this repo>/editor_tests
"""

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


def caret(view: Any) -> tuple[int, int]:
    pos = view.GetCurrentPos()
    line = view.LineFromPosition(pos)
    return line, pos - view.PositionFromLine(line)


def test_plugin_activates_and_registers_context_keys(frame: Any) -> None:
    rec = frame.app.plugins.records["vim"]
    assert rec.state == "active", frame.app.plugins.records
    view = frame.new_file()
    pump(lambda: False, timeout=0.05)
    keys = frame.context_keys()
    assert keys["vim.on"] is True and keys["vim.mode"] == "normal"
    assert view.GetCaretStyle() == 2  # block caret


def test_normal_mode_motions_and_insert(frame: Any) -> None:
    view = frame.new_file()
    view.SetText("hello world\nsecond line\nthird")
    view.GotoPos(0)
    pump(lambda: False, timeout=0.05)
    press(frame, "j")
    assert caret(view) == (1, 0)
    press(frame, "w")
    assert caret(view) == (1, 7)
    press(frame, "4", shift=True)  # $
    assert caret(view) == (1, 10)
    assert view.GetText() == "hello world\nsecond line\nthird"  # nothing typed into the text
    press(frame, "i")
    assert frame.context_keys()["vim.mode"] == "insert"
    assert view.GetCaretStyle() == 1
    view.AddText("XY")  # what typing does in insert mode (keys are not bound there)
    view.AddText("Z")
    press(frame, "", code=wx.WXK_ESCAPE)
    assert frame.context_keys()["vim.mode"] == "normal"
    assert view.GetText() == "hello world\nsecond linXYZe\nthird"
    assert caret(view) == (1, 12)  # Esc moves one left, onto the last typed char
    # the whole insert session is one undo step
    press(frame, "u")
    assert view.GetText() == "hello world\nsecond line\nthird"


def test_dd_p_and_undo(frame: Any) -> None:
    view = frame.new_file()
    view.SetText("a\nb\nc")
    view.GotoPos(0)
    pump(lambda: False, timeout=0.05)
    press(frame, "d")
    press(frame, "d")
    assert view.GetText() == "b\nc"
    press(frame, "p")
    assert view.GetText() == "b\na\nc"
    press(frame, "u")
    assert view.GetText() == "b\nc"
    press(frame, "u")
    assert view.GetText() == "a\nb\nc"
    press(frame, "r", ctrl=True)  # Ctrl+R = redo (on macOS Vim's Ctrl is super+r)
    if sys.platform != "darwin":
        assert view.GetText() == "b\nc"


def test_count_and_gg_G(frame: Any) -> None:
    view = frame.new_file()
    view.SetText("1\n2\n3\n4\n5")
    view.GotoPos(0)
    pump(lambda: False, timeout=0.05)
    press(frame, "3")
    press(frame, "j")
    assert caret(view) == (3, 0)
    press(frame, "g")
    press(frame, "g")
    assert caret(view) == (0, 0)
    press(frame, "g", shift=True)
    assert caret(view) == (4, 0)


def test_toggle_off_lets_keys_through(frame: Any) -> None:
    view = frame.new_file()
    view.SetText("abc")
    pump(lambda: False, timeout=0.05)
    assert frame.run_command("vim.toggle")
    assert frame.context_keys()["vim.on"] is False
    assert view.GetCaretStyle() == 1
    res = frame.resolver.feed("j", frame.context_keys())
    assert res.kind == "none"  # falls through to the editor widget


def test_key_log(frame: Any) -> None:
    view = frame.new_file()
    view.SetText("abc")
    pump(lambda: False, timeout=0.05)
    press(frame, "l")
    assert frame.run_command("vim.show_key_log")
    log = frame.active_view().GetText()
    assert "l" in log and "[normal]" in log


def test_unsupported_key_message(frame: Any) -> None:
    view = frame.new_file()
    view.SetText("abc")
    pump(lambda: False, timeout=0.05)
    press(frame, "q", shift=True)  # Q: no Ex mode here
    assert "not supported" in frame.status.GetStatusText(0)
    assert "not supported" in frame.ext.status.text("plugin:vim.mode")


def test_characters_do_not_leak_in_normal_mode(frame: Any) -> None:
    view = frame.new_file()
    view.SetText("abc")
    view.GotoPos(0)
    pump(lambda: False, timeout=0.05)
    type_char(view, "ą")  # an Option / AltGr letter in normal mode: swallowed
    assert view.GetText() == "abc"
    # typing in insert mode stays the editor's (ASCII: on Windows a synthesized EVT_CHAR
    # of a non-ASCII letter does not insert it the way a real key press does)
    press(frame, "i")
    type_char(view, "x")
    assert view.GetText() == "xabc"
    press(frame, "", code=wx.WXK_ESCAPE)
    assert frame.run_command("vim.toggle")  # off: typing works everywhere
    type_char(view, "z")
    assert "z" in view.GetText()


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS Control key")
def test_physical_control_reaches_vim_on_macos(frame: Any) -> None:
    view = frame.new_file()
    view.SetText("a\nb")
    view.GotoPos(0)
    pump(lambda: False, timeout=0.05)
    press(frame, "d")
    press(frame, "d")
    press(frame, "u")
    assert view.GetText() == "a\nb"
    # Control+R as wx 4.3 reports it on macOS: RawControlDown only, through the widget
    evt = wx.KeyEvent(wx.wxEVT_CHAR_HOOK)
    evt.SetKeyCode(ord("R"))
    evt.SetRawControlDown(True)
    evt.SetEventObject(view)
    view.ProcessWindowEvent(evt)
    pump(lambda: False, timeout=0.05)
    assert view.GetText() == "b"  # redo, not the plain 'r'


def test_diagnose_report(frame: Any) -> None:
    view = frame.new_file()
    view.SetText("abc")
    pump(lambda: False, timeout=0.05)
    press(frame, "l")
    assert frame.run_command("vim.diagnose")
    report = frame.active_view().GetText()
    assert "mode: normal" in report
    assert "status fields: mode='NORMAL'" in report
    assert "vim.ctrl on: abc" in report
    assert frame.context_keys()["vim.mode"] == "normal"
    assert "error" not in report, report


def status_field(frame: Any) -> str:
    st = frame.ext.status
    return st.text("plugin:vim.mode")


def test_status_field_shows_mode_and_pending_keys(frame: Any) -> None:
    view = frame.new_file()
    view.SetText("foo bar")
    view.GotoPos(0)
    pump(lambda: False, timeout=0.05)
    press(frame, "l")
    assert status_field(frame) == "NORMAL"
    # the plugin's field comes after the built-in ones (about 1000 px): it must have room
    # where the bar has some (a CI screen of 1024 px is too narrow to check).
    frame.SetSize((1700, 900))
    frame.SendSizeEvent()
    pump(lambda: False, timeout=0.05)
    bar = frame.status
    idx = frame.ext.status.index("plugin:vim.mode")
    fixed = sum(max(bar.GetStatusWidth(i), 0) for i in range(bar.GetFieldsCount()))
    if bar.GetClientSize().width >= fixed + 200:  # every fixed field fits, with gaps
        assert bar.GetFieldRect(idx).width > 100
    press(frame, "2")
    press(frame, "d")
    assert status_field(frame) == "NORMAL  2d"
    press(frame, "", code=wx.WXK_ESCAPE)
    press(frame, "i")
    assert status_field(frame) == "-- INSERT --"
    press(frame, "", code=wx.WXK_ESCAPE)
    press(frame, "v")
    assert status_field(frame) == "-- VISUAL --"


def test_operators_and_text_objects_with_real_keys(frame: Any) -> None:
    view = frame.new_file()
    view.SetText("call(a, b) next")
    view.GotoPos(6)  # on "a"
    pump(lambda: False, timeout=0.05)
    press(frame, "d")
    press(frame, "i")
    press(frame, "9", shift=True)  # (
    assert view.GetText() == "call() next"
    press(frame, "u")
    assert view.GetText() == "call(a, b) next"  # one undo step
    view.GotoPos(0)
    press(frame, "d")
    press(frame, "w")
    assert view.GetText() == "(a, b) next"
    press(frame, ".")
    assert view.GetText() == "a, b) next"


def test_visual_mode_selection_and_delete(frame: Any) -> None:
    view = frame.new_file()
    view.SetText("hello world")
    view.GotoPos(0)
    pump(lambda: False, timeout=0.05)
    press(frame, "v")
    press(frame, "e")
    assert view.GetSelectedText() == "hello"
    assert frame.context_keys()["vim.mode"] == "visual"
    press(frame, "d")
    assert view.GetText() == " world"
    assert frame.context_keys()["vim.mode"] == "normal"
    press(frame, "v", shift=True)  # V
    assert view.GetSelectedText() == " world"
    press(frame, "", code=wx.WXK_ESCAPE)
    assert view.GetSelectedText() == ""


def test_scroll_keeps_the_cursor_on_screen(frame: Any) -> None:
    view = frame.new_file()
    view.SetText("\n".join(f"line {i}" for i in range(300)))
    view.GotoPos(0)
    pump(lambda: False, timeout=0.05)
    if sys.platform != "darwin":
        press(frame, "d", ctrl=True)  # Ctrl-D: half a page
    else:  # Vim's Ctrl is the physical Control key there (RawControlDown)
        evt = wx.KeyEvent(wx.wxEVT_CHAR_HOOK)
        evt.SetKeyCode(ord("D"))
        evt.SetRawControlDown(True)
        evt.SetEventObject(view)
        view.ProcessWindowEvent(evt)
        pump(lambda: False, timeout=0.05)
    line = view.LineFromPosition(view.GetCurrentPos())
    assert line > 0
    first = view.GetFirstVisibleLine()
    assert first <= line < first + view.LinesOnScreen()


def test_search_highlights_and_n(frame: Any) -> None:
    view = frame.new_file()
    view.SetText("foo bar\nbar foo\nfoo")
    view.GotoPos(0)
    pump(lambda: False, timeout=0.05)
    type_keys(frame, "/fo")
    assert frame.ext.status.text("plugin:vim.cmdline") == "/fo▏"
    type_keys(frame, "o\n")
    assert view.GetCurrentPos() == 12  # "foo" on line 2
    assert frame.ext.status.text("plugin:vim.cmdline") == ""
    type_keys(frame, "n")
    assert view.GetCurrentPos() == 16
    type_keys(frame, ":noh\n")
    assert frame.context_keys()["vim.mode"] == "normal"


def test_command_line_substitute_and_undo(frame: Any) -> None:
    view = frame.new_file()
    view.SetText("a-b-c\nx-y")
    view.GotoPos(0)
    pump(lambda: False, timeout=0.05)
    type_keys(frame, ":")
    assert frame.context_keys()["vim.mode"] == "cmdline"
    type_keys(frame, "%s/-/+/g")
    assert frame.ext.status.text("plugin:vim.cmdline") == ":%s/-/+/g▏"
    type_keys(frame, "\n")
    assert view.GetText() == "a+b+c\nx+y"
    type_keys(frame, "u")
    assert view.GetText() == "a-b-c\nx-y"  # the whole :s is one undo step


def test_command_line_takes_polish_letters(frame: Any) -> None:
    view = frame.new_file()
    view.SetText("zolw")
    view.GotoPos(0)
    pump(lambda: False, timeout=0.05)
    type_keys(frame, ":s/o/")
    type_char(view, "ó")  # Option / AltGr letters come as EVT_CHAR
    type_keys(frame, "/\n")
    assert view.GetText() == "zólw"


def test_command_line_runs_editor_commands(frame: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    view = frame.new_file()
    view.SetText("x")
    pump(lambda: False, timeout=0.05)
    ran: list[str] = []
    real = frame.app.registry.execute

    def spy(cid: str, args: Any, ctx: Any) -> bool:
        ran.append(cid)
        if cid in ("file.save", "file.close"):
            return True  # don't open dialogs in the test
        return real(cid, args, ctx)

    monkeypatch.setattr(frame.app.registry, "execute", spy)
    type_keys(frame, ":w\n")
    pump(lambda: "file.save" in ran, timeout=1)
    assert "file.save" in ran
