"""Putting over a visual block (and P keeping the register in visual mode)."""

from __future__ import annotations

import pytest

from tests.vim.test_grammar import run


@pytest.mark.parametrize(
    ("text", "typed", "want"),
    [
        # a one-line characterwise register: on every line of the block
        ("|X\nab12\ncd34", "yljll<C-v>jlp", "X\nab|X\ncdX"),
        # a short line that does not reach the block is left alone
        ("|X\nab12\nc\nef56", "yljll<C-v>jjlp", "X\nab|X\nc\nefX"),
        # a blockwise register: as a block at the corner
        ("|ab\ncd\n1234\n5678", "<C-v>jlyjjl<C-v>jlp", "ab\ncd\n1|ab4\n5cd8"),
        # a linewise register: below the block
        ("|new\nab12\ncd34", "yyjll<C-v>jlp", "new\nab\ncd\n|new"),
        # a count repeats the text
        ("|X\nab12\ncd34", "yljll<C-v>jl2p", "X\nab|XX\ncdXX"),
    ],
)
def test_put_over_block(text: str, typed: str, want: str) -> None:
    assert run(text, typed)[0] == want


def test_p_over_block_keeps_the_deleted_block_and_P_keeps_the_register() -> None:
    _, eng, _ = run("|X\nab12\ncd34", "yljll<C-v>jlp")
    reg = eng.registers.get('"')
    assert reg.block and reg.text == "12\n34"
    _, eng, _ = run("|X\nab12\ncd34", "yljll<C-v>jlP")
    reg = eng.registers.get('"')
    assert not reg.block and reg.text == "X"


def test_P_in_visual_mode_keeps_the_register() -> None:
    shown, eng, _ = run("|one two", "yiwwviwP")
    assert shown == "one on|e"
    assert eng.registers.get('"').text == "one"
    shown, eng, _ = run("|one two", "yiwwviwp")
    assert eng.registers.get('"').text == "two"


def test_put_over_block_with_an_empty_register() -> None:
    shown, eng, _ = run("|ab\ncd", "<C-v>jp")
    assert eng.mode == "normal"
    assert shown == "|ab\ncd"
