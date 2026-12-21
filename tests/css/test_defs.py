"""Go to definition in stylesheets without a server (css/defs_styles.py), on a project copied
to a folder whose name has a space and non-ASCII letters."""

from __future__ import annotations

import os
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from css import defs
from css.defs_index import Budget, forget

from .helpers import copy_project, goto, snapshot

MAIN = "src/styles/main.scss"


@pytest.fixture
def root(tmp_path: Path) -> Iterator[Path]:
    project = copy_project(tmp_path)
    yield project
    forget()


def test_a_namespaced_variable_goes_to_its_module(root: Path) -> None:
    assert goto(root, MAIN, "v.$gap", shift=3) == [("src/styles/_vars.scss", 1)]
    assert goto(root, MAIN, "v.$primary", shift=3) == [("src/styles/_vars.scss", 0)]


def test_a_namespace_that_names_no_module_gives_nothing(root: Path) -> None:
    text = '@use "vars" as v;\n.a { color: nope.$primary; margin: math.div(1, 2); }\n'
    assert goto(root, MAIN, "nope.$primary", shift=6, text=text) == []
    assert goto(root, MAIN, "math.div", shift=6, text=text) == []


def test_a_namespaced_function(root: Path) -> None:
    assert goto(root, MAIN, "v.double", shift=3) == [("src/styles/_vars.scss", 3)]


def test_mixins_with_and_without_a_namespace(root: Path) -> None:
    # ``@use "mixins" as *``: found through the file's imports; ``-`` and ``_`` are the same
    assert goto(root, MAIN, "button(v.$primary)", shift=2) == [("src/styles/_mixins.scss", 1)]
    assert goto(root, MAIN, "rounded_corners", shift=3) == [("src/styles/_mixins.scss", 2)]


def test_a_placeholder_and_a_class_after_extend(root: Path) -> None:
    assert goto(root, MAIN, "%card", shift=2) == [("src/styles/_vars.scss", 4)]
    text = "@use './components/button';\n.x { @extend .btn-primary; }\n"
    assert goto(root, MAIN, ".btn-primary", shift=3, text=text) == [
        ("src/styles/components/_button.scss", 0)
    ]


def test_a_variable_through_a_node_modules_import(root: Path) -> None:
    assert goto(root, MAIN, "$theme-color", shift=3) == [("node_modules/lib/scss/_theme.scss", 0)]


def test_a_custom_property_lists_every_definition(root: Path) -> None:
    found = goto(root, MAIN, "var(--space)", shift=7)
    assert sorted(found) == [("src/styles/main.scss", 5), ("src/styles/plain.css", 0)]


def test_the_files_named_by_use_import_and_url(root: Path) -> None:
    assert goto(root, MAIN, '"vars"', shift=2) == [("src/styles/_vars.scss", 0)]
    assert goto(root, MAIN, '"./components/button"', shift=4) == [
        ("src/styles/components/_button.scss", 0)
    ]
    assert goto(root, MAIN, "~lib/scss/theme", shift=4) == [
        ("node_modules/lib/scss/_theme.scss", 0)
    ]
    assert goto(root, MAIN, "../img/bg.png", shift=4) == [("src/img/bg.png", 0)]


def test_an_index_file_is_a_module(root: Path) -> None:
    text = '@use "../styles";\n.a { b: styles.$gap; }\n'
    assert goto(root, "src/styles/main.scss", "styles.$gap", shift=8, text=text) == [
        ("src/styles/_vars.scss", 1)
    ]


def test_less_variables_mixins_and_imports(root: Path) -> None:
    rel = "src/styles/theme.less"
    assert goto(root, rel, "@color;", shift=2) == [(rel, 0)]
    assert goto(root, rel, ".bordered(4px)", shift=3) == [(rel, 1)]
    assert goto(root, rel, '"extra"', shift=2) == [("src/styles/extra.less", 0)]
    # a selector of a rule is not a mixin call
    assert goto(root, rel, "#header", shift=2) == []


def test_plain_css_custom_property_and_import(root: Path) -> None:
    rel = "src/styles/plain.css"
    assert goto(root, rel, "var(--space)", shift=7) == [(rel, 0), ("src/styles/main.scss", 5)]
    assert goto(root, rel, '"other.css"', shift=3) == [("src/styles/other.css", 0)]
    assert goto(root, rel, "../img/bg.png", shift=3) == [("src/img/bg.png", 0)]
    # no Sass in plain CSS
    assert goto(root, rel, "margin", shift=2) == []


