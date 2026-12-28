"""Finding a project's linter and one run of it, with a stand-in for the linter: a Python
script named by the ``tool_path`` setting, or a ``node_modules`` made by hand."""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

import pytest

from javascript.eslint import LINTER
from javascript.lintkit import linter as lint

FAKE = """\
import json, os, sys, time
mode = os.environ.get("FAKE_MODE", "")
if mode == "hang":
    time.sleep(60)
if mode == "noconfig":
    sys.exit("ESLint couldn't find an eslint.config.(js|mjs|cjs) file.")
if mode == "broken":
    sys.exit("\\nOops! Something went wrong! :(\\n\\nESLint: 9.39.5\\n\\nTypeError: bad rule\\n x")
out = []
for a in sys.argv[1:]:
    if a.startswith("-") or not os.path.isfile(a):
        continue
    text = open(a, encoding="utf-8").read()
    at = text.find("bad")
    messages = [] if at < 0 else [{"ruleId": "no-bad", "severity": 2, "message": "Bad.",
        "line": 1, "column": at + 1, "endLine": 1, "endColumn": at + 4}]
    out.append({"filePath": a, "messages": messages})
print(json.dumps(out))
"""


def settings(**values: Any) -> lint.Settings:
    given = {f"eslint.{k}": v for k, v in values.items()}
    return lint.Settings.from_lookup("eslint", lambda key, default: given.get(key, default))


@pytest.fixture
def root(tmp_path: Path) -> Path:
    root = tmp_path / "my shop"
    (root / "src").mkdir(parents=True)
    (tmp_path / "fake.py").write_text(FAKE, encoding="utf-8")
    (root / "src" / "a.js").write_text("ok(bad)", encoding="utf-8")
    (root / "src" / "b&c.js").write_text("fine", encoding="utf-8")
    return root


def run(root: Path, *names: str, trusted: bool = True, **values: Any) -> lint.Result:
    values.setdefault("tool_path", [sys.executable, str(root.parent / "fake.py")])
    files = [root / n for n in names]
    return asyncio.run(lint.check(LINTER, root, files, settings(**values), trusted=trusted))


def install(folder: Path, package: str = "eslint", entry: Any = None) -> Path:
    base = folder / "node_modules" / package
    (base / "bin").mkdir(parents=True)
    (base / "bin" / "eslint.js").write_text("")
    data = {"bin": {package: "./bin/eslint.js"} if entry is None else entry}
    (base / "package.json").write_text(json.dumps(data))
    return base / "bin" / "eslint.js"


