"""The editor side of the linters against a fake plugin context: when a run starts, the queue,
trust, what is said, what is shown and cleared. The runs are answered by hand."""

from __future__ import annotations

from collections.abc import Coroutine
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from css.lintkit import checker, linter
from css.stylelint import LINTER

ROOT = Path.cwd().resolve() / "shop"
Result, Checked, Finding = linter.Result, linter.Checked, linter.Finding


@dataclass
class View:
    path: Path | None
    content: str = "a {}"
    is_dirty: bool = False
    project_root: Path | None = ROOT

    def text(self) -> str:
        return self.content


@dataclass
class Job:
    files: list[Path]
    on_done: Any
    on_error: Any
    cancelled: bool = False

    def cancel(self) -> None:
        self.cancelled = True

    @property
    def names(self) -> list[str]:
        return [f.name for f in self.files]


@dataclass
class Ctx:
    trusted: bool = True
    views: list[View] = field(default_factory=list)
    values: dict[str, Any] = field(default_factory=dict)
    jobs: list[Job] = field(default_factory=list)
    calls: list[list[Path]] = field(default_factory=list)
    handlers: dict[str, Any] = field(default_factory=dict)
    by_id: dict[str, Any] = field(default_factory=dict)
    messages: list[str] = field(default_factory=list)
    logged: list[str] = field(default_factory=list)
    items: dict[str, list[Any]] = field(default_factory=dict)

    def diagnostics(self, name: str) -> Any:
        assert name == "stylelint"
        return SimpleNamespace(set=self.items.__setitem__, clear=self.items.clear)

    @property
    def commands(self) -> Any:
        return SimpleNamespace(register=self.by_id.__setitem__)

    @property
    def events(self) -> Any:
        return SimpleNamespace(on=self.handlers.__setitem__)

    @property
    def settings(self) -> Any:
        return SimpleNamespace(get_own=lambda key, default=None: self.values.get(key, default))

    @property
    def window(self) -> Any:
        return SimpleNamespace(
            project_root=ROOT, status_message=self.messages.append, views=lambda: self.views
        )

    @property
    def log(self) -> Any:
        return SimpleNamespace(error=self.logged.append, warning=self.logged.append)

    def is_trusted(self, path: Any = None) -> bool:
        return self.trusted

    def on_dispose(self, fn: Any) -> None:
        self.dispose = fn

    def run_async(self, work: Coroutine[Any, Any, Any], *, on_done: Any, on_error: Any) -> Job:
        work.close()
        self.jobs.append(Job(self.calls[-1], on_done, on_error))
        return self.jobs[-1]


@pytest.fixture
def ctx(monkeypatch: pytest.MonkeyPatch) -> Ctx:
    c = Ctx()

    def fake_check(_linter: Any, _root: Path, files: Any, _s: Any, *, trusted: bool) -> Any:
        assert trusted
        c.calls.append(list(files))

        async def nothing() -> None:
            return None

        return nothing()

    monkeypatch.setattr(linter, "check", fake_check)
    return c


def make(ctx: Ctx) -> None:
    checker.Checker(ctx, "css", LINTER).activate()  # type: ignore[arg-type]


def fire(ctx: Ctx, event: str, name: str) -> None:
    view = next((v for v in ctx.views if v.path == ROOT / name), View(ROOT / name))
    ctx.handlers[event](SimpleNamespace(view=view, path=view.path))


def command(ctx: Ctx, name: str, view: View | None = None) -> None:
    ctx.by_id[f"css.stylelint_{name}"](SimpleNamespace(view=view, window=ctx.window))


def found(*names: str, text: str | None = "a {}", **kw: Any) -> linter.Result:
    one = Finding("Empty block", "warning", 0, (2, 4), "block-no-empty")
    return Result({str(ROOT / n): Checked((one,), text) for n in names}, **kw)


def shown(ctx: Ctx) -> set[str]:
    return {Path(k).name for k, v in ctx.items.items() if v}


def test_the_commands_of_the_manifest_are_registered(ctx: Ctx) -> None:
    make(ctx)
    assert set(ctx.by_id) == {
        f"css.stylelint_{n}" for n in ("check_file", "check_project", "clear")
    }
    assert ctx.jobs == []


