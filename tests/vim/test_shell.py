""":!cmd, :{range}!filter, !{motion}, :r !cmd and :r file — the engine side (the glue runs
the command; here a fake result comes back through ``finish_shell``)."""

from __future__ import annotations

import pytest

from tests.vim.test_block_replace_format import feed
from tests.vim.test_engine import FakeBuffer
from vim.engine.core import Effects, Engine
from vim.engine.ex import Shell


def shell_of(eff: Effects) -> Shell:
    assert eff.shell is not None
    return eff.shell


def ask(text: str, typed: str, key: str = "") -> tuple[Engine, FakeBuffer, Effects]:
    buf = FakeBuffer(text)
    eng = Engine()
    eng.buffer_key = key
    return eng, buf, feed(eng, buf, typed)


def test_bang_shows_the_output() -> None:
    eng, buf, eff = ask("|x", ":!ls -l<CR>")
    assert eff.shell == Shell("show", "ls -l")
    one = eng.finish_shell(buf, shell_of(eff), 0, "total 0\n")
    assert one.message == "total 0" and one.show_text is None
    many = eng.finish_shell(buf, shell_of(eff), 0, "a\nb\n")
    assert many.show_text == ("Vim :!ls -l", "a\nb\n")
    failed = eng.finish_shell(buf, shell_of(eff), 2, "")
    assert failed.message == "shell returned 2"
    assert buf.content == "x"


def test_bang_expands_the_file_and_the_previous_command() -> None:
    eng, buf, eff = ask("|x", ":!wc %<CR>", key="/tmp/a b.txt")
    assert eff.shell is not None and eff.shell.command == 'wc "/tmp/a b.txt"'
    eff = feed(eng, buf, ":!! -l<CR>")
    assert eff.shell is not None and eff.shell.command == 'wc "/tmp/a b.txt" -l'
    eff = feed(eng, buf, ":!echo \\%\\!<CR>")
    assert eff.shell is not None and eff.shell.command == "echo %!"


@pytest.mark.parametrize(
    ("typed", "message"),
    [
        (":!<CR>", "E471: Argument required"),
        (":!!<CR>", "E34: No previous command"),
        (":!cat %<CR>", "E499: Empty file name for '%'"),
    ],
)
def test_bang_errors(typed: str, message: str) -> None:
    _, _, eff = ask("|x", typed, key="#3")
    assert eff.shell is None and eff.message == message


def test_filter_replaces_the_lines() -> None:
    eng, buf, eff = ask("|c\nb\na\nz", ":1,3!sort<CR>")
    req = shell_of(eff)
    assert req == Shell("filter", "sort", "c\nb\na\n", 0, 2)
    done = eng.finish_shell(buf, req, 0, "a\nb\nc\n")
    assert buf.shown() == "|a\nb\nc\nz"
    assert done.message == "3 lines filtered"


def test_filter_output_with_more_or_no_lines() -> None:
    eng, buf, eff = ask("a\n|b\nc", ":.!x<CR>")
    assert eff.shell is not None
    eng.finish_shell(buf, shell_of(eff), 0, "1\n2\n")
    assert buf.content == "a\n1\n2\nc"
    eng, buf, eff = ask("a\n|b\nc", ":.!x<CR>")
    assert eff.shell is not None
    eng.finish_shell(buf, shell_of(eff), 0, "")
    assert buf.content == "a\nc"
    eng, buf, eff = ask("a\n|b", ":.!x<CR>")  # the last line
    assert eff.shell is not None
    eng.finish_shell(buf, shell_of(eff), 0, "")
    assert buf.content == "a"


def test_filter_failure_or_changed_text_leaves_the_lines() -> None:
    eng, buf, eff = ask("|b\na", ":%!sort<CR>")
    assert eff.shell is not None
    done = eng.finish_shell(buf, shell_of(eff), 1, "sort: bad option\n")
    assert buf.content == "b\na" and done.message == "shell returned 1: sort: bad option"
    buf.content = "changed\na"
    done = eng.finish_shell(buf, shell_of(eff), 0, "a\nb\n")
    assert buf.content == "changed\na"
    assert done.message and "changed while the command ran" in done.message


def test_filter_in_crlf_buffer() -> None:
    buf = FakeBuffer("|b\na", eol="\r\n")
    eng = Engine()
    eff = feed(eng, buf, ":%!sort<CR>")
    assert eff.shell is not None and eff.shell.input == "b\r\na\r\n"
    eng.finish_shell(buf, shell_of(eff), 0, "a\r\nb\r\n")
    assert buf.content == "a\r\nb"


@pytest.mark.parametrize(
    ("text", "typed", "cmdline"),
    [
        ("|a\nb\nc", "!j", ".,.+1!"),
        ("|a\nb\nc", "!!", ".!"),
        ("|a\nb\nc", "2!!", ".,.+1!"),
        ("a\nb\n|c", "!k", ".,.+1!"),  # upward: the cursor goes to the range's first line
        ("|a\nb\n\nc", "!ap", ".,.+2!"),
        ("|a\nb\nc", "Vj!", "'<,'>!"),
    ],
)
def test_bang_operator_opens_the_command_line(text: str, typed: str, cmdline: str) -> None:
    eng, buf, _ = ask(text, typed)
    assert eng.mode == "cmdline" and eng.cmdline == cmdline
    if typed == "!k":
        assert eng.cursor(buf)[0] == 1


def test_bang_operator_then_filter() -> None:
    _, _, eff = ask("|b\na\nz", "!jsort<CR>")
    assert eff.shell == Shell("filter", "sort", "b\na\n", 0, 1)


def test_read_command_and_file() -> None:
    eng, buf, eff = ask("|a\nb", ":r !date<CR>")
    assert eff.shell == Shell("read", "date", first=0, last=0)
    eng.finish_shell(buf, shell_of(eff), 0, "today\n")
    assert buf.shown() == "a\n|today\nb"
    eng, buf, eff = ask("a\n|b", ":r notes.txt<CR>")
    assert eff.shell == Shell("read", None, first=1, last=1, path="notes.txt")
    eng.finish_shell(buf, shell_of(eff), 0, "one\ntwo")
    assert buf.content == "a\nb\none\ntwo"
    _, _, eff = ask("|a", ":r<CR>")
    assert eff.message == "E32: No file name"


def test_filter_moves_marks_with_the_lines() -> None:
    eng, buf, eff = ask("|x\ny\nz", "Gma:1!cat<CR>")
    assert eff.shell is not None
    eng.finish_shell(buf, shell_of(eff), 0, "1\n2\n")
    assert eng.get_mark("a") == ("", (3, 0))