def test_names_that_are_defined_nowhere_give_nothing(root: Path) -> None:
    text = "$x: 1;\n.a { b: $nope; c: rgba(0, 0, 0, 0.5); @include nothing; d: var(--none); }\n"
    assert goto(root, MAIN, "$nope", text=text, shift=2) == []
    assert goto(root, MAIN, "rgba", text=text, shift=2) == []
    assert goto(root, MAIN, "nothing", text=text, shift=2) == []
    assert goto(root, MAIN, "--none", text=text, shift=3) == []


def test_comments_and_strings_do_not_define_anything(root: Path) -> None:
    text = '// $ghost: 1;\n/* $ghost: 2; */\n.a { content: "$ghost: 3;"; b: $ghost; }\n'
    assert goto(root, "src/styles/lonely.scss", "$ghost; }", text=text, shift=2) == []


def test_the_open_tabs_unsaved_text_wins(root: Path) -> None:
    text = "$fresh: 1;\n.a { b: $fresh; }\n"
    path = root / "src/styles/new.scss"
    req = defs.Request("scss", text, text.rindex("$fresh") + 2, str(path))
    found = defs.find_definitions(req, snapshot(root))
    assert [(Path(loc.path).name, loc.line) for loc in found] == [("new.scss", 0)]


def test_an_import_never_leaves_the_project(root: Path, tmp_path: Path) -> None:
    outside = tmp_path / "secret.scss"
    outside.write_text("$leak: 1;\n", encoding="utf-8")
    text = f'@use "../../../secret";\n@use "{outside.as_posix()}";\n.a {{ b: secret.$leak; }}\n'
    assert goto(root, MAIN, "secret.$leak", shift=8, text=text) == []
    assert goto(root, MAIN, "../../../secret", shift=4, text=text) == []
    assert goto(root, MAIN, outside.as_posix(), shift=4, text=text) == []
    assert (
        goto(root, MAIN, "url(../../../../x.png)", shift=8, text="a { b: url(../../../../x.png) }")
        == []
    )


@pytest.mark.skipif(os.name != "nt", reason="junctions are made with mklink on Windows")
def test_a_junction_to_a_folder_outside_the_project_is_not_followed(
    root: Path, tmp_path: Path
) -> None:
    import subprocess

    outside = tmp_path / "elsewhere"
    outside.mkdir()
    (outside / "_leak.scss").write_text("$leak: 1;\n", encoding="utf-8")
    link = root / "node_modules" / "pkg"
    done = subprocess.run(
        [os.environ.get("COMSPEC", "cmd.exe"), "/c", "mklink", "/J", str(link), str(outside)],
        capture_output=True,
        check=False,
    )
    if done.returncode != 0:
        pytest.skip("cannot make a junction here")
    text = '@use "~pkg/leak";\n.a { b: leak.$leak; }\n'
    assert goto(root, MAIN, "leak.$leak", shift=6, text=text) == []


def test_a_cancelled_or_expired_budget_stops_the_lookup(root: Path) -> None:
    done = Budget(0.0)  # the deadline has passed
    assert goto(root, MAIN, "$theme-color", shift=3, budget=done) == []
    cancelled = Budget()
    cancelled.cancel.set()
    assert goto(root, MAIN, "$theme-color", shift=3, budget=cancelled) == []


def test_a_class_is_found_through_nesting(root: Path) -> None:
    text = ".x { @extend .btn-primary; }\n"
    found = goto(root, "src/styles/other.scss", ".btn-primary", shift=3, text=text)
    assert found == [("src/styles/components/_button.scss", 0)]


def _seconds(fn) -> float:
    best = float("inf")
    for _ in range(2):
        t0 = time.perf_counter()
        fn()
        best = min(best, time.perf_counter() - t0)
    return best