def test_open_files_are_checked_at_the_start(ctx: Ctx) -> None:
    ctx.views = [
        View(ROOT / "a.css"),
        View(ROOT / "b.SCSS"),
        View(ROOT / "c.js"),
        View(None),
        View(ROOT / "node_modules" / "x" / "d.css"),
        View(ROOT.parent / "e.css"),
        View(ROOT / "f.css", project_root=None),
    ]
    make(ctx)
    assert [j.names for j in ctx.jobs] == [["a.css", "b.SCSS"]]


@pytest.mark.parametrize(("event", "key"), [("file_opened", "on_open"), ("file_saved", "on_save")])
def test_opening_and_saving_check_the_file(ctx: Ctx, event: str, key: str) -> None:
    make(ctx)
    fire(ctx, event, "a.css")
    ctx.jobs[0].on_done(found("a.css"))
    (d,) = ctx.items[str(ROOT / "a.css")]
    assert (d.message, d.severity, d.source, d.code) == (
        "Empty block",
        "warning",
        "stylelint",
        "block-no-empty",
    )
    assert (d.region.begin, d.region.end, d.line) == (2, 4, None)
    assert ctx.messages == []  # quiet: nobody asked
    ctx.values[f"stylelint.{key}"] = False
    fire(ctx, event, "a.css")
    assert len(ctx.jobs) == 1


def test_files_that_come_during_a_run_are_checked_together(ctx: Ctx) -> None:
    make(ctx)
    for name in ("a.css", "b.css", "c.css", "b.css"):
        fire(ctx, "file_saved", name)
    assert [j.names for j in ctx.jobs] == [["a.css"]]
    ctx.jobs[0].on_done(Result())
    assert [j.names for j in ctx.jobs] == [["a.css"], ["b.css", "c.css"]]
    ctx.jobs[1].on_done(Result())
    assert len(ctx.jobs) == 2


def test_a_fixed_file_loses_its_problems_and_others_keep_theirs(ctx: Ctx) -> None:
    make(ctx)
    for name in ("a.css", "b.css"):
        fire(ctx, "file_saved", name)
        ctx.jobs[-1].on_done(found(name))
    fire(ctx, "file_saved", "a.css")
    ctx.jobs[-1].on_done(Result())
    assert shown(ctx) == {"b.css"}


def test_a_failed_run_keeps_what_is_shown_and_is_said_once(ctx: Ctx) -> None:
    make(ctx)
    fire(ctx, "file_saved", "a.css")
    ctx.jobs[-1].on_done(found("a.css"))
    for _ in range(3):
        fire(ctx, "file_saved", "a.css")
        failed = Result(failure="failed (exit 1): boom", unanswered={ROOT / "a.css"})
        ctx.jobs[-1].on_done(failed)
    assert shown(ctx) == {"a.css"}
    assert ctx.messages == ["Stylelint: failed (exit 1): boom"] and len(ctx.logged) == 1


def test_a_project_without_the_linter_is_said_only_when_asked(ctx: Ctx) -> None:
    make(ctx)
    fire(ctx, "file_saved", "a.css")
    ctx.jobs[-1].on_done(Result(not_set_up="not found"))
    assert ctx.messages == [] and ctx.logged == []
    command(ctx, "check_file", View(ROOT / "a.css"))
    ctx.jobs[-1].on_done(Result(not_set_up="not found"))
    assert ctx.messages[-1] == "Stylelint: not found"


def test_an_untrusted_folder_runs_nothing_until_it_is_trusted(ctx: Ctx) -> None:
    ctx.trusted = False
    ctx.views = [View(ROOT / "a.css")]
    make(ctx)
    fire(ctx, "file_opened", "a.css")
    assert ctx.messages == []
    fire(ctx, "file_saved", "a.css")
    fire(ctx, "file_saved", "a.css")
    assert len(ctx.messages) == 1 and "not trusted" in ctx.messages[0]
    command(ctx, "check_project")
    assert len(ctx.messages) == 2 and ctx.jobs == []
    ctx.trusted = True
    ctx.handlers["trust_changed"](None)
    assert [j.names for j in ctx.jobs] == [["a.css"]]


def test_trust_taken_away_ends_the_run_and_removes_the_problems(ctx: Ctx) -> None:
    make(ctx)
    fire(ctx, "file_saved", "a.css")
    ctx.jobs[-1].on_done(found("a.css"))
    fire(ctx, "file_saved", "b.css")
    ctx.trusted = False
    ctx.handlers["trust_changed"](None)
    assert ctx.jobs[-1].cancelled and shown(ctx) == set()
    ctx.jobs[-1].on_done(found("b.css"))  # a late answer
    assert shown(ctx) == set()


