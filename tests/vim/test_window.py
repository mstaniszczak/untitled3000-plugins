"""CTRL-W window commands and :split / :vsplit / :only / :wincmd (a Vim window is a tab group)."""

from __future__ import annotations

import pytest

from tests.vim.test_block_replace_format import feed
from tests.vim.test_engine import FakeBuffer
from vim.engine.core import Engine


@pytest.mark.parametrize(
    ("typed", "commands", "window"),
    [
        ("<C-w>v", ["view.split_right"], None),
        ("<C-w>s", ["view.split_down"], None),
        ("<C-w><C-s>", ["view.split_down"], None),
        ("<C-w>o", ["view.unsplit_all"], None),
        ("<C-w>q", ["file.close"], None),
        ("<C-w>n", ["file.new", "view.split_down"], None),
        ("<C-w>w", [], "next"),
        ("<C-w><C-w>", [], "next"),
        ("<C-w>W", [], "prev"),
        ("<C-w>p", [], "last"),
        ("<C-w>h", [], "left"),
        ("<C-w><C-l>", [], "right"),
        ("<C-w><Down>", [], "down"),
        ("<C-w>t", [], "top"),
        (":vs<CR>", ["view.split_right"], None),
        (":sp<CR>", ["view.split_down"], None),
        (":only<CR>", ["view.unsplit_all"], None),
        (":close<CR>", ["file.close"], None),
        (":vnew<CR>", ["file.new", "view.split_right"], None),
        (":wincmd k<CR>", [], "up"),
    ],
)
def test_window_commands(typed: str, commands: list[str], window: str | None) -> None:
    eff = feed(Engine(), FakeBuffer("|x"), typed)
    assert eff.commands == commands and eff.window == window


def test_unknown_window_command_and_pending_display() -> None:
    eng = Engine()
    buf = FakeBuffer("|x")
    feed(eng, buf, "<C-w>")
    assert eng.pending == "<C-w>"
    eff = feed(eng, buf, "z")
    assert eff.commands == [] and eff.window is None
    assert feed(eng, buf, ":wincmd<CR>").message == "E471: Argument required"
    assert feed(eng, buf, ":wincmd x<CR>").message == "CTRL-W x is not supported"


def test_window_command_through_a_mapping() -> None:
    eng = Engine()
    eng.source_text("nnoremap <C-h> <C-w>h")
    eff = feed(eng, FakeBuffer("|x"), "<C-h>")
    assert eff.window == "left"
