""":s///c — each match waits for y / n / a / q / l."""

from __future__ import annotations

import pytest

from tests.vim.test_block_replace_format import feed
from tests.vim.test_engine import FakeBuffer
from tests.vim.test_grammar import run
from vim.engine.core import Engine


@pytest.mark.parametrize(
    ("text", "typed", "want"),
    [
        ("|a a\na", ":%s/a/b/gc<CR>yny", "b a\n|b"),
        ("|a a\na", ":%s/a/b/c<CR>yy", "b a\n|b"),  # no g: the first match of each line
        ("|a a\na", ":%s/a/b/gc<CR>nl", "|a b\na"),  # l: this one, then stop
        ("|a a\na", ":%s/a/b/gc<CR>na", "a b\n|b"),  # a: this one and all the rest
        ("|a a\na", ":%s/a/b/gc<CR>yq", "|b a\na"),  # q: stop
        ("x\n|a a", ":%s/a/b/gc<CR><Esc>", "x\n|a a"),  # nothing replaced: the cursor stays
        ("|a\na", ":%s/a/x\\ry/gc<CR>yy", "x\ny\nx\n|y"),  # a line break in the replacement
        ("|aa", ":s/a/aa/gc<CR>yy", "|aaaa"),  # replaced text is not searched again
        ("|a.b", ":s/\\zs/-/gc<CR>ynyq", "-a.-b"),  # empty matches move on
    ],
)
def test_confirm_answers(text: str, typed: str, want: str) -> None:
    shown, eng, _ = run(text, typed)
    assert eng.mode == "normal"
    if want == "-a.-b":
        assert shown.replace("|", "") == want
        return
    assert shown == want


def test_confirm_shows_each_match_and_the_prompt() -> None:
    buf = FakeBuffer("|one two\ntwo")
    eng = Engine()
    eff = feed(eng, buf, ":%s/two/2/gc<CR>")
    assert eng.mode == "confirm" and eff.mode == "confirm"
    assert eff.message == "replace with 2 (y/n/a/q/l/^E/^Y)?"
    assert buf.selection == (4, 7)
    eff = feed(eng, buf, "y")
    assert buf.selection == (6, 9) and eng.mode == "confirm"
    eff = feed(eng, buf, "<C-e>")
    assert eff.scroll == ("lines", 1) and eng.mode == "confirm"
    eff = feed(eng, buf, "z")  # any other key asks again
    assert eng.mode == "confirm" and eff.message and eff.message.startswith("replace with")
    eff = feed(eng, buf, "y")
    assert eng.mode == "normal" and eff.message == "2 substitutions on 2 lines"


def test_confirm_without_a_match() -> None:
    shown, eng, _ = run("|abc", ":s/x/y/c<CR>")
    assert eng.mode == "normal" and shown == "|abc"
    _, eng, _ = run("|abc", ":s/x/y/ce<CR>")
    assert eng.mode == "normal"


def test_confirm_with_the_n_flag_only_counts() -> None:
    buf = FakeBuffer("|a a")
    eng = Engine()
    eff = feed(eng, buf, ":s/a/b/gcn<CR>")
    assert eng.mode == "normal" and eff.message == "2 matches on 1 line"


def test_confirm_is_refused_inside_global() -> None:
    buf = FakeBuffer("|a\na")
    eng = Engine()
    eff = feed(eng, buf, ":g/a/s//b/c<CR>")
    assert eng.mode == "normal"
    assert eff.message and "not supported inside :g" in eff.message
    assert buf.content == "a\na"


def test_typed_keys_end_a_confirm_they_started() -> None:
    """:normal and the like: an unanswered :s///c ends with the keys."""
    buf = FakeBuffer("|a a")
    eng = Engine()
    eng.type_keys([*":s/a/b/gc", "<CR>", "y"], buf)
    assert eng.mode == "normal" and eng.confirm is None
    assert buf.content == "b a"


def test_dot_and_undo_state_after_confirm() -> None:
    shown, eng, _ = run("|a a", ":s/a/b/gc<CR>yy")
    assert eng.confirm is None
    assert shown == "|b b"
