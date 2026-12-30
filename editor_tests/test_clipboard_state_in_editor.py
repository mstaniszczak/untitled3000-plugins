"""The system clipboard registers and what is remembered between sessions — in the real
editor (``ctx.clipboard``, ``ctx.storage``)."""

from __future__ import annotations

from typing import Any

import pytest
import wx
from conftest import pump, type_keys
from untitled3000 import api

pytestmark = pytest.mark.skipif(
    not hasattr(api, "PluginApiDeprecationWarning"),
    reason='vim declares "api": 2 and needs editor 0.11.0',
)


def open_text(frame: Any, text: str) -> Any:
    view = frame.new_file()
    view.SetText(text)
    view.GotoPos(0)
    pump(lambda: False, timeout=0.05)
    return view


def text_of(view: Any) -> str:
    return view.GetText().replace("\r\n", "\n")


def clipboard_text() -> str | None:
    clip = wx.TheClipboard
    if not clip.Open():
        return None
    try:
        data = wx.TextDataObject()
        return data.GetText() if clip.GetData(data) else None
    finally:
        clip.Close()


def set_clipboard(text: str) -> None:
    clip = wx.TheClipboard
    assert clip.Open()
    try:
        clip.SetData(wx.TextDataObject(text))
        clip.Flush()
    finally:
        clip.Close()


def test_plus_register_is_the_system_clipboard(frame: Any) -> None:
    view = open_text(frame, "alpha beta")
    type_keys(frame, '"+yiw')
    assert clipboard_text() == "alpha"
    set_clipboard("gamma")
    type_keys(frame, 'w"+P')
    assert text_of(view) == "alpha gammabeta"


def test_unnamedplus(frame: Any) -> None:
    view = open_text(frame, "one\ntwo")
    type_keys(frame, ":set cb=unnamedplus\n")
    type_keys(frame, "yy")
    assert clipboard_text() in ("one\n", "one\r\n")
    set_clipboard("X")
    type_keys(frame, "jp")
    assert text_of(view) == "one\ntXwo"
    type_keys(frame, ":set cb=\n")


def test_registers_and_substitute_survive_a_reload(frame: Any) -> None:
    open_text(frame, "keep me")
    type_keys(frame, '"ayiw:s/keep/kept/\n')
    # a new plugin instance (Plugins: Reload Plugin): fresh registers, read from storage
    assert frame.app.plugins.reload("vim")
    pump(lambda: False, timeout=0.1)
    view = open_text(frame, "x")
    type_keys(frame, '"ap')
    assert text_of(view) == "xkeep"
    type_keys(frame, "&")  # the last substitute came back too
    assert text_of(view) == "xkept"
