""":s///c, :! / filters / :r !, mappings and the vimrc, CTRL-W between tab groups — in the
real editor (shell commands run through ``ctx.run_async``)."""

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


def open_text(frame: Any, text: str, pos: int = 0) -> Any:
    view = frame.new_file()
    view.SetText(text)
    view.GotoPos(pos)
    pump(lambda: False, timeout=0.05)
    return view


def ctrl(frame: Any, letter: str) -> None:
    frame.run_command(
        "vim.feed", {"key": f"{'super' if sys.platform == 'darwin' else 'ctrl'}+{letter}"}
    )
    pump(lambda: False, timeout=0.02)


def text_of(view: Any) -> str:
    return view.GetText().replace("\r\n", "\n")


def test_substitute_confirm_is_one_undo_step(frame: Any) -> None:
    view = open_text(frame, "a a\na")
    type_keys(frame, ":%s/a/b/gc\n")
    assert frame.context_keys()["vim.mode"] == "confirm"
    assert frame.ext.status.text("plugin:vim.mode").startswith("replace with b (y/n/a/q/l")
    assert (view.GetSelectionStart(), view.GetSelectionEnd()) == (0, 1)
    type_keys(frame, "yny")
    assert text_of(view) == "b a\nb"
    assert frame.context_keys()["vim.mode"] == "normal"
    type_keys(frame, "u")
    assert text_of(view) == "a a\na"


def test_filter_through_a_shell_command(frame: Any) -> None:
    view = open_text(frame, "c\nb\na")
    type_keys(frame, ":%!sort\n")
    assert pump(lambda: text_of(view) == "a\nb\nc", timeout=15)
    type_keys(frame, "u")
    assert text_of(view) == "c\nb\na"


def test_read_and_show_command_output(frame: Any) -> None:
    view = open_text(frame, "x")
    type_keys(frame, ":r !echo hi\n")
    assert pump(lambda: text_of(view).rstrip() == "x\nhi", timeout=15)
    type_keys(frame, ":!echo hello\n")
    assert pump(lambda: frame.ext.status.text("plugin:vim.mode").strip() == "hello", timeout=15)


def test_mapping_typed_on_the_command_line(frame: Any) -> None:
    view = open_text(frame, "one\ntwo")
    type_keys(frame, ":nnoremap Q dd\n")
    type_keys(frame, "Q")
    assert text_of(view) == "two"


def test_vimrc_is_loaded(frame: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    (tmp_path / ".u3kvimrc").write_text(
        '" my vimrc\nlet mapleader = ","\nnnoremap <Leader>d dd\nsyntax on\n', encoding="utf-8"
    )
    view = open_text(frame, "one\ntwo")
    frame.run_command("vim.reload_vimrc")
    # read in the background; "syntax on" is reported in the status bar when it is done
    assert pump(lambda: "vimrc: 1 line(s)" in frame.status.GetStatusText(0), timeout=10)
    type_keys(frame, ",d")
    assert pump(lambda: text_of(view) == "two", timeout=5)


def test_split_and_only_with_tab_groups(frame: Any) -> None:
    open_text(frame, "left")
    open_text(frame, "right")
    nb = frame.notebook
    right = nb.GetCurrentPage()
    type_keys(frame, ":vs\n")
    assert pump(lambda: nb.group_count() == 2)
    assert nb.group_of(right) == nb.active_group()

    def window(key: str) -> None:
        ctrl(frame, "w")
        type_keys(frame, key)

    window("h")
    assert pump(lambda: nb.group_of(right) != nb.active_group())
    window("h")  # nothing on the left: stays
    assert nb.group_of(right) != nb.active_group()
    window("l")
    assert pump(lambda: nb.group_of(right) == nb.active_group())
    window("p")  # the group active before
    assert pump(lambda: nb.group_of(right) != nb.active_group())
    window("W")  # previous in order, wrapping around
    assert pump(lambda: nb.group_of(right) == nb.active_group())
    window("t")
    assert pump(lambda: nb.group_of(right) != nb.active_group())
    window("b")
    assert pump(lambda: nb.group_of(right) == nb.active_group())
    type_keys(frame, ":only\n")
    assert pump(lambda: nb.group_count() == 1)
    press(frame, "", code=27)
