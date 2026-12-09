"""The PHPStan plugin: the JSON report, one run against the stand-in ``fake_phpstan.py``
(the real PHPStan is not a dependency of the tests), the diagnostics it sets."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from typing import Any

import pytest
from untitled3000 import api
from untitled3000.core.plugin_imports import scan_plugin
from untitled3000.core.plugin_manifest import validate_plugin_dir

from phpstan_check import main as phpstan
from phpstan_check import report
from tests.fakes import FakeContext, FakeView, FakeWindow

REPO = Path(__file__).resolve().parent.parent
FOLDER = REPO / "phpstan_check"
FAKE = Path(__file__).with_name("fake_phpstan.py")


def fake(mode: str) -> list[str]:
    return [sys.executable, str(FAKE), mode]


class Collection(api.DiagnosticCollection):
    def __init__(self, name: str) -> None:
        self._name = name
        self.files: dict[str, list[api.Diagnostic]] = {}

    @property
    def name(self) -> str:
        return self._name

    def set(self, target: Any, items: Any) -> None:
        if items:
            self.files[str(target)] = list(items)
        else:
            self.files.pop(str(target), None)

    def clear(self, target: Any = None) -> None:
        if target is None:
            self.files.clear()
        else:
            self.files.pop(str(target), None)

    def dispose(self) -> None:
        self.files.clear()


class Context(FakeContext):
    def diagnostics(self, name: str) -> api.DiagnosticCollection:
        self.collection = Collection(name)
        return self.collection

    @property
    def commands(self) -> Any:
        return self._commands


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "proj"
    (root / "src").mkdir(parents=True)
    (root / "src" / "A.php").write_text("<?php\n$ok = 1;\n$x = bad!();\n", encoding="utf-8")
    (root / "src" / "B.php").write_text("<?php\nbad();\nbad();\n", encoding="utf-8")
    (root / "src" / "Clean.php").write_text("<?php\n", encoding="utf-8")
    return root


def setup(mode: str, root: Path | None, *, trusted: bool = True, **settings: Any):
    window = FakeWindow(root)
    ctx = Context(NAME, window, {"tool_path": fake(mode), **settings}, trusted=trusted)
    phpstan.activate(ctx)
    return ctx, window


NAME = "phpstan_check"


def saved(ctx: Context, path: Path) -> None:
    ctx.events.emit(api.Event("file_saved", path=path))
    ctx.drain()


# == the report ================================================================================
def test_parse_report() -> None:
    text = json.dumps(
        {
            "totals": {"errors": 1, "file_errors": 3},
            "files": {
                "/p/src/A.php": {
                    "errors": 2,
                    "messages": [
                        {"message": "One.", "line": 3, "identifier": "a.b", "tip": "Fix it."},
                        {"message": "Whole file.", "line": None},
                        {"no": "message"},
                    ],
                },
                "/p/src/T.php (in context of class App\\X)": {
                    "errors": 1,
                    "messages": [{"message": "Trait.", "line": 7}],
                },
                "/p/src/Empty.php": {"errors": 0, "messages": []},
            },
            "errors": ["General.", 5],
        }
    )
    parsed = report.parse(f"PHP Warning: something\n{text}\n")
    assert parsed.files == {
        "/p/src/A.php": (
            report.Finding("One.", 3, "a.b", "Fix it."),
            report.Finding("Whole file.", None),
        ),
        "/p/src/T.php": (report.Finding("Trait.", 7),),
    }
    assert parsed.errors == ("General.",) and parsed.count == 3
    assert parsed.files["/p/src/A.php"][0].text == "One.\n💡 Fix it."
    assert report.file_of("/p/a (1).php") == "/p/a (1).php"
    for junk in ("", "Fatal error: {not json}", '{"other": 1}', "[1, 2]"):
        with pytest.raises(report.ReportError):
            report.parse(junk)


def test_settings() -> None:
    assert phpstan.Settings.from_lookup(lambda _k, d: d) == phpstan.Settings()
    odd = {"on_save": "yes", "timeout_s": -1, "severity": "loud", "extra_args": 3}
    assert phpstan.Settings.from_lookup(lambda k, d: odd.get(k, d)) == phpstan.Settings()
    got = phpstan.Settings.from_lookup(
        {"extra_args": "--level 6", "severity": "error", "tool_path": ["php", "x.phar"]}.get
    )
    assert got.extra_args == ("--level", "6") and got.severity == "error"
    assert got.tool_path == ("php", "x.phar")


# == one run ===================================================================================
def run(mode: str, root: Path, file: Path | None, **kw: Any) -> phpstan.Result:
    settings = phpstan.Settings(tool_path=tuple(fake(mode)), **kw)
    return asyncio.run(phpstan.analyse(root, file, settings))


def test_run_in_the_project_folder(project: Path) -> None:
    result = run("args", project, project / "src" / "A.php", extra_args=("--level=6",))
    assert result.report is not None
    info = json.loads(result.report.errors[0])
    assert Path(info["cwd"]) == project
    assert info["args"] == [
        "analyse", "--error-format=json", "--no-progress", "--no-interaction", "--level=6",
        str(project / "src" / "A.php"),
    ]  # fmt: skip


def test_run_results(project: Path) -> None:
    result = run("findings", project, project / "src" / "A.php")
    assert result.report is not None and result.report.count == 1
    assert run("noise", project, None).report == report.Report()
    result = run("broken", project, None)
    assert result.report is None
    assert result.message == (
        "failed (exit 255): Configuration file phpstan.neon is broken: unexpected '}'"
    )
    result = asyncio.run(
        phpstan.analyse(project, None, phpstan.Settings(tool_path=("no-such-phpstan-x",)))
    )
    assert result.report is None and "phpstan_check.tool_path" in result.message


# == the plugin ================================================================================
def test_a_saved_file_gets_its_findings(project: Path) -> None:
    ctx, window = setup("findings", project)
    a = project / "src" / "A.php"
    saved(ctx, a)
    assert ctx.collection.files == {
        str(a): [
            api.Diagnostic(
                "Bad thing on line 3.\n💡 Do the good thing.",
                severity="warning",
                line=2,
                source="phpstan",
                code="fake.bad",
            )
        ]
    }
    assert window.statuses == []  # a save is quiet
    a.write_text("<?php\n$fixed = 1;\n", encoding="utf-8")
    saved(ctx, a)
    assert ctx.collection.files == {}


def test_saves_that_are_not_analysed(project: Path, tmp_path: Path) -> None:
    ctx, _window = setup("findings", project)
    (project / "notes.md").write_text("bad\n", encoding="utf-8")
    saved(ctx, project / "notes.md")  # not PHP
    outside = tmp_path / "other.php"
    outside.write_text("<?php bad();\n", encoding="utf-8")
    saved(ctx, outside)  # not in the project
    assert ctx.collection.files == {} and ctx.pending == []
    ctx, _window = setup("findings", project, on_save=False)
    saved(ctx, project / "src" / "A.php")
    assert ctx.collection.files == {}


def test_project_run_replaces_everything(project: Path) -> None:
    ctx, window = setup("findings", project, severity="error")
    stale = project / "src" / "Clean.php"
    stale.write_text("<?php\nbad();\n", encoding="utf-8")
    saved(ctx, stale)
    assert set(ctx.collection.files) == {str(stale)}
    stale.write_text("<?php\n", encoding="utf-8")  # fixed outside the editor
    ctx.run_command("phpstan_check.analyse_project", FakeView("", path=None, syntax="php"))
    ctx.drain()
    a, b = project / "src" / "A.php", project / "src" / "B.php"
    assert set(ctx.collection.files) == {str(a), str(b)}  # relative paths → the project's
    assert [d.line for d in ctx.collection.files[str(b)]] == [1, 2]
    assert {d.severity for d in ctx.collection.files[str(b)]} == {"error"}
    assert window.statuses == [
        "PHPStan: analysing the project…",
        "PHPStan: 3 findings in the project",
    ]
    ctx.run_command("phpstan_check.clear", FakeView("", path=None, syntax="php"))
    assert ctx.collection.files == {}


def test_file_command_context_key_and_general_errors(project: Path) -> None:
    ctx, window = setup("context", project)
    a = project / "src" / "A.php"
    ctx.run_command("phpstan_check.analyse_file", FakeView("<?php\n", path=a, syntax="php"))
    ctx.drain()
    assert [d.message for d in ctx.collection.files[str(a)]] == ["In a trait."]
    assert window.statuses[-1] == (
        "PHPStan: 1 finding in A.php; Ignored error pattern #x# was not matched in reported errors."
    )
    ctx.run_command("phpstan_check.analyse_file", FakeView("<?php\n", path=None, syntax="php"))
    assert window.statuses[-1] == "PHPStan: save the file first"


def test_a_failed_run_keeps_the_findings_and_says_why(project: Path) -> None:
    ctx, window = setup("broken", project)
    a = project / "src" / "A.php"
    ctx.collection.set(str(a), [api.Diagnostic("earlier", line=0)])
    saved(ctx, a)
    assert [d.message for d in ctx.collection.files[str(a)]] == ["earlier"]
    assert window.statuses[-1].startswith("PHPStan: failed (exit 255): Configuration file")


def test_untrusted_folder_runs_nothing(project: Path) -> None:
    ctx, window = setup("findings", project, trusted=False)
    saved(ctx, project / "src" / "A.php")
    saved(ctx, project / "src" / "B.php")
    assert ctx.pending == [] and ctx.collection.files == {}
    assert len(window.statuses) == 1 and "not trusted" in window.statuses[0]  # said once
    ctx.run_command("phpstan_check.analyse_project", FakeView("", path=None, syntax="php"))
    assert ctx.pending == [] and len(window.statuses) == 2
    ctx, window = setup("findings", None)
    ctx.run_command("phpstan_check.analyse_project", FakeView("", path=None, syntax="php"))
    assert window.statuses == ["PHPStan: open the project's folder first"]


# == the folder ================================================================================
def test_editor_accepts_the_plugin_folder() -> None:
    data = json.loads((FOLDER / "plugin.json").read_text(encoding="utf-8"))
    m = validate_plugin_dir(
        FOLDER, editor_version=data["min_editor_version"], expected_name="phpstan_check"
    )
    assert m.warnings == ()
    assert {c.id for c in m.commands} == {
        "phpstan_check.analyse_file",
        "phpstan_check.analyse_project",
        "phpstan_check.clear",
    }
    defaults = {s.key: s.default for s in m.settings}
    assert phpstan.Settings.from_lookup(lambda k, d: defaults.get(k, d)) == phpstan.Settings()
    machine = {k for k, v in data["contributes"]["settings"].items() if v.get("scope") == "machine"}
    assert machine == {"extra_args", "tool_path"}
    assert [str(f) for f in scan_plugin(FOLDER)] == []
    readme = (FOLDER / "README.md").read_text(encoding="utf-8")
    assert all(f"`{key}`" in readme for key in defaults)
    assert data["version"] in (FOLDER / "CHANGELOG.md").read_text(encoding="utf-8")
