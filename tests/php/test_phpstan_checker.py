"""The editor side of PHPStan in the pack, against a fake plugin context: when a run starts
(a save, a command), the queue (one run per project), trust, the hints said once, and what is
shown and cleared. The runs themselves are answered by hand (``Job.finish``)."""

from __future__ import annotations

import sys
from collections.abc import Coroutine
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from php import phpstan, phpstan_checker

ROOT = Path.cwd().resolve() / "shop"


class Collection:
    def __init__(self) -> None:
        self.items: dict[str, list[Any]] = {}
        self.cleared = 0

    def set(self, target: Any, items: list[Any]) -> None:
        self.items[str(target)] = list(items)

    def clear(self, target: Any = None) -> None:
        self.cleared += 1
        self.items.clear()


@dataclass
class Job:
    files: list[Path]
    on_done: Any
    on_error: Any
    cancelled: bool = False
    done: bool = False

    def cancel(self) -> None:
        self.cancelled = True

    def finish(self, result: phpstan.Result) -> None:
        self.done = True
        if not self.cancelled:
            self.on_done(result)


@dataclass
class Ctx:
    trusted: bool = True
    root: Path = ROOT
    values: dict[str, Any] = field(default_factory=dict)
    jobs: list[Job] = field(default_factory=list)
    calls: list[list[Path]] = field(default_factory=list)
    handlers: dict[str, Any] = field(default_factory=dict)
    commands_by_id: dict[str, Any] = field(default_factory=dict)
    messages: list[str] = field(default_factory=list)
    logged: list[str] = field(default_factory=list)
    collection: Collection = field(default_factory=Collection)

    def diagnostics(self, name: str) -> Collection:
        return self.collection

    @property
    def commands(self) -> Any:
        return SimpleNamespace(register=lambda cid, fn, **kw: self.commands_by_id.update({cid: fn}))

    @property
    def events(self) -> Any:
        return SimpleNamespace(on=lambda name, fn: self.handlers.update({name: fn}))

    @property
    def settings(self) -> Any:
        return SimpleNamespace(get_own=lambda key, default=None: self.values.get(key, default))

    @property
    def window(self) -> Any:
        return SimpleNamespace(project_root=self.root, status_message=self.messages.append)

    @property
    def log(self) -> Any:
        return SimpleNamespace(error=self.logged.append, warning=self.logged.append)

    def is_trusted(self, path: Any = None) -> bool:
        return self.trusted

    def on_dispose(self, fn: Any) -> None:
        self.dispose = fn

    def run_async(self, work: Coroutine[Any, Any, Any], *, on_done: Any, on_error: Any) -> Job:
        work.close()
        job = Job(self.calls[-1], on_done, on_error)
        self.jobs.append(job)
        return job


@pytest.fixture
def ctx(monkeypatch: pytest.MonkeyPatch) -> Ctx:
    c = Ctx()

    def fake_analyse(root: Path, files: Any, settings: Any, *, trusted: bool) -> Any:
        c.calls.append(list(files))

        async def nothing() -> None:
            return None

        return nothing()

    monkeypatch.setattr(phpstan, "analyse", fake_analyse)
    return c


def make(ctx: Ctx) -> phpstan_checker.Checker:
    ck = phpstan_checker.Checker(ctx)  # type: ignore[arg-type]
    ck.activate()
    return ck


def save(ctx: Ctx, name: str) -> None:
    ctx.handlers["file_saved"](SimpleNamespace(path=ROOT / name))


def command(ctx: Ctx, name: str, *, path: str | None = "src/A.php", dirty: bool = False) -> None:
    view = SimpleNamespace(path=ROOT / path if path else None, is_dirty=dirty)
    ctx.commands_by_id[f"php.phpstan_{name}"](SimpleNamespace(view=view, window=ctx.window))


def found(files: dict[str, list[phpstan.Finding]] | None = None, **kw: Any) -> phpstan.Result:
    by = {str(ROOT / k): tuple(v) for k, v in (files or {}).items()}
    return phpstan.Result(phpstan.Report(by, **kw))


def finding(text: str = "Bad.", line: int = 3) -> phpstan.Finding:
    return phpstan.Finding(text, line, "x.id")


def path(name: str) -> str:
    return str(ROOT / name)


def test_the_commands_and_events_are_registered(ctx: Ctx) -> None:
    make(ctx)
    assert set(ctx.commands_by_id) == {
        "php.phpstan_analyse_file",
        "php.phpstan_analyse_project",
        "php.phpstan_clear",
    }
    assert {"file_saved", "trust_changed"} <= set(ctx.handlers)


