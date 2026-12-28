"""A project's linter as problems of the editor (squiggles, the Problems pane): when a file is
opened, after each save, and by command for the active file or the whole project.

One run at a time per project: files that come while a run is going are checked together in the
next one; the command for the whole project replaces whatever runs. The linter reads the files
on disk: unsaved edits are not checked. Never in an untrusted folder (a linter's configuration
and plugins are code of the project).

Quiet unless asked: a project without the linter or without a configuration for it is said only
in answer to a command, and a failure (a broken configuration) once until it changes, not on
every save.
"""

from __future__ import annotations

import contextlib
import os
import sys
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from untitled3000 import api

from . import linter as lint
from .locate import Shift

#: files one run takes at most (a command line has limits; the rest waits a run more)
MAX_BATCH = 50


@dataclass(slots=True)
class Project:
    """The state of one project folder."""

    task: api.Task | None = None
    pending: set[Path] = field(default_factory=set)  # came while a run was going
    announce: bool = False  # what waits is owed an answer in the status bar
    token: int = 0  # tells a finished run from one that was replaced
    shown: set[str] = field(default_factory=set)  # files that show findings of ours
    told: str = ""  # the failure said last


class Checker:
    """One linter of a pack (one per activation). ``pack``: the plugin's name, the first part
    of its command ids."""

    def __init__(self, ctx: api.PluginContext, pack: str, linter: lint.Linter) -> None:
        self.ctx = ctx
        self.pack = pack
        self.linter = linter
        self.collection = ctx.diagnostics(linter.key)
        self._projects: dict[Path, Project] = {}
        self._told_untrusted = False

    def activate(self) -> None:
        prefix = f"{self.pack}.{self.linter.key}"
        commands = self.ctx.commands
        commands.register(f"{prefix}_check_file", self.check_file_command)
        commands.register(f"{prefix}_check_project", self.check_project_command)
        commands.register(f"{prefix}_clear", self.clear_command)
        self.ctx.events.on("file_opened", self._on_opened)
        self.ctx.events.on("file_saved", self._on_saved)
        with contextlib.suppress(Exception):  # an editor without the event
            self.ctx.events.on("trust_changed", self._on_trust_changed)
        self.ctx.on_dispose(self._cancel_all)
        self._check_open()  # the file whose opening started the pack, a restored session

    # -- settings, trust ------------------------------------------------------------------
    def settings(self) -> lint.Settings:
        return lint.Settings.from_lookup(self.linter.key, self.ctx.settings.get_own)

    def _trusted(self, root: Path) -> bool:
        try:
            return self.ctx.is_trusted(root) is True
        except Exception:
            return False

    def _refusal(self, root: Path | None) -> str:
        """Why nothing can run for the project folder ``root`` ("": it can)."""
        if root is None:
            return "open the project's folder first"
        if sys.platform == "win32" and str(root).lower().startswith(
            ("\\\\wsl$", "\\\\wsl.localhost")
        ):
            return "projects inside WSL are not supported"
        if not self._trusted(root):
            return (
                "this folder is not trusted - a linter runs code of the project; trust the "
                "folder first (Project: Trust This Folder)"
            )
        return ""

    def _on_trust_changed(self, _event: Any) -> None:
        """What runs in a folder that is no longer trusted ends and what it showed goes; the
        open files of one that is trusted now are checked."""
        self._told_untrusted = False
        for root, project in list(self._projects.items()):
            if not self._trusted(root):
                self._cancel(project)
                self._show_nothing(project, set(project.shown))
                del self._projects[root]
        self._check_open()

    # -- commands, events -----------------------------------------------------------------
    def check_file_command(self, c: api.CommandContext) -> None:
        view = c.view
        if view is None or view.path is None:
            self._status("save the file first")
            return
        path = Path(view.path)
        root = view.project_root
        refusal = self._refusal(root)
        if refusal:
            self._status(refusal)
        elif root is None or not self._takes(path, root):
            self._status(f"{path.name} is not a file of this project it checks")
        else:
            note = " (the saved file: unsaved edits are not checked)" if view.is_dirty else ""
            self._status(f"checking {path.name}{note}...")
            self._request(root, [path], announce=True)

    def check_project_command(self, c: api.CommandContext) -> None:
        window = c.window or self.ctx.window
        root = window.project_root if window is not None else None
        refusal = self._refusal(root)
        if refusal or root is None:
            self._status(refusal)
            return
        self._status("checking the project...")
        project = self._projects.setdefault(root, Project())
        self._cancel(project)
        self._start(root, project, [], announce=True)

    def clear_command(self, _c: api.CommandContext) -> None:
        self._cancel_all()
        self.collection.clear()
        self._projects.clear()

    def _on_opened(self, event: api.Event) -> None:
        if self.settings().on_open:
            self._automatic([event.view])

    def _on_saved(self, event: api.Event) -> None:
        if self.settings().on_save:
            self._automatic([event.view], saved=True)

    def _check_open(self) -> None:
        window = self.ctx.window
        if window is not None and self.settings().on_open:
            self._automatic(window.views())

    def _takes(self, path: Path, root: Path) -> bool:
        return (
            path.suffix.lower() in self.linter.suffixes
            and path.is_relative_to(root)
            and "node_modules" not in path.relative_to(root).parts
        )

    def _automatic(self, views: Iterable[api.View | None], *, saved: bool = False) -> None:
        """Check the files of ``views`` without being asked: only a save in an untrusted
        folder is answered, once."""
        files: dict[Path, list[Path]] = {}
        for view in views:
            if view is None or view.path is None:
                continue
            path, root = Path(view.path), view.project_root
            if root is None or not self._takes(path, root):
                continue
            refusal = self._refusal(root)
            if not refusal:
                files.setdefault(root, []).append(path)
            elif saved and not self._told_untrusted:
                self._told_untrusted = True
                self._status(refusal)
        for root, paths in files.items():
            self._request(root, paths, announce=False)

    # -- the runs -------------------------------------------------------------------------
    def _request(self, root: Path, files: list[Path], *, announce: bool) -> None:
        project = self._projects.setdefault(root, Project())
        project.pending.update(files)
        project.announce = project.announce or announce
        if project.task is None:
            self._next(root, project)

    def _next(self, root: Path, project: Project) -> None:
        """Start what waits."""
        if not project.pending:
            return
        if self._refusal(root):  # the trust was taken away meanwhile
            project.pending.clear()
            return
        batch = sorted(project.pending)[:MAX_BATCH]
        project.pending.difference_update(batch)
        announce, project.announce = project.announce, False
        self._start(root, project, batch, announce=announce)

    def _start(self, root: Path, project: Project, files: list[Path], *, announce: bool) -> None:
        project.token += 1
        token = project.token

        def finished() -> bool:
            """Is this run still the current one? Then it is over."""
            if project.token != token:
                return False
            project.task = None
            project.token += 1
            return True

        def done(result: lint.Result) -> None:
            if finished():
                try:
                    self._show(project, files, result, announce)
                finally:
                    self._next(root, project)

        def failed(exc: BaseException) -> None:
            if finished():
                self.ctx.log.error(f"{self.linter.label}: {type(exc).__name__}: {exc}")
                self._next(root, project)

        task = self.ctx.run_async(
            lint.check(self.linter, root, files, self.settings(), trusted=self._trusted(root)),
            on_done=done,
            on_error=failed,
        )
        if project.token == token:
            project.task = task

    def _cancel(self, project: Project) -> None:
        project.token += 1  # whatever is running is no longer current
        project.pending.clear()
        project.announce = False
        if project.task is not None:
            project.task.cancel()
            project.task = None

    def _cancel_all(self) -> None:
        for project in self._projects.values():
            self._cancel(project)

    # -- the result -----------------------------------------------------------------------
    def _show_nothing(self, project: Project, names: set[str]) -> None:
        for name in names:
            self.collection.set(name, [])
        project.shown -= names

    def _show(
        self, project: Project, files: list[Path], result: lint.Result, announce: bool
    ) -> None:
        if files:
            answered = {str(f) for f in files if f not in result.unanswered}
        else:  # a project run replaces everything, unless it failed
            answered = set() if result.failure else set(project.shown)
        self._show_nothing(project, (answered - result.files.keys()) & project.shown)
        if result.files:
            open_views = self._open_views()
            for name, checked in result.files.items():
                self.collection.set(name, self._diagnostics(name, checked, open_views))
                project.shown.add(name)
        self._report(project, files, result, announce)

    def _open_views(self) -> dict[str, api.View]:
        window = self.ctx.window
        views = window.views() if window is not None else []
        return {os.path.normcase(str(v.path)): v for v in views if v.path is not None}

    def _diagnostics(
        self, name: str, checked: lint.Checked, open_views: dict[str, api.View]
    ) -> list[api.Diagnostic]:
        """The findings as the editor's, at their places in the text as it is **now**: what
        was typed since the save moves them, a finding in an edited place is left out."""
        view = open_views.get(os.path.normcase(name))
        shift = None
        if view is not None and view.is_dirty and checked.text is not None:
            shift = Shift(checked.text, view.text())
        out: list[api.Diagnostic] = []
        for f in checked.findings:
            span = f.span
            if span is not None and shift is not None:
                span = shift(*span)
                if span is None:
                    continue
            where: dict[str, Any] = (
                {"line": f.line} if span is None else {"region": api.Region(*span)}
            )
            severity: api.DiagnosticSeverity = "error" if f.severity == "error" else "warning"
            out.append(
                api.Diagnostic(
                    f.text, severity=severity, source=self.linter.key, code=f.code or None, **where
                )
            )
        return out

    def _report(
        self, project: Project, files: list[Path], result: lint.Result, announce: bool
    ) -> None:
        """The status bar and the log: a command is always answered; a run nobody asked for
        only when it failed in a way that was not said yet."""
        if result.failure:
            if announce or result.failure != project.told:
                self.ctx.log.warning(f"{self.linter.label}: {result.failure}\n{result.detail}")
                self._status(result.failure)
            project.told = result.failure
            return
        project.told = ""
        if not announce:
            return
        if result.not_set_up and not result.count:
            self._status(result.not_set_up)
            return
        count = result.count
        what = files[0].name if len(files) == 1 else f"{len(files)} files" if files else ""
        text = f"{count} problem{'s' * (count != 1)} in {what or 'the project'}"
        if result.truncated:
            text += f" (only the first {lint.MAX_FINDINGS} are shown)"
        if result.outside:
            text += f" ({result.outside} in files outside the project, not shown)"
        self._status(text)

    def _status(self, text: str) -> None:
        window = self.ctx.window
        if window is not None:
            window.status_message(f"{self.linter.label}: {text}")
