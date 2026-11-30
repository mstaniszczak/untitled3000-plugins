"""Key mappings (:map, :noremap, :unmap …), <Leader>, :let mapleader and the vimrc."""

from __future__ import annotations

import pytest

from tests.vim.test_block_replace_format import feed
from tests.vim.test_engine import FakeBuffer
from tests.vim.test_grammar import run
from tests.vim.test_shell import shell_of
from vim.engine.core import Engine, Shared, TextBuffer
from vim.engine.maps import Maps, notation, parse_keys


def engine_with(*lines: str) -> Engine:
    eng = Engine()
    assert eng.source_text("\n".join(lines)) == []
    return eng


@pytest.mark.parametrize(
    ("text", "keys"),
    [
        ("<Leader>w", ["\\", "w"]),
        ("<leader><cr><ESC><c-w>", ["\\", "<CR>", "<Esc>", "<C-w>"]),
        ("<Space><lt><Bar><Bslash>", [" ", "<", "|", "\\"]),
        ("<C-[>x<Nop>", ["<Esc>", "x"]),
        ("<Unknown>", list("<Unknown>")),
    ],
)
def test_parse_keys(text: str, keys: list[str]) -> None:
    assert parse_keys(text) == keys


def test_notation_round_trip() -> None:
    assert notation([" ", "<", "|", "<CR>", "a"]) == "<Space><lt><Bar><CR>a"


@pytest.mark.parametrize(
    ("lines", "text", "typed", "want"),
    [
        (["nnoremap Y y$"], "|abc def", "Yp", "aabc de|fbc def"),
        (["nmap <Space> l"], "|abc", "  x", "a|b"),
        (["nnoremap <Leader>d dd"], "|a\nb", "\\d", "|b"),
        (["let mapleader = ','", "nnoremap <leader>d dd"], "|a\nb", ",d", "|b"),
        (['let mapleader = "\\<Space>"', "nnoremap <Leader>x x"], "|ab", " x", "|b"),
        (["nnoremap j k", "nnoremap k j"], "a\n|b\nc", "j", "|a\nb\nc"),  # no recursion
        (["nmap Q dd", "nmap Z Q"], "|a\nb", "Z", "|b"),  # recursive
        (["nnoremap Q d"], "|abc def", "Qw", "|def"),  # a mapping to an operator
        (["onoremap w e"], "|abc def", "dw", "| def"),  # operator-pending
        (["xnoremap x d", "nnoremap x X"], "|abc", "vlx", "|c"),  # visual only
        (["nnoremap gl $"], "|abc", "gl", "ab|c"),
        (["nnoremap ii ix<Esc>"], "|ab", "ii", "|xab"),  # typed text in insert mode
        (["map ab abX<Esc>"], "|q", "ab", "qb|X"),  # a rhs starting with its lhs
        (["nnoremap x <Nop>"], "|ab", "x", "|ab"),
        (["nnoremap 3 x"], "|abcd", "3", "|bcd"),  # a mapped digit
        (["nnoremap fx x"], "|axb", "fx", "|xb"),  # f's char is never mapped (but fx is)
        (["nnoremap x X"], "a|bc", "fc", "ab|c"),
    ],
)
def test_mappings(lines: list[str], text: str, typed: str, want: str) -> None:
    eng = engine_with(*lines)
    assert run(text, typed, eng)[0] == want


def test_char_arguments_are_not_mapped() -> None:
    eng = engine_with("nnoremap x X")
    assert run("|abxc", "fx", eng)[0] == "ab|xc"
    assert run("|abc", "rx", eng)[0] == "|xbc"
    assert run("|abc", "mx'x", eng)[0] == "|abc"


def test_a_longer_lhs_waits_for_the_next_key() -> None:
    eng = engine_with("nnoremap ,a A!<Esc>", "nnoremap ,, x")
    buf = FakeBuffer("|abc")
    feed(eng, buf, ",")
    assert eng.pending == "," and buf.content == "abc"
    feed(eng, buf, "a")
    assert buf.content == "abc!" and eng.pending == ""


def test_an_exact_lhs_and_a_longer_one() -> None:
    eng = engine_with("nnoremap x X", "nnoremap xy dd")
    buf = FakeBuffer("a|bc\nd")
    feed(eng, buf, "x")
    assert buf.content == "abc\nd"  # waits: xy may come
    feed(eng, buf, "l")  # not y: x as mapped, then l
    assert buf.shown() == "b|c\nd"
    feed(eng, buf, "xy")
    assert buf.content == "d"


def test_unmatched_prefix_keys_run_as_typed() -> None:
    eng = engine_with("nnoremap dx dd")
    assert run("|abc def", "dw", eng)[0] == "|def"