@pytest.mark.parametrize(
    "unit",
    [
        '@use "a" as ',
        '@import "a", ',
        "url(a ",
        '@use "',
        "$x: ",
        "@include ",
        "x.",
        "--",
        "@extend .",
        '@use "../' * 3,
    ],
)
def test_a_lookup_costs_linearly_in_the_text_of_the_file(unit: str, root: Path) -> None:
    """The same hostile unit n and 8n times, the caret at its end (well below the file size
    limit): linear is 8 times as long, a quadratic search 64 times; the limit (32 times, from
    a floor of 20 ms) only separates the two."""

    def lookup(times: int) -> float:
        text = unit * times + "$x"
        path = root / "src/styles/hostile.scss"
        req = defs.Request("scss", text, len(text) - 1, str(path))
        return _seconds(lambda: defs.find_definitions(req, snapshot(root)))

    t1 = max(lookup(1_500), 0.02)
    t4 = lookup(12_000)
    assert t4 < t1 * 32, (unit, t1, t4)


def test_a_file_over_the_size_limit_is_not_searched(root: Path) -> None:
    text = "$a: 1;\n" + "x" * 1_100_000 + "\n.b { c: $a; }\n"
    req = defs.Request("scss", text, text.rindex("$a") + 1, str(root / "src/styles/big.scss"))
    assert defs.find_definitions(req, snapshot(root)) == []


LONELY = "src/styles/lonely.scss"


def _at(root: Path, text: str, needle: str, *, nth: int = 0, shift: int = 1, syntax: str = "scss"):
    return goto(root, LONELY, needle, syntax, nth=nth, shift=shift, text=text)


def test_parameters_and_loop_variables_resolve_to_their_own_scope(root: Path) -> None:
    text = (
        "$gap: 1px;\n"  # 0: the global that must not be found
        "@mixin m($gap, $b: 2) {\n"  # 1
        "  a: $gap;\n"
        "}\n"
        "@each $c, $d in $list {\n"  # 4
        "  .x { color: $c; w: $d; }\n"
        "}\n"
        "@for $i from 1 through 3 { .y { n: $i; } }\n"  # 7
        "@include card using ($slot) { a: $slot; }\n"  # 8
    )
    assert _at(root, text, "$gap;", shift=2) == [(LONELY, 1)]
    assert _at(root, text, "$c;", shift=2) == [(LONELY, 4)]
    assert _at(root, text, "$d;", shift=2) == [(LONELY, 4)]
    assert _at(root, text, "$i;", shift=2) == [(LONELY, 7)]
    assert _at(root, text, "$slot;", shift=2) == [(LONELY, 8)]


def test_a_local_variable_never_resolves_to_an_unrelated_global_or_local(root: Path) -> None:
    text = (
        "$g: 1;\n"  # 0
        ".a { $loc: 1; b: $loc; $g: 2; c: $g; }\n"  # 1
        ".b { d: $loc; e: $g; }\n"  # 2
        "@mixin other { $hidden: 1; }\n"  # 3
        ".c { f: $hidden; }\n"  # 4
    )
    assert _at(root, text, "$loc;", shift=2) == [(LONELY, 1)]
    assert _at(root, text, "$g; }\n.b", shift=2) == [(LONELY, 1)]  # the local $g of .a
    assert _at(root, text, "$loc;", nth=1, shift=2) == []  # .b has no $loc
    assert _at(root, text, "$g; }\n@mixin", shift=2) == [(LONELY, 0)]  # the global
    assert _at(root, text, "$hidden;", shift=2) == []


def test_several_declarations_on_a_line_and_the_last_one_without_a_semicolon(root: Path) -> None:
    text = ":root { --k: 3 }\n$a: 1; $b: 2;\n.x { margin: -$b; padding: var(--k); }\n"
    assert _at(root, text, "$b;", shift=1) == [(LONELY, 1)]
    assert _at(root, text, "-$b", shift=2) == [(LONELY, 1)]  # a negated variable
    assert _at(root, text, "var(--k)", shift=6) == [(LONELY, 0)]  # no ``;`` before the ``}``
    less = "@a: 1; .m() { @b: 2; c: @b; } .n { d: -@a; }\n"
    assert _at(root, less, "@a;", shift=1, syntax="less") == [(LONELY, 0)]
    assert _at(root, less, "-@a", shift=2, syntax="less") == [(LONELY, 0)]
    assert _at(root, less, "@b;", shift=1, syntax="less") == [(LONELY, 0)]


