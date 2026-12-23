"""PHPStan's findings as the pack's diagnostics (squiggles, the Problems pane): after a save of
a PHP file of a trusted project, and by command for the active file or the whole project.

One run at a time per project: a save while a run is going is queued (the files that wait are
analysed together in the next run), the command for the whole project replaces whatever runs.
PHPStan reads the files on disk: unsaved edits are not analysed. Never in an untrusted folder
(PHPStan loads the project's code: its autoloader, bootstrap files and extensions); the
reason is said once, not on every save. No PHPStan in the project is one quiet hint per
session, not an error per save.

Based on untitled3000-plugins#19 by bstaniszczak.
"""

from __future__ import annotations

import contextlib
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from untitled3000 import api

from . import phpstan

LABEL = "PHPStan"
SOURCE = "phpstan"
SUFFIXES = frozenset({".php", ".phtml", ".php8"})
#: files one queued run takes at most (a command line has limits; the rest waits a run more)
MAX_BATCH = 50


@dataclass(slots=True)
class Run:
    """The state of one project."""

    task: api.Task | None = None
    project: bool = False  # the running run analyses the whole project
    pending: set[Path] = field(default_factory=set)  # saved while a run was going
    token: int = 0  # tells a finished run from one that was replaced
    announce: bool = False  # a queued run is owed an answer in the status bar