@pytest.fixture
def node(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    folder = tmp_path / "node dir"
    folder.mkdir()
    exe = folder / ("node.exe" if os.name == "nt" else "node")
    exe.write_text("")
    exe.chmod(0o755)
    monkeypatch.setenv("PATH", str(folder))
    return str(exe)


def test_a_wrong_setting_counts_as_not_set() -> None:
    s = settings(on_save="no", on_open=1, timeout_s=True, extra_args=[1], tool_path={"a": 1})
    assert s == lint.Settings()
    s = settings(on_save=False, timeout_s=5, extra_args=["--quiet"], tool_path=" x ")
    assert (s.on_save, s.timeout_s, s.extra_args, s.tool_path) == (False, 5.0, ("--quiet",), ("x",))


def test_the_findings_are_placed_in_the_text(root: Path) -> None:
    r = run(root, "src/a.js", "src/b&c.js")
    ((name, checked),) = r.files.items()
    assert name == str(root / "src" / "a.js") and checked.text == "ok(bad)"
    assert checked.findings == (lint.Finding("Bad.", "error", 0, (3, 6), "no-bad"),)
    assert not r.failure and not r.unanswered


def test_an_untrusted_folder_runs_nothing(root: Path) -> None:
    r = run(root, "src/a.js", trusted=False)
    assert "not trusted" in r.failure and not r.files and r.detail == ""


def test_a_project_without_a_configuration_is_not_a_failure(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FAKE_MODE", "noconfig")
    r = run(root, "src/a.js")
    assert r.not_set_up and not r.failure and not r.unanswered


def test_a_broken_configuration_says_the_reason(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FAKE_MODE", "broken")
    r = run(root, "src/a.js")
    assert r.failure == "failed (exit 1): TypeError: bad rule"
    assert r.unanswered == {root / "src" / "a.js"} and "fake.py" in r.detail


def test_a_run_that_hangs_is_ended(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FAKE_MODE", "hang")
    started = time.monotonic()
    r = run(root, "src/a.js", timeout_s=1)
    assert "eslint.timeout_s" in r.failure and time.monotonic() - started < 30


def test_too_much_output_is_ended(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(lint, "MAX_OUTPUT", 10)
    assert "of output" in run(root, "src/a.js").failure


def test_a_cap_on_the_findings(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(lint, "MAX_FINDINGS", 1)
    (root / "src" / "z.js").write_text("bad")
    r = run(root, "src/a.js", "src/z.js")
    assert r.truncated and r.count == 1


def test_a_file_that_is_not_utf8_marks_the_line(root: Path) -> None:
    file = root / "src" / "a.js"
    file.write_bytes(b"x\xb1")
    result = lint.Result()
    report = {str(file): [lint.Message("m", "warning", 1, 1)]}
    lint._collect(LINTER, root, root, [file], report, result)
    assert result.files[str(file)] == lint.Checked((lint.Finding("m", "warning", 0),), None)


def test_a_file_outside_the_project_is_counted_only(root: Path) -> None:
    result = lint.Result()
    report = {str(root.parent / "x.js"): [lint.Message("m", "error", 1, 1)]}
    lint._collect(LINTER, root, root, [], report, result)
    assert (result.files, result.outside) == ({}, 1)


@pytest.mark.skipif(sys.platform == "win32", reason="making a link needs a permission there")
def test_a_project_opened_through_a_link_keeps_its_own_paths(root: Path) -> None:
    link = root.parent / "link"
    link.symlink_to(root, target_is_directory=True)
    result = lint.Result()
    report = {str(root / "src" / "a.js"): [lint.Message("m", "error", 1, 1)]}
    lint._collect(LINTER, link, link, [], report, result)
    assert list(result.files) == [str(link / "src" / "a.js")]


def test_the_nearest_copy_runs_with_node(root: Path, node: str) -> None:
    script = install(root)
    tool = lint.resolve(LINTER, root, root / "src", settings())
    assert tool == lint.Tool((node, str(script)), root)
    package = root / "packages" / "web"
    own = install(package)
    tool = lint.resolve(LINTER, root, package / "src", settings())
    assert tool == lint.Tool((node, str(own)), package)


def test_eslint_runs_where_its_configuration_is(root: Path, node: str) -> None:
    script = install(root)
    (root / "src" / "eslint.config.mjs").write_text("")
    tool = lint.resolve(LINTER, root, root / "src", settings())
    assert tool == lint.Tool((node, str(script)), root / "src")


def test_a_copy_above_the_project_is_not_used(root: Path, node: str) -> None:
    install(root.parent)
    with pytest.raises(lint.NotSetUp, match="npm install --save-dev eslint"):
        lint.resolve(LINTER, root, root / "src", settings())


@pytest.mark.parametrize("entry", [{}, 3, "missing.js", {"other": "./bin/eslint.js"}])
def test_a_strange_package_is_not_a_linter(root: Path, node: str, entry: Any) -> None:
    install(root, entry=entry)
    with pytest.raises(lint.NotSetUp):
        lint.resolve(LINTER, root, root, settings())


def test_no_node_is_said(root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    install(root)
    monkeypatch.setenv("PATH", str(tmp_path))
    with pytest.raises(lint.ConfigError, match=r"Node\.js not found"):
        lint.resolve(LINTER, root, root, settings())


def test_the_tool_path_setting(root: Path, node: str) -> None:
    script = install(root / "tools")
    name = "tools/node_modules/eslint/bin/eslint.js"

    def argv(*value: str) -> tuple[str, ...]:
        return lint.resolve(LINTER, root, root, settings(tool_path=list(value))).argv

    assert [Path(p) for p in argv(name)] == [Path(node), script]
    assert [Path(p) for p in argv(node, name)] == [Path(node), script]
    assert argv("node", "-x") == (node, "-x")
    with pytest.raises(lint.ConfigError, match="not found"):
        argv("tools/none.js")


def test_a_php_projects_own_folders_are_left_out_of_a_project_run(root: Path) -> None:
    assert "--ignore-pattern" not in run(root).detail
    (root / "composer.json").write_text("{}")
    detail = run(root).detail
    assert "'--ignore-pattern=vendor/**'" in detail and detail.endswith(" .")