def test_a_less_mixin_parameter_is_in_scope(root: Path) -> None:
    text = "@w: 1;\n.m(@w; @h: 2) { a: @w; }\n"
    assert _at(root, text, "@w; }", shift=1, syntax="less") == [(LONELY, 1)]


def test_a_name_is_not_found_in_a_module_used_with_a_namespace(root: Path) -> None:
    # main.scss uses "vars" as v, so a bare $gap does not reach _vars.scss, in the import
    # closure or by the project search, and an unqualified mixin of a namespaced module neither
    text = '@use "vars" as v;\n@use "mixins" as m;\n.a { b: $gap; @include rounded-corners; }\n'
    assert goto(root, MAIN, "$gap; @include", shift=2, text=text) == []
    assert goto(root, MAIN, "rounded-corners", shift=3, text=text) == []
    assert goto(root, MAIN, "v.$gap", shift=3, text="@use 'vars' as v;\n.a { b: v.$gap; }") == [
        ("src/styles/_vars.scss", 1)
    ]
    # as * and @import make the names visible (and what they forward)
    text = '@use "index" as *;\n.a { b: $gap; @include rounded-corners; }\n'
    assert goto(root, MAIN, "$gap;", shift=2, text=text) == [("src/styles/_vars.scss", 1)]
    assert goto(root, MAIN, "rounded-corners", shift=3, text=text) == [
        ("src/styles/_mixins.scss", 2)
    ]


def test_a_prefixed_forward_is_not_followed(root: Path) -> None:
    (root / "src/styles/_pre.scss").write_text('@forward "vars" as v-*;\n', encoding="utf-8")
    text = '@use "pre" as *;\n.a { b: $gap; }\n'
    assert goto(root, MAIN, "$gap;", shift=2, text=text) == []


def test_extend_with_a_second_name_and_percent_20_in_url(root: Path) -> None:
    text = "@use './components/button';\n.x { @extend .nothing, .btn-primary; }\n"
    assert goto(root, MAIN, ".btn-primary", shift=3, text=text) == [
        ("src/styles/components/_button.scss", 0)
    ]
    (root / "src/img/my pic.png").write_bytes(b"x")
    text = ".a { background: url(../img/my%20pic.png); }\n"
    assert goto(root, MAIN, "my%20pic", shift=3, text=text) == [("src/img/my pic.png", 0)]


def test_a_long_data_uri_is_no_comment_for_the_search(root: Path) -> None:
    uri = "data:image/svg+xml;base64," + "A/B//C" * 100
    text = f"$a: 1;\n.x {{ background: url({uri}); c: $a; }}\n"
    assert _at(root, text, "$a; }", shift=1) == [(LONELY, 0)]


def test_many_equal_names_stay_bounded(root: Path) -> None:
    """50 000 declarations of one name in one file and in the project: at most
    ``MAX_RESULTS`` answers, in a time far below any real limit (the limit here is generous:
    it only separates 'bounded' from 'quadratic', which takes minutes)."""
    from css import defs_styles

    body = "--x: 1;\n" * 50_000
    (root / "src/styles/many.css").write_text(":root {\n" + body + "}\n", encoding="utf-8")
    text = ".a { b: var(--x); }\n" + "$v: 1;\n" * 50_000 + ".z { w: $v; }\n"
    t0 = time.perf_counter()
    found = goto(root, "src/styles/many.css", "--x", shift=2, text=":root {\n" + body + "}\n")
    found2 = _at(root, text, "$v; }", shift=1)
    found3 = goto(root, LONELY, "var(--x)", "scss", shift=6, text=text)
    assert len(found) <= defs_styles.MAX_RESULTS and len(found2) <= defs_styles.MAX_RESULTS
    assert len(found3) <= defs_styles.MAX_RESULTS
    assert time.perf_counter() - t0 < 20


def test_the_budget_stops_the_match_loops(root: Path) -> None:
    body = "--x: 1;\n" * 50_000
    text = ".a { b: var(--x); }\n" + ":root {\n" + body + "}\n"
    (root / "src/styles/many.css").write_text(text, encoding="utf-8")
    other = text + "x"
    out = goto(
        root, LONELY, "var(--x)", "scss", shift=6, text=other, budget=Budget(time.monotonic() - 1)
    )
    assert out == []