class Checker:
    """The pack's PHPStan runtime (one per activation)."""

    def __init__(self, ctx: api.PluginContext) -> None:
        self.ctx = ctx
        self.collection = ctx.diagnostics(SOURCE)
        self._runs: dict[Path, Run] = {}
        self._shown: dict[Path, set[str]] = {}  # per project: files that show findings of ours
        self._told_untrusted = False
        self._told_missing = False
        self._told_wsl = False

    def activate(self) -> None:
        commands = self.ctx.commands
        commands.register("php.phpstan_analyse_file", self.analyse_file_command)
        commands.register("php.phpstan_analyse_project", self.analyse_project_command)
        commands.register("php.phpstan_clear", self.clear_command)
        self.ctx.events.on("file_saved", self._on_saved)
        with contextlib.suppress(Exception):  # an editor without the event
            self.ctx.events.on("trust_changed", self._on_trust_changed)
        self.ctx.on_dispose(self._cancel_all)

    # -- settings, trust ------------------------------------------------------------------
    def settings(self) -> phpstan.Settings:
        return phpstan.Settings.from_lookup(self.ctx.settings.get_own)

    def _root(self, window: api.Window | None = None) -> Path | None:
        window = window or self.ctx.window
        return window.project_root if window is not None else None

    def _trusted(self, root: Path) -> bool:
        try:
            return self.ctx.is_trusted(root) is True
        except Exception:
            return False

    def _usable(self, root: Path | None, *, quiet: bool) -> bool:
        """A project PHPStan may run in; says why not (once, when ``quiet`` - a save)."""
        if root is None:
            if not quiet:
                self._status(f"{LABEL}: open the project's folder first")
            return False
        if sys.platform == "win32" and str(root).lower().startswith(
            ("\\\\wsl$", "\\\\wsl.localhost")
        ):
            if not (quiet and self._told_wsl):
                self._told_wsl = True
                self._status(f"{LABEL}: projects inside WSL are not supported")
            return False
        if not self._trusted(root):
            if not (quiet and self._told_untrusted):
                self._told_untrusted = True
                self._status(
                    f"{LABEL}: this folder is not trusted - PHPStan loads the project's code; "
                    "trust the folder first (Project: Trust This Folder)"
                )
            return False
        return True

    def _on_trust_changed(self, _event: Any) -> None:
        """Whatever runs or waits in a folder that is no longer trusted ends, and what it
        showed goes (PHPStan's findings came from running the project's code)."""
        self._told_untrusted = False
        for root in {*self._runs, *self._shown}:
            if self._trusted(root):
                continue
            run = self._runs.pop(root, None)
            if run is not None:
                run.pending.clear()
                self._cancel(run)
            self._clear_root(root)

    def _clear_root(self, root: Path) -> None:
        for name in self._shown.pop(root, set()):
            self.collection.set(name, [])

    # -- commands, events -----------------------------------------------------------------
    def analyse_file_command(self, c: api.CommandContext) -> None:
        view = c.view
        if view is None or view.path is None:
            self._status(f"{LABEL}: save the file first")
            return
        root = self._root(c.window)
        if self._usable(root, quiet=False):
            assert root is not None
            note = " (the saved file: unsaved edits are not analysed)" if view.is_dirty else ""
            self._status(f"{LABEL}: analysing {view.path.name}{note}...")
            self._request(root, Path(view.path), announce=True)

    def analyse_project_command(self, c: api.CommandContext) -> None:
        root = self._root(c.window)
        if self._usable(root, quiet=False):
            assert root is not None
            self._status(f"{LABEL}: analysing the project...")
            self._request(root, None, announce=True)

    def clear_command(self, _c: api.CommandContext) -> None:
        self._cancel_all()
        self.collection.clear()
        self._shown.clear()

    def _on_saved(self, event: api.Event) -> None:
        path = event.path
        if path is None or Path(path).suffix.lower() not in SUFFIXES:
            return
        root = self._root()
        if root is None or not Path(path).is_relative_to(root):
            return
        if not self.settings().on_save or not self._usable(root, quiet=True):
            return
        self._request(root, Path(path), announce=False)

    # -- the runs -------------------------------------------------------------------------
    def _request(self, root: Path, file: Path | None, *, announce: bool) -> None:
        """``file`` None: the whole project (replaces a run that is going); a file waits
        when a run is going."""
        run = self._runs.setdefault(root, Run())
        if file is None:
            self._cancel(run)
            run.pending.clear()
            run.announce = False
            self._start(root, run, [], announce)
        elif run.task is not None:
            run.pending.add(file)
            run.announce = run.announce or announce
        else:
            self._start(root, run, [file], announce)

    def _start(self, root: Path, run: Run, files: list[Path], announce: bool) -> None:
        run.project = not files
        run.token += 1
        token = run.token

        def finish() -> bool:
            """Is this run still the current one? Then it is over: start what waits."""
            if run.token != token:
                return False
            run.task = None
            return True

        def done(result: phpstan.Result) -> None:
            if finish():
                self._show(root, files, result, announce)
                self._next(root, run)

        def failed(exc: BaseException) -> None:
            if finish():
                self.ctx.log.error(f"{LABEL}: {type(exc).__name__}: {exc}")
                self._next(root, run)

        task = self.ctx.run_async(
            phpstan.analyse(root, files, self.settings(), trusted=self._trusted(root)),
            on_done=done,
            on_error=failed,
        )
        if not task.done and run.token == token:
            run.task = task

    def _next(self, root: Path, run: Run) -> None:
        if run.pending and not self._usable(root, quiet=True):
            run.pending.clear()  # the trust was taken away meanwhile
        if run.pending:
            batch = sorted(run.pending)[:MAX_BATCH]
            run.pending.difference_update(batch)
            announce, run.announce = run.announce, False
            self._start(root, run, batch, announce=announce)
        elif self._runs.get(root) is run:
            del self._runs[root]

    def _cancel(self, run: Run) -> None:
        run.token += 1  # whatever is running is no longer current
        if run.task is not None:
            run.task.cancel()
            run.task = None

    def _cancel_all(self) -> None:
        runs, self._runs = self._runs, {}
        for run in runs.values():
            run.pending.clear()
            self._cancel(run)

    # -- the result -----------------------------------------------------------------------
    def _show(self, root: Path, files: list[Path], result: phpstan.Result, announce: bool) -> None:
        if result.report is None:
            self._failed(result, announce)
            return
        severity: api.DiagnosticSeverity = self.settings().severity  # type: ignore[assignment]
        by_file: dict[str, tuple[phpstan.Finding, ...]] = {}
        outside = 0
        base = os.path.normcase(os.path.abspath(root))
        for name, found in result.report.files.items():
            full = os.path.abspath(name if os.path.isabs(name) else os.path.join(root, name))
            norm = os.path.normcase(full)
            if norm != base and not norm.startswith(base.rstrip(os.sep) + os.sep):
                outside += len(found)  # a path of a container, another folder: not ours
                continue
            by_file[full] = (*by_file.get(full, ()), *found)
        shown = self._shown.setdefault(root, set())
        # a project run replaces everything of the project; a file run those files (and what
        # it reports for others, e.g. a trait the file uses)
        stale = set(shown) if not files else {os.path.abspath(f) for f in files}
        if result.excluded:  # the configuration excludes the file: nothing to show
            by_file = {}
        for name in stale - by_file.keys():
            self.collection.set(name, [])
            shown.discard(name)
        for name, found in by_file.items():
            self.collection.set(name, to_diagnostics(found, severity))
            shown.add(name)
        for problem in result.report.errors:
            self.ctx.log.warning(f"{LABEL}: {problem}")
        if announce or result.report.errors or result.report.truncated:
            count = result.report.count
            what = files[0].name if len(files) == 1 else "the project"
            text = f"{LABEL}: {count} finding{'s' * (count != 1)} in {what}"
            if result.report.truncated:
                text += f" (only the first {phpstan.MAX_FINDINGS} are shown)"
            if outside:
                text += f" ({outside} in files outside the project, not shown)"
            if result.report.errors:
                text += f"; {result.report.errors[0]}"
            self._status(text)

    def _failed(self, result: phpstan.Result, announce: bool) -> None:
        line = f"{LABEL}: {result.message}"
        if result.missing:
            # no PHPStan in the project is not an error: one hint per session, however
            # many files are saved; a command always answers
            if announce or not self._told_missing:
                self._status(line)
            self._told_missing = True
            return
        self.ctx.log.warning(f"{line}\n{result.detail}" if result.detail else line)
        self._status(line)

    def _status(self, text: str) -> None:
        window = self.ctx.window
        if window is not None:
            window.status_message(text)


def to_diagnostics(
    found: tuple[phpstan.Finding, ...], severity: api.DiagnosticSeverity
) -> list[api.Diagnostic]:
    return [
        api.Diagnostic(
            f.text,
            severity=severity,
            line=(f.line or 1) - 1,
            source=SOURCE,
            code=f.identifier or None,
        )
        for f in found
    ]


def register(ctx: api.PluginContext) -> None:
    Checker(ctx).activate()
