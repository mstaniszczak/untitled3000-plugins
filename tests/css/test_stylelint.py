"""Stylelint's JSON report, and the real Stylelint (``tests/lint_real.py``: ``LINT_PREFIXES``)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from css import stylelint
from css.lintkit import linter as kit
from tests.lint_real import check, seen, versions


def report(*warnings: object, **more: object) -> str:
    return json.dumps([{"source": "/p/a.css", "warnings": list(warnings), **more}])


WARNING = {
    "line": 1,
    "column": 3,
    "endLine": 1,
    "endColumn": 5,
    "rule": "block-no-empty",
    "severity": "error",
    "text": "Empty block (block-no-empty)",
}


def test_the_report_is_read_from_either_stream() -> None:
    want = {"/p/a.css": [kit.Message("Empty block", "error", 1, 3, 1, 5, "block-no-empty")]}
    assert stylelint.parse(report(WARNING), "") == want
    assert stylelint.parse("", "(node:1) Warning: x\n" + report(WARNING)) == want


def test_an_invalid_option_is_a_problem_of_the_file() -> None:
    text = report(invalidOptionWarnings=[{"text": 'Invalid option "x"'}, 3])
    assert stylelint.parse(text, "")["/p/a.css"] == [kit.Message('Invalid option "x"', "warning")]


def test_strange_entries_are_no_findings() -> None:
    assert stylelint.parse('[1, {"source": null}, {"source": "b", "warnings": 1}]', "") == {"b": []}


@pytest.mark.parametrize("text", ["", "ConfigurationError: x", "{}"])
def test_no_report(text: str) -> None:
    with pytest.raises(kit.ReportError):
        stylelint.parse("", text)


@pytest.mark.parametrize(("prefix", "major"), versions("stylelint"))
def test_the_real_stylelint(prefix: Path, major: int, tmp_path: Path) -> None:
    root = tmp_path / "my shop"
    for folder in ("src", "ign", "vendor/x"):
        (root / folder).mkdir(parents=True)
    for name in ("src/[id] & co.css", "ign/i.css", "vendor/x/v.css"):
        (root / name).write_text("a {}\nb { color: #ggg; }\n")
    (root / "src" / "syntax.css").write_text("a {")
    (root / "src" / "good.scss").write_text("a { color: red; }\n")
    names = ("src/[id] & co.css", "src/syntax.css", "src/good.scss", "ign/i.css")

    r = check(kit, stylelint.LINTER, prefix, root, *names)
    assert r.not_set_up and not r.failure and not r.files  # no configuration yet

    rules = {"block-no-empty": True, "color-no-invalid-hex": [True, {"severity": "warning"}]}
    config = {"rules": rules, "ignoreFiles": ["ign/**"]}
    (root / ".stylelintrc.json").write_text(json.dumps(config))
    r = check(kit, stylelint.LINTER, prefix, root, *names)
    got = seen(r, root)
    assert not r.failure and set(got) == {names[0], names[1]}
    assert got[names[0]] == [
        ("block-no-empty", "error", "{}"),
        ("color-no-invalid-hex", "warning", "#ggg"),
    ]
    assert got[names[1]] == [("CssSyntaxError", "error", "a")]

    (root / "composer.json").write_text("{}")  # a PHP project: vendor/ is not ours to check
    assert set(seen(check(kit, stylelint.LINTER, prefix, root), root)) == {names[0], names[1]}
