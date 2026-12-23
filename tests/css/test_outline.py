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
    """n against 8n of the same hostile unit: linear is 8 times as long, a quadratic scan 64
    times; the limit (32 times, from a floor of 20 ms) only separates the two, so it holds on a
    slow or busy machine."""
    small = unit * 2_500
    big = unit * 20_000
    for fn in (
        lambda t: outline.outline(t),
        lambda t: scan.rules(t),
        lambda t: scan.clean(t, line_comments=False),
    ):
        t1 = max(_seconds(fn, small), 0.02)
        t4 = _seconds(fn, big)
        assert t4 < t1 * 32, (unit, t1, t4)


def test_less_interpolation_does_not_split_blocks() -> None:
    text = (
        '@p: btn;\n.@{p}-btn { @{p}-color: red; a: ~"@{x}"; }\n@{sel} { b: c }\n.after { d: e }\n'
    )
    assert _shape(outline.outline(text, line_comments=True)) == [
        ("variable", "@p", "", []),
        ("class", ".@{p}-btn", "", []),
        ("class", "@{sel}", "", []),
        ("class", ".after", "", []),
    ]


def test_names_and_details_are_the_text_as_written() -> None:
    text = (
        '@mixin m($a: "x") { a: b }\n'
        'input[type="text"] { a: b }\n'
        ".col-#{$i} .x { a: b }\n"
        ".card { &__title-#{$card-gap} { a: b } }\n"
        "#{$sel} { a: b }\n"
        "/* c */ .after { a: b }\n"
    )
    shape = _shape(outline.outline(text))
    assert shape[0] == ("method", "m", '($a: "x")', [])
    assert [s[1] for s in shape[1:]] == [
        'input[type="text"]',
        ".col-#{$i} .x",
        ".card",
        "#{$sel}",
        ".after",
    ]
    assert shape[3][3][0][1] == "&__title-#{$card-gap}"
    # offsets still point at the name in the original text
    nodes = outline.outline(text)
    assert text[nodes[4].name_start : nodes[4].name_end] == "#{$sel}"


def test_a_semicolon_in_parentheses_ends_nothing() -> None:
    text = ".m(@a; @b) { x: y }\n.n(@c: 1; @d: 2) when (@c > 0) { x: y }\n@v: 1;\n"
    assert [n.name for n in outline.outline(text)] == [".m", ".n(@c: 1; @d: 2) when (@c > 0)", "@v"]


def test_a_long_unquoted_data_uri_is_one_value() -> None:
    uri = "data:image/svg+xml;base64," + "A/B//C+" * 200  # well over 300 characters
    text = f".a {{ background: url({uri}); color: red }}\n.b {{ c: d }}\n"
    assert [n.name for n in outline.outline(text)] == [".a", ".b"]
    assert [sel for sel, _s, _e in scan.rules(text)] == [".a", ".b"]
    many = "a{b:url(" * 20_000  # an unclosed url( on every line stays linear (see below)
    scan.clean(many)


def test_the_last_declaration_needs_no_semicolon() -> None:
    text = "$a: 1;\n.x { --y: 2 }\n$z: 3"
    assert _shape(outline.outline(text)) == [
        ("variable", "$a", "", []),
        ("class", ".x", "", [("variable", "--y", "", [])]),
        ("variable", "$z", "", []),
    ]
