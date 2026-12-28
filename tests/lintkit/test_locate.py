"""Lines and columns of a report as offsets, and offsets after an edit."""

from __future__ import annotations

import re

import pytest

from shared.lintkit.locate import Lines, Shift

BREAKS = re.compile("\r\n|[\n\r]")


def under(
    text: str, line: int, col: int, end_line: int | None = None, end_col: int | None = None
) -> str | None:
    span = Lines(text, BREAKS).span(line, col, end_line, end_col)
    return None if span is None else text[slice(*span)]


def test_a_range_on_one_line() -> None:
    assert under("let a = 1;\r\nif (a == b) {}\r\n", 2, 7, 2, 9) == "=="


def test_columns_count_utf16_units() -> None:
    assert under('s="\U0001f600ż"; y', 1, 10, 1, 11) == "y"


def test_a_long_range_ends_with_its_first_line() -> None:
    assert under("function f() {\n  x;\n}\n", 1, 1, 3, 2) == "function f() {"


def test_without_a_range_the_word_or_the_character_is_marked() -> None:
    assert under("a { color: #ggg; }", 1, 5) == "color"
    assert under("a = (;", 1, 5) == "("


def test_the_end_of_a_line_marks_the_character_before_it() -> None:
    assert under("let a\nb", 1, 6) == "a"
    assert under("let a", 9, 9) == "a"  # past the end of the text
    assert under("a\n\nb", 2, 1) is None  # an empty line: nothing to underline


@pytest.mark.parametrize(
    ("new", "want"),
    [
        ("one two three", "two"),
        ("zero one two three", "two"),  # typed before
        ("one two three four", "two"),  # typed after
        ("one tXwo three", None),  # typed inside
        ("", None),
    ],
)
def test_a_place_follows_the_edits(new: str, want: str | None) -> None:
    span = Shift("one two three", new)(4, 7)
    assert (None if span is None else new[slice(*span)]) == want


def test_repeated_text_does_not_confuse_the_shift() -> None:
    assert Shift("aaaa", "aaaaaa")(0, 1) == (0, 1)
    assert Shift("aaaaaa", "aaaa")(0, 1) == (0, 1)
