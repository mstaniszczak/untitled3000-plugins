"""Visual block (one editor selection per line), replace mode (the editor's overtype), gq,
and a macro that stops at a failing motion — in the real editor."""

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


def open_text(frame: Any, text: str, pos: int = 0) -> Any:
    view = frame.new_file()
    view.SetText(text)
    view.GotoPos(pos)
    pump(lambda: False, timeout=0.05)
    return view


def ctrl_v(frame: Any) -> None:
    """Vim's Ctrl-V (on Windows / Linux off by default: the editor's paste keeps it)."""
    frame.run_command("vim.feed", {"key": "super+v" if sys.platform == "darwin" else "ctrl+v"})
    pump(lambda: False, timeout=0.02)


def selections(view: Any) -> list[tuple[int, int]]:
    out = []
    for i in range(view.GetSelections()):
        a, c = view.GetSelectionNStart(i), view.GetSelectionNEnd(i)
        out.append((a, c))
    return sorted(out)


def test_block_selection_and_delete(frame: Any) -> None:
    view = open_text(frame, "abcd\nefgh\nijkl")
    type_keys(frame, "l")
    ctrl_v(frame)
    type_keys(frame, "jjl")
    assert frame.context_keys()["vim.mode"] == "visual_block"
    assert frame.ext.status.text("plugin:vim.mode") == "-- VISUAL BLOCK --"
    assert selections(view) == [(1, 3), (6, 8), (11, 13)]
    type_keys(frame, "d")
    assert view.GetText() == "ad\neh\nil"
    type_keys(frame, "u")
    assert view.GetText() == "abcd\nefgh\nijkl"


def test_block_insert_types_on_every_line(frame: Any) -> None:
    view = open_text(frame, "one\ntwo\nsix")
    ctrl_v(frame)
    type_keys(frame, "jjI")
    assert frame.context_keys()["vim.mode"] == "insert"
    for ch in "# ":
        type_char(view, ch)  # typed by the editor itself
    press(frame, "", code=wx.WXK_ESCAPE)
    assert view.GetText() == "# one\n# two\n# six"


def test_replace_mode_overwrites(frame: Any) -> None:
    view = open_text(frame, "abcdef")
    type_keys(frame, "R")
    assert frame.ext.status.text("plugin:vim.mode") == "-- REPLACE --"
    assert view.GetOvertype()
    for ch in "XY":
        type_char(view, ch)
    press(frame, "", code=wx.WXK_ESCAPE)
    assert not view.GetOvertype()
    assert view.GetText() == "XYcdef"
    type_keys(frame, "u")
    assert view.GetText() == "abcdef"


def test_gq_reflows_a_comment(frame: Any) -> None:
    view = open_text(frame, "# alpha beta gamma delta epsilon\nx = 1")
    type_keys(frame, ":set tw=20\ngqq")
    assert view.GetText() == "# alpha beta gamma\n# delta epsilon\nx = 1"


def test_macro_stops_at_the_last_line(frame: Any) -> None:
    view = open_text(frame, "a1\na2\na3")
    type_keys(frame, "qqxjq9@q")
    assert view.GetText() == "1\n2\n3"
