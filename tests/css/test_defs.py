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
    """The same hostile unit n and 4n times, the caret at its end (n and 4n are well below
    the file size limit): a quadratic search would take 16 times as long."""

    def lookup(times: int) -> float:
        text = unit * times + "$x"
        path = root / "src/styles/hostile.scss"
        req = defs.Request("scss", text, len(text) - 1, str(path))
        return _seconds(lambda: defs.find_definitions(req, snapshot(root)))

    t1 = max(lookup(3_000), 0.002)
    t4 = lookup(12_000)
    assert t4 < t1 * 12, (unit, t1, t4)


def test_a_file_over_the_size_limit_is_not_searched(root: Path) -> None:
    text = "$a: 1;\n" + "x" * 1_100_000 + "\n.b { c: $a; }\n"
    req = defs.Request("scss", text, text.rindex("$a") + 1, str(root / "src/styles/big.scss"))
    assert defs.find_definitions(req, snapshot(root)) == []
