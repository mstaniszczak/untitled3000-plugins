"""The outline of stylesheets (css/outline.py) and the scanner under it (css/scan.py)."""

from __future__ import annotations

import time

import pytest

from css import outline, scan

SCSS = """\
@use "sass:math";
$gap: 4px; // a comment { with a brace
:root { --brand: red; }
%card { padding: $gap; }
@mixin button($a, $b: 2) { color: red; }
@function double($n) { @return $n * 2; }
.btn {
  &-primary { @extend %card; @include button(1); }
  .x, .y { a: b }
  @media (min-width: 1px) { .z { a: b } }
  @include breakpoint(md) { .w { a: b } }
  font: { family: x; }
}
@keyframes spin { from { a: b } to { a: b } }
@if $a { .q { } } @else { .r { } }
"""


def _shape(nodes: list[outline.Node]) -> list:
    return [(n.kind, n.name, n.detail, _shape(n.children)) for n in nodes]


def test_scss_structure() -> None:
    assert _shape(outline.outline(SCSS)) == [
        ("variable", "$gap", "", []),
        ("class", ":root", "", [("variable", "--brand", "", [])]),
        ("class", "%card", "", []),
        ("method", "button", "($a, $b: 2)", []),
        ("function", "double", "($n)", []),
        (
            "class",
            ".btn",
            "",
            [
                ("class", "&-primary", "", []),
                ("class", ".x, .y", "", []),
                ("module", "@media (min-width: 1px)", "", [("class", ".z", "", [])]),
                ("class", ".w", "", []),  # the body of @include takes its place
            ],
        ),
        ("class", "@keyframes spin", "", []),  # its steps are not listed
        ("class", ".q", "", []),
        ("class", ".r", "", []),
    ]


def test_ranges_and_name_offsets_are_character_offsets() -> None:
    text = "/* ż */\n$gap: 4px;\n.btn { a: b }\n"
    var, rule = outline.outline(text)
    assert text[var.name_start : var.name_end] == "$gap"
    assert text[var.start : var.end] == "$gap: 4px;"
    assert text[rule.name_start : rule.name_end] == ".btn"
    assert text[rule.start : rule.end] == ".btn { a: b }"


def test_less_mixins_and_variables() -> None:
    text = "@color: red;\n.bordered(@w: 2px) { a: b }\n#header { .bordered(4px); color: @color; }\n"
    assert _shape(outline.outline(text)) == [
        ("variable", "@color", "", []),
        ("method", ".bordered", "(@w: 2px)", []),
        ("class", "#header", "", []),
    ]


def test_plain_css_has_no_line_comments() -> None:
    text = "a { background: url(//host/x.png) } // part of a selector\n.b { c: d }\n"
    assert [n.name for n in outline.outline(text, line_comments=False)] == [
        "a",
        "// part of a selector .b",
    ]
    assert [n.name for n in outline.outline(text)] == ["a", ".b"]


@pytest.mark.parametrize(
    "text",
    [
        "}}} a { b: c",
        "a { { { {",
        ".a { b: url(",
        "#{ #{ #{",
        '"unclosed { string',
        "/* never closed { ",
        "@mixin",
        "@media {",
        "$: 1; @: 2; --: 3;",
        "",
    ],
)
def test_broken_code_still_gives_an_outline(text: str) -> None:
    outline.outline(text)
    outline.outline(text, line_comments=False)
    scan.rules(text)


def test_an_unclosed_block_runs_to_the_end() -> None:
    text = ".a {\n  .b { c: d }\n"
    (a,) = outline.outline(text)
    assert a.end == len(text) and [c.name for c in a.children] == [".b"]


def test_nesting_is_cut_at_the_depth_limit() -> None:
    text = ".a { " * 5000 + "x: y;" + " }" * 5000
    nodes = outline.outline(text)
    depth, level = 0, nodes
    while level:
        depth += 1
        level = level[0].children
    assert depth <= scan.MAX_DEPTH
    assert len(scan.rules(text)) <= scan.MAX_RULES


def test_the_number_of_items_is_capped() -> None:
    text = "$a: 1;\n" * (outline.MAX_ITEMS + 500)
    assert len(outline.outline(text)) == outline.MAX_ITEMS


def test_a_long_selector_list_under_deep_parents_stays_bounded() -> None:
    selectors = ", ".join(f".c{i}" for i in range(5000))
    text = f"{selectors} {{ {selectors} {{ {selectors} {{ a: b }} }} }}"
    found = scan.rules(text)
    assert len(found) <= scan.MAX_RULES
    assert max(len(sel) for sel, _s, _e in found) <= scan.MAX_JOINED


def _seconds(fn, text: str) -> float:
    best = float("inf")
    for _ in range(2):
        t0 = time.perf_counter()
        fn(text)
        best = min(best, time.perf_counter() - t0)
    return best


@pytest.mark.parametrize(
    "unit",
    [
        ".a { b: c; $v: 1; }\n",
        "a { b: url(x\n",  # an unclosed url( on every line
        "#{ x\n",
        '"abc\\\n',
        "/* x */ // y\n",
        "{ ",
        "} ",
        "a, b, c, d, ",
        "&-x { ",
        "url(" * 4,
        "#{" * 4,
        "$a: " * 4,
    ],
)
def test_the_cost_grows_linearly_with_the_text(unit: str) -> None:
    """n against 4n of the same hostile unit: a quadratic scan would take 16 times as long
    (the bound is generous: 12 allows for timer noise at these sizes)."""
    small = unit * 5_000
    big = unit * 20_000
    for fn in (
        lambda t: outline.outline(t),
        lambda t: scan.rules(t),
        lambda t: scan.clean(t, line_comments=False),
    ):
        t1 = max(_seconds(fn, small), 0.002)
        t4 = _seconds(fn, big)
        assert t4 < t1 * 12, (unit, t1, t4)