def test_a_save_runs_phpstan_for_that_file_and_shows_the_findings(ctx: Ctx) -> None:
    make(ctx)
    save(ctx, "src/A.php")
    (job,) = ctx.jobs
    assert job.files == [ROOT / "src" / "A.php"]
    job.finish(found({"src/A.php": [finding("Bad.", 3)]}))
    (d,) = ctx.collection.items[path("src/A.php")]
    assert (d.message, d.severity, d.line, d.source, d.code) == (
        "Bad.",
        "warning",
        2,
        "phpstan",
        "x.id",
    )
    assert ctx.messages == []  # a save is quiet


def test_severity_is_a_setting_and_a_tip_is_part_of_the_message(ctx: Ctx) -> None:
    ctx.values["phpstan.severity"] = "error"
    make(ctx)
    save(ctx, "A.php")
    tip = phpstan.Finding("Bad.", None, "", "Do this.")
    ctx.jobs[0].finish(found({"A.php": [tip]}))
    (d,) = ctx.collection.items[path("A.php")]
    assert (d.severity, d.line, d.code, d.message) == ("error", 0, None, "Bad.\nTip: Do this.")


def test_a_clean_file_loses_its_findings(ctx: Ctx) -> None:
    make(ctx)
    save(ctx, "A.php")
    ctx.jobs[0].finish(found({"A.php": [finding()]}))
    save(ctx, "A.php")
    ctx.jobs[1].finish(found())
    assert ctx.collection.items[path("A.php")] == []


def test_other_files_of_a_file_run_keep_theirs(ctx: Ctx) -> None:
    make(ctx)
    save(ctx, "A.php")
    ctx.jobs[0].finish(found({"A.php": [finding()], "B.php": [finding()]}))  # B: a trait of A
    save(ctx, "C.php")
    ctx.jobs[1].finish(found())
    assert ctx.collection.items[path("B.php")] != [] and ctx.collection.items[path("A.php")] != []


def test_only_php_files_of_the_project_and_only_when_on_save_is_on(ctx: Ctx) -> None:
    make(ctx)
    save(ctx, "README.md")
    ctx.handlers["file_saved"](SimpleNamespace(path=Path(ROOT.anchor) / "elsewhere" / "A.php"))
    ctx.handlers["file_saved"](SimpleNamespace(path=None))
    assert ctx.jobs == []
    ctx.values["phpstan.on_save"] = False
    save(ctx, "A.php")
    assert ctx.jobs == []
    save_ok = Path("src/B.PHP")
    ctx.values["phpstan.on_save"] = True
    save(ctx, str(save_ok))  # the suffix is compared in lower case
    assert len(ctx.jobs) == 1


def test_saves_while_a_run_is_going_wait_and_are_analysed_together(ctx: Ctx) -> None:
    make(ctx)
    save(ctx, "A.php")
    save(ctx, "B.php")
    save(ctx, "C.php")
    save(ctx, "B.php")
    assert len(ctx.jobs) == 1  # one run at a time per project
    ctx.jobs[0].finish(found())
    assert [j.files for j in ctx.jobs[1:]] == [[ROOT / "B.php", ROOT / "C.php"]]
    ctx.jobs[1].finish(found())
    assert len(ctx.jobs) == 2  # nothing waits any more


