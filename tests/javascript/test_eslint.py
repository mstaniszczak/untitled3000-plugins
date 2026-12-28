"""ESLint's JSON report, and the real ESLint (``tests/lint_real.py``: ``LINT_PREFIXES``)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from javascript import eslint
from javascript.lintkit import linter as kit
from tests.lint_real import check, seen, versions


def report(*messages: object) -> str:
    return json.dumps([{"filePath": "/p/a.js", "messages": list(messages)}])


def test_a_message_is_read() -> None:
    m = {"ruleId": "eqeqeq", "severity": 1, "message": "Use ===", "line": 2, "column": 7}
    want = kit.Message("Use ===", "warning", 2, 7, 3, 9, "eqeqeq")
    assert eslint.parse(report({**m, "endLine": 3, "endColumn": 9}), "") == {"/p/a.js": [want]}


def test_a_syntax_error_is_an_error_without_a_rule() -> None:
    m = {"ruleId": None, "fatal": True, "severity": 2, "message": "Parsing error: x", "line": 1}
    (got,) = eslint.parse(report(m), "")["/p/a.js"]
    assert (got.severity, got.code, got.column) == ("error", "", None)


def test_an_ignored_file_and_strange_entries_are_no_findings() -> None:
    ignored = {"ruleId": None, "fatal": False, "severity": 1, "message": "File ignored because x."}
    assert eslint.parse(report(ignored, 3, {"message": 1}), "") == {"/p/a.js": []}
    assert eslint.parse('[1, {"filePath": 2}, {"filePath": "b", "messages": 1}]', "") == {"b": []}


def test_text_a_configuration_prints_is_skipped() -> None:
    assert eslint.parse("[config] loaded\n" + report(), "") == {"/p/a.js": []}


@pytest.mark.parametrize("text", ["", "Oops!", "{}", "[" * 100_000])
def test_no_report(text: str) -> None:
    with pytest.raises(kit.ReportError):
        eslint.parse(text, "")


@pytest.mark.parametrize(("prefix", "major"), versions("eslint"))
def test_the_real_eslint(prefix: Path, major: int, tmp_path: Path) -> None:
    root = tmp_path / "my shop"
    for folder in ("src", "ign", "vendor/x"):
        (root / folder).mkdir(parents=True)
    bad = 'const s = "\U0001f600"; const y = 1;\r\nif (s == 2) {}\r\n'
    for name in ("src/[id] & co.js", "ign/i.js", "vendor/x/v.js"):
        (root / name).write_text(bad, encoding="utf-8", newline="")
    (root / "src" / "syntax.js").write_text("let = ;\n")
    (root / "src" / "good.js").write_text("export {};\n")
    names = ("src/[id] & co.js", "src/syntax.js", "src/good.js", "ign/i.js")

    r = check(kit, eslint.LINTER, prefix, root, *names)
    assert r.not_set_up and not r.failure and not r.files  # no configuration yet

    rules = {"no-unused-vars": 2, "eqeqeq": 1}
    if major >= 9:
        config = f'export default [{{ignores: ["ign/**"]}}, {{rules: {json.dumps(rules)}}}];'
        (root / "eslint.config.mjs").write_text(config)
    else:
        parser = {"ecmaVersion": 2022, "sourceType": "module"}
        config = {"root": True, "parserOptions": parser, "rules": rules, "ignorePatterns": ["ign"]}
        (root / ".eslintrc.json").write_text(json.dumps(config))
    want = [("no-unused-vars", "error", "y"), ("eqeqeq", "warning", "==")]
    r = check(kit, eslint.LINTER, prefix, root, *names)
    got = seen(r, root)
    assert not r.failure and set(got) == {names[0], names[1]}
    assert got[names[0]] == want and got[names[1]][0][:2] == ("", "error")

    (root / "composer.json").write_text("{}")  # a PHP project: vendor/ is not ours to check
    assert set(seen(check(kit, eslint.LINTER, prefix, root), root)) == {names[0], names[1]}

    if major >= 9:
        (root / "eslint.config.mjs").write_text("export default [{rules: {nope: 2}}];")
        r = check(kit, eslint.LINTER, prefix, root, *names)
        assert "nope" in r.failure and len(r.unanswered) == len(names)