def test_recursive_mapping_stops() -> None:
    eng = engine_with("nmap x y", "nmap y x")
    buf = FakeBuffer("|abc")
    eff = feed(eng, buf, "x")
    assert eff.message == "E223: Recursive mapping"
    assert buf.content == "abc"


def test_dot_repeats_the_mapped_change_once() -> None:
    eng = engine_with("nnoremap x dd", "nnoremap d x")
    assert run("|a\nb\nc", "x.", eng)[0] == "|c"


def test_normal_bang_skips_mappings() -> None:
    eng = engine_with("nnoremap x dd")
    assert run("|ab\nc", ":normal! x<CR>", eng)[0] == "|b\nc"
    assert run("|ab\nc", ":normal x<CR>", eng)[0] == "|c"


def test_macros_record_the_typed_keys() -> None:
    eng = engine_with("nnoremap x dd")
    shown, eng, _ = run("|a\nb\nc\nd", "qqxq@q", eng)
    assert shown == "|c\nd"
    assert eng.registers.get("q").text == "x"


def test_unmap_mapclear_and_errors() -> None:
    eng = engine_with("nnoremap x dd", "xnoremap x y")
    buf = FakeBuffer("|ab\nc")
    assert feed(eng, buf, ":nunmap x<CR>").message is None
    assert run("|ab", "x", eng)[0] == "|b"
    assert feed(eng, buf, ":nunmap x<CR>").message == "E31: No such mapping"
    feed(eng, buf, ":mapclear<CR>")
    assert not any(eng.shared.maps.tables.values())
    msg = feed(eng, buf, ":inoremap jk x<CR>").message
    assert msg and "insert and command-line mappings are not supported" in msg
    msg = feed(eng, buf, ":map! x y<CR>").message
    assert msg and "not supported" in msg
    errors = eng.source_text("nnoremap <expr> x y")
    assert len(errors) == 1 and "<expr> mappings are not supported" in errors[0]


def test_listing() -> None:
    eng = engine_with("nnoremap <Leader>w :w<CR>", "map Q gq", "xnoremap < <gv")
    buf = FakeBuffer("|x")
    eff = feed(eng, buf, ":map<CR>")
    assert eff.show_text is not None
    rows = eff.show_text[1].splitlines()
    assert "n  \\w              * :w<CR>" in rows
    assert "   Q                 gq" in rows
    assert "v  <lt>            * <lt>gv" in rows
    assert feed(eng, buf, ":nmap \\<CR>").message == "n  \\w              * :w<CR>"
    assert feed(eng, buf, ":omap z<CR>").message == "No mapping found"


def test_options_and_trailing_blanks() -> None:
    eng = engine_with("nnoremap <silent> <nowait> x dd", "nnoremap S :s/a/b/ ")
    m = eng.shared.maps.tables["n"][("x",)]
    assert m.nowait and m.rhs == ("d", "d")
    assert eng.shared.maps.tables["n"][("S",)].rhs[-1] == " "
    eng = engine_with("nnoremap <unique> x dd")
    assert eng.source_text("nnoremap <unique> x y") != []


def test_source_text_reports_what_it_cannot_do() -> None:
    eng = Engine()
    errors = eng.source_text(
        '" a comment\n\nset nocompatible\nsyntax on\nnnoremap Y y$\nlet g:foo = 1\n:set tw=60\n'
    )
    assert len(errors) == 3
    assert errors[0].startswith("line 3: set nocompatible")
    assert "E492" in errors[1]
    assert errors[2].startswith("line 6: let g:foo = 1")
    assert eng.options["textwidth"] == 60
    assert ("Y",) in eng.shared.maps.tables["n"]


def test_source_command_reads_through_the_glue() -> None:
    buf = FakeBuffer("|x")
    eng = Engine()
    eng.buffer_key = "/tmp/vimrc"
    eff = feed(eng, buf, ":so %<CR>")
    assert eff.shell is not None and eff.shell.kind == "source" and eff.shell.path == "/tmp/vimrc"
    done = eng.finish_shell(buf, shell_of(eff), 0, "nnoremap Y y$\n")
    assert done.message == "sourced /tmp/vimrc"
    done = eng.finish_shell(buf, shell_of(eff), 0, "bogus\n")
    assert done.message and "1 line(s) not supported" in done.message
    assert done.show_text is not None


def test_maps_are_shared_by_every_buffer() -> None:
    shared = Shared()
    Engine(shared=shared).source_text("nnoremap x dd")
    assert run("|a\nb", "x", Engine(shared=shared))[0] == "|b"


def test_text_buffer() -> None:
    buf = TextBuffer("ab\ncd")
    assert buf.line_count() == 2 and buf.line(1) == "cd" and buf.line_start(1) == 3
    buf.replace(0, 1, "X")
    assert buf.text() == "Xb\ncd" and isinstance(Maps(), Maps)