def test_a_queue_longer_than_a_batch_runs_in_several_runs(
    ctx: Ctx, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(phpstan_checker, "MAX_BATCH", 2)
    make(ctx)
    for name in "ABCDE":
        save(ctx, f"{name}.php")
    ctx.jobs[0].finish(found())
    ctx.jobs[1].finish(found())
    ctx.jobs[2].finish(found())
    assert [len(j.files) for j in ctx.jobs] == [1, 2, 2]


def test_the_project_command_replaces_a_running_run_and_drops_the_queue(ctx: Ctx) -> None:
    make(ctx)
    save(ctx, "A.php")
    save(ctx, "B.php")
    command(ctx, "analyse_project")
    first, project = ctx.jobs
    assert first.cancelled and project.files == []
    first.finish(found({"A.php": [finding()]}))  # a late answer of the replaced run: dropped
    assert ctx.collection.items == {}
    project.finish(found({"X.php": [finding()], "Y.php": [finding()]}, errors=("note",)))
    assert set(ctx.collection.items) == {path("X.php"), path("Y.php")}
    assert len(ctx.jobs) == 2  # the queue was dropped
    assert ctx.messages[-1] == "PHPStan: 2 findings in the project; note"


def test_a_project_run_replaces_all_findings(ctx: Ctx) -> None:
    make(ctx)
    save(ctx, "A.php")
    ctx.jobs[0].finish(found({"A.php": [finding()]}))
    command(ctx, "analyse_project")
    ctx.jobs[1].finish(found({"B.php": [finding()]}))
    assert (
        ctx.collection.items[path("A.php")] == [] and len(ctx.collection.items[path("B.php")]) == 1
    )


def test_the_file_command_says_what_it_does(ctx: Ctx) -> None:
    make(ctx)
    command(ctx, "analyse_file", dirty=True)
    assert "unsaved edits are not analysed" in ctx.messages[-1]
    ctx.jobs[0].finish(found({"src/A.php": [finding(), finding("Two.", 4)]}))
    assert ctx.messages[-1] == "PHPStan: 2 findings in A.php"
    command(ctx, "analyse_file", path=None)
    assert ctx.messages[-1] == "PHPStan: save the file first"


def test_the_findings_cap_is_said(ctx: Ctx) -> None:
    make(ctx)
    command(ctx, "analyse_project")
    ctx.jobs[0].finish(found({"A.php": [finding()]}, truncated=True))
    assert "only the first" in ctx.messages[-1]


def test_clear_removes_everything_and_stops_the_run(ctx: Ctx) -> None:
    make(ctx)
    save(ctx, "A.php")
    save(ctx, "B.php")
    ctx.jobs[0].finish(found({"A.php": [finding()]}))
    ctx.jobs[1].finish(found({"B.php": [finding()]}))
    save(ctx, "C.php")
    command(ctx, "clear")
    assert ctx.jobs[2].cancelled and ctx.collection.items == {}
    ctx.jobs[2].finish(found({"C.php": [finding()]}))
    assert ctx.collection.items == {}
    save(ctx, "D.php")  # works again
    assert len(ctx.jobs) == 4


def test_an_untrusted_folder_runs_nothing_and_says_so_once(ctx: Ctx) -> None:
    ctx.trusted = False
    make(ctx)
    save(ctx, "A.php")
    save(ctx, "B.php")
    assert ctx.jobs == [] and len(ctx.messages) == 1 and "not trusted" in ctx.messages[0]
    command(ctx, "analyse_project")  # a command always answers
    assert ctx.jobs == [] and len(ctx.messages) == 2
    ctx.trusted = True
    ctx.handlers["trust_changed"](None)
    ctx.trusted = False
    save(ctx, "A.php")
    assert len(ctx.messages) == 3  # told again after the trust changed
    ctx.trusted = True
    save(ctx, "A.php")
    assert len(ctx.jobs) == 1


def test_no_phpstan_is_one_quiet_hint_per_session(ctx: Ctx) -> None:
    make(ctx)
    missing = phpstan.Result(
        None, "PHPStan not found: composer require --dev phpstan/phpstan", missing=True
    )
    for _ in range(3):
        save(ctx, "A.php")
        ctx.jobs[-1].finish(missing)
    assert len(ctx.messages) == 1 and "composer require" in ctx.messages[0]
    assert ctx.logged == []  # not a warning in the log either
    command(ctx, "analyse_project")
    ctx.jobs[-1].finish(missing)
    assert len(ctx.messages) == 3  # the command's own answer comes with "analysing..." first


def test_a_failed_run_is_said_and_logged_with_the_command(ctx: Ctx) -> None:
    make(ctx)
    save(ctx, "A.php")
    ctx.jobs[0].finish(
        phpstan.Result(None, "failed (exit 255): boom", "phpstan analyse ...\nstderr")
    )
    assert ctx.messages == ["PHPStan: failed (exit 255): boom"]
    assert "phpstan analyse" in ctx.logged[0]
    save(ctx, "A.php")  # a failure does not block the next save
    assert len(ctx.jobs) == 2


def test_an_exception_in_a_run_is_logged_and_the_queue_goes_on(ctx: Ctx) -> None:
    make(ctx)
    save(ctx, "A.php")
    save(ctx, "B.php")
    ctx.jobs[0].on_error(RuntimeError("bug"))
    assert "RuntimeError: bug" in ctx.logged[0]
    assert ctx.jobs[1].files == [ROOT / "B.php"]


def test_disposing_cancels_the_runs(ctx: Ctx) -> None:
    make(ctx)
    save(ctx, "A.php")
    ctx.dispose()
    assert ctx.jobs[0].cancelled


def test_trust_taken_away_between_a_run_and_the_next_drops_the_queue(ctx: Ctx) -> None:
    make(ctx)
    save(ctx, "A.php")
    save(ctx, "B.php")
    ctx.trusted = False
    ctx.jobs[0].finish(found({"A.php": [finding()]}))
    assert len(ctx.jobs) == 1  # B was not started
    assert "not trusted" in ctx.messages[-1]
    ctx.trusted = True
    save(ctx, "B.php")  # nothing is stuck
    assert len(ctx.jobs) == 2


def test_trust_taken_away_during_a_run_stops_it_and_removes_the_findings(ctx: Ctx) -> None:
    make(ctx)
    save(ctx, "A.php")
    ctx.jobs[0].finish(found({"A.php": [finding()]}))
    save(ctx, "B.php")
    save(ctx, "C.php")
    ctx.trusted = False
    ctx.handlers["trust_changed"](None)
    assert ctx.jobs[1].cancelled and ctx.collection.items[path("A.php")] == []
    ctx.jobs[1].finish(found({"B.php": [finding()]}))  # a late answer: dropped
    assert path("B.php") not in ctx.collection.items and len(ctx.jobs) == 2
    ctx.trusted = True
    ctx.handlers["trust_changed"](None)  # trusted again: nothing to do
    save(ctx, "A.php")
    assert len(ctx.jobs) == 3


def test_findings_outside_the_project_are_not_shown_and_counted(ctx: Ctx) -> None:
    make(ctx)
    command(ctx, "analyse_project")
    outside = str(ROOT.parent / "other" / "X.php")
    inside = phpstan.Report(
        {
            str(ROOT / "A.php"): (finding(),),
            outside: (finding(), finding()),
            "/app/src/Y.php": (finding(),),
        }
    )
    ctx.jobs[0].finish(phpstan.Result(inside))
    assert set(ctx.collection.items) == {path("A.php")}
    assert "3 in files outside the project" in ctx.messages[-1]


def test_a_relative_path_of_the_report_is_the_projects(ctx: Ctx) -> None:
    make(ctx)
    command(ctx, "analyse_project")
    ctx.jobs[0].finish(phpstan.Result(phpstan.Report({"src/A.php": (finding(),)})))
    assert set(ctx.collection.items) == {path("src/A.php")}


@pytest.mark.skipif(sys.platform != "win32", reason="Windows paths")
def test_the_case_of_a_windows_path_does_not_matter(ctx: Ctx) -> None:
    make(ctx)
    command(ctx, "analyse_project")
    ctx.jobs[0].finish(
        phpstan.Result(phpstan.Report({str(ROOT).swapcase() + "\\A.php": (finding(),)}))
    )
    assert len(ctx.collection.items) == 1


def test_a_file_the_configuration_excludes_loses_its_findings_without_a_warning(ctx: Ctx) -> None:
    make(ctx)
    save(ctx, "A.php")
    ctx.jobs[0].finish(found({"A.php": [finding()]}))
    save(ctx, "A.php")
    ctx.jobs[1].finish(phpstan.Result(phpstan.Report(), excluded=True))
    assert ctx.collection.items[path("A.php")] == [] and ctx.logged == [] and ctx.messages == []


def test_a_queued_command_keeps_its_answer(ctx: Ctx) -> None:
    make(ctx)
    save(ctx, "A.php")
    command(ctx, "analyse_file")  # waits behind the save's run
    assert len(ctx.jobs) == 1
    ctx.jobs[0].finish(found())
    ctx.messages.clear()
    ctx.jobs[1].finish(found({"src/A.php": [finding()]}))
    assert ctx.messages[-1].endswith("1 finding in A.php")


def test_findings_are_kept_per_project(ctx: Ctx) -> None:
    make(ctx)
    save(ctx, "A.php")
    ctx.jobs[0].finish(found({"A.php": [finding()]}))
    ctx.root = ROOT.parent / "other"
    ctx.handlers["file_saved"](SimpleNamespace(path=ctx.root / "B.php"))
    ctx.jobs[1].finish(phpstan.Result(phpstan.Report()))  # nothing in the other project
    command(ctx, "analyse_project")
    ctx.jobs[2].finish(phpstan.Result(phpstan.Report()))  # a project run there
    assert ctx.collection.items[path("A.php")] != []  # the first project keeps its own


@pytest.mark.skipif(sys.platform != "win32", reason="WSL paths")
def test_a_wsl_project_is_refused_once(ctx: Ctx) -> None:
    ctx.root = Path("\\\\wsl.localhost\\Ubuntu\\home\\me\\shop")
    make(ctx)
    ctx.handlers["file_saved"](SimpleNamespace(path=ctx.root / "A.php"))
    ctx.handlers["file_saved"](SimpleNamespace(path=ctx.root / "B.php"))
    assert ctx.jobs == [] and len(ctx.messages) == 1 and "WSL" in ctx.messages[0]