def test_the_project_command_replaces_a_run_and_what_was_shown(ctx: Ctx) -> None:
    make(ctx)
    fire(ctx, "file_saved", "a.css")
    ctx.jobs[-1].on_done(found("a.css"))
    fire(ctx, "file_saved", "b.css")
    fire(ctx, "file_saved", "c.css")
    command(ctx, "check_project")
    assert ctx.jobs[1].cancelled and ctx.jobs[2].files == []
    ctx.jobs[1].on_done(found("b.css"))  # late: dropped
    ctx.jobs[2].on_done(found("x.css", "y.css", outside=2, truncated=True))
    assert shown(ctx) == {"x.css", "y.css"} and len(ctx.jobs) == 3
    assert ctx.messages[-1].startswith("Stylelint: 2 problems in the project (only the first")
    assert "2 in files outside" in ctx.messages[-1]


def test_a_failed_project_run_removes_nothing(ctx: Ctx) -> None:
    make(ctx)
    fire(ctx, "file_saved", "a.css")
    ctx.jobs[-1].on_done(found("a.css"))
    command(ctx, "check_project")
    ctx.jobs[-1].on_done(Result(failure="stopped after 60 s"))
    assert shown(ctx) == {"a.css"} and ctx.messages[-1] == "Stylelint: stopped after 60 s"


def test_the_file_command_answers(ctx: Ctx) -> None:
    make(ctx)
    command(ctx, "check_file", None)
    command(ctx, "check_file", View(ROOT / "a.js"))
    assert "save the file first" in ctx.messages[0] and "a.js is not" in ctx.messages[1]
    command(ctx, "check_file", View(ROOT / "a.css", is_dirty=True))
    assert "unsaved edits" in ctx.messages[-1]
    ctx.jobs[-1].on_done(found("a.css"))
    assert ctx.messages[-1] == "Stylelint: 1 problem in a.css"


def test_a_command_that_waits_keeps_its_answer(ctx: Ctx) -> None:
    make(ctx)
    fire(ctx, "file_saved", "b.css")
    command(ctx, "check_file", View(ROOT / "a.css"))
    ctx.jobs[0].on_done(Result())
    ctx.jobs[1].on_done(Result())
    assert ctx.messages[-1] == "Stylelint: 0 problems in a.css"


def test_clear_and_dispose_end_the_runs(ctx: Ctx) -> None:
    make(ctx)
    fire(ctx, "file_saved", "a.css")
    ctx.jobs[-1].on_done(found("a.css"))
    fire(ctx, "file_saved", "a.css")
    command(ctx, "clear")
    assert ctx.jobs[-1].cancelled and shown(ctx) == set()
    fire(ctx, "file_saved", "a.css")  # works again
    ctx.dispose()
    assert ctx.jobs[-1].cancelled and len(ctx.jobs) == 3


def test_what_was_typed_since_the_save_moves_the_problems(ctx: Ctx) -> None:
    ctx.views = [
        View(ROOT / "a.css", "\n\na {}", is_dirty=True),
        View(ROOT / "b.css", "a { color: red }", is_dirty=True),
    ]
    make(ctx)
    ctx.jobs[-1].on_done(found("a.css", "b.css"))
    (d,) = ctx.items[str(ROOT / "a.css")]
    assert (d.region.begin, d.region.end) == (4, 6)
    assert ctx.items[str(ROOT / "b.css")] == []  # the edit is where the problem was


def test_a_problem_without_a_place_marks_its_line(ctx: Ctx) -> None:
    make(ctx)
    fire(ctx, "file_saved", "a.css")
    result = Result({str(ROOT / "a.css"): Checked((Finding("m", "error", 3),), None)})
    ctx.jobs[-1].on_done(result)
    (d,) = ctx.items[str(ROOT / "a.css")]
    assert (d.line, d.region, d.severity, d.code) == (3, None, "error", None)


def test_an_exception_in_a_run_is_logged_and_the_queue_goes_on(ctx: Ctx) -> None:
    make(ctx)
    fire(ctx, "file_saved", "a.css")
    fire(ctx, "file_saved", "b.css")
    ctx.jobs[0].on_error(RuntimeError("bug"))
    assert "RuntimeError: bug" in ctx.logged[0] and ctx.jobs[1].names == ["b.css"]
