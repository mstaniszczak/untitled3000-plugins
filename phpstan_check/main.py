"""PHPStan: the project's ``phpstan`` findings as diagnostics (squiggles, Problems pane).

``phpstan analyse --error-format=json --no-progress --no-interaction [extra_args] [file]``
runs in the project folder (where ``phpstan.neon`` / ``phpstan.neon.dist`` /
``phpstan.dist.neon`` is): for the saved file after each save (setting ``on_save``), for the
active file or for the whole project by command. PHPStan reads the files on disk — unsaved
edits are not analysed.

Only in a trusted folder: PHPStan loads the project's code (its autoloader, bootstrap files,
extensions). The tool is ``tool_path``, else the project's ``vendor/bin/phpstan``, else the
one on ``PATH`` (:mod:`formatkit.lookup`).
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import shlex
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from untitled3000 import api

from . import report
from .formatkit import lookup, process, wslrun
from .formatkit.engine import IS_WINDOWS, first_line

NAME = "phpstan_check"
LABEL = "PHPStan"
TOOL = "phpstan"
BIN_DIRS = ("vendor/bin",)
SUFFIXES = frozenset({".php"})
DEFAULT_TIMEOUT = 60.0
SEVERITIES = ("error", "warning", "info", "hint")
#: PHPStan's exit codes: 0 clean, 1 findings (or a failed run — then there is no report)
FOUND = 1


@dataclass(frozen=True, slots=True)
class Settings:
    on_save: bool = True
    timeout_s: float = DEFAULT_TIMEOUT
    severity: api.DiagnosticSeverity = "warning"
    extra_args: tuple[str, ...] = ()
    tool_path: tuple[str, ...] = ()

    @classmethod
    def from_lookup(cls, get: Callable[[str, Any], Any]) -> Settings:
        """From ``get(key, default)``; wrong types → the defaults."""
        on_save = get("on_save", True)
        timeout = get("timeout_s", DEFAULT_TIMEOUT)
        if isinstance(timeout, bool) or not isinstance(timeout, int | float) or timeout <= 0:
            timeout = DEFAULT_TIMEOUT
        severity = get("severity", "warning")
        extra = get("extra_args", [])
        if isinstance(extra, str):
            extra_args = tuple(shlex.split(extra))
        elif isinstance(extra, list) and all(isinstance(a, str) for a in extra):
            extra_args = tuple(extra)
        else:
            extra_args = ()
        return cls(
            on_save=on_save if isinstance(on_save, bool) else True,
            timeout_s=float(timeout),
            severity=severity if severity in SEVERITIES else "warning",
            extra_args=extra_args,
            tool_path=lookup.parse_tool_path(get("tool_path", "")),
        )


@dataclass(frozen=True, slots=True)
class Result:
    report: report.Report | None  # None: the run failed
    message: str = ""  # why it failed
    detail: str = ""  # the command and what it printed, for the log


def build_args(extra: tuple[str, ...], file: Path | None) -> list[str]:
    args = ["analyse", "--error-format=json", "--no-progress", "--no-interaction", *extra]
    if file is not None:
        args.append(str(file))
    return args


async def analyse(root: Path, file: Path | None, settings: Settings) -> Result:
    """One PHPStan run in ``root`` (a trusted folder) for ``file`` (None: the paths of the
    project's configuration). Never raises for a failed tool."""
    try:
        resolved = await asyncio.to_thread(
            lookup.resolve_native,
            TOOL,
            root=root,
            tool_path=settings.tool_path,
            bin_dirs=BIN_DIRS,
            uvx=False,
        )
    except lookup.ConfigError as e:
        return Result(None, f"{e} (setting {NAME}.tool_path)")
    except lookup.ToolNotFound as e:
        return Result(None, str(e))
    argv = (*resolved.argv, *build_args(settings.extra_args, file))
    display = shlex.join(argv)
    try:
        done = await process.run(
            argv, stdin=b"", cwd=str(root), env=dict(os.environ), timeout=settings.timeout_s
        )
    except OSError as e:
        return Result(None, f"cannot start {LABEL}: {e}", display)
    stderr = done.stderr.decode("utf-8", errors="replace")
    stdout = done.stdout.decode("utf-8", errors="replace")
    detail = f"{display}\n{stderr}".rstrip()
    if done.timed_out:
        return Result(
            None, f"timed out after {settings.timeout_s:g} s (setting {NAME}.timeout_s)", detail
        )
    try:
        parsed = report.parse(stdout)
    except report.ReportError:
        said = first_line(stderr) or first_line(stdout) or "no message"
        return Result(None, f"failed (exit {done.returncode}): {said}", f"{detail}\n{stdout}")
    if not parsed.files and parsed.errors and done.returncode not in (0, FOUND):
        return Result(None, f"failed: {parsed.errors[0]}", detail)
    return Result(parsed, detail=detail)


def to_diagnostics(
    found: tuple[report.Finding, ...], severity: api.DiagnosticSeverity
) -> list[api.Diagnostic]:
    return [
        api.Diagnostic(
            f.text,
            severity=severity,
            line=(f.line or 1) - 1,
            source=TOOL,
            code=f.identifier or None,
        )
        for f in found
    ]


class Checker:
    """The plugin's runtime (created in ``activate``)."""

    def __init__(self, ctx: api.PluginContext) -> None:
        self.ctx = ctx
        self.collection = ctx.diagnostics(TOOL)
        self._tasks: dict[str, api.Task] = {}  # by what is analysed ("" = the project)
        self._shown: set[str] = set()  # the files that have diagnostics of ours
        self._told_untrusted = False

    def activate(self) -> None:
        commands = self.ctx.commands
        commands.register(f"{NAME}.analyse_file", self.analyse_file_command, when="syntax == 'php'")
        commands.register(f"{NAME}.analyse_project", self.analyse_project_command)
        commands.register(f"{NAME}.clear", self.clear_command)
        self.ctx.events.on("file_saved", self._on_saved)
        with contextlib.suppress(Exception):  # an editor that does not know the event
            self.ctx.events.on("trust_changed", self._on_trust_changed)
        self.ctx.on_dispose(self._cancel_all)

    # -- settings, trust ----------------------------------------------------------------------
    def settings(self) -> Settings:
        return Settings.from_lookup(self.ctx.settings.get_own)

    def _root(self, window: api.Window | None = None) -> Path | None:
        window = window or self.ctx.window
        return window.project_root if window is not None else None

    def _usable(self, root: Path | None, *, quiet: bool) -> bool:
        """A project folder PHPStan may run in; says why not (once for a save)."""
        if root is None:
            if not quiet:
                self._status(f"{LABEL}: open the project's folder first")
            return False
        if IS_WINDOWS and wslrun.wsl_parts(root) is not None:
            if not quiet:
                self._status(f"{LABEL}: projects inside WSL are not supported yet")
            return False
        try:
            trusted = self.ctx.is_trusted(root) is True
        except Exception:
            trusted = False
        if not trusted:
            if not (quiet and self._told_untrusted):
                self._told_untrusted = True
                self._status(
                    f"{LABEL}: this folder is not trusted — PHPStan loads the project's code; "
                    "trust the folder first (Project: Trust This Folder)"
                )
            return False
        return True

    def _on_trust_changed(self, _event: Any) -> None:
        self._told_untrusted = False

    # -- commands, events ---------------------------------------------------------------------
    def analyse_file_command(self, c: api.CommandContext) -> None:
        view = c.view
        if view is None or view.path is None:
            self._status(f"{LABEL}: save the file first")
            return
        root = self._root(c.window)
        if self._usable(root, quiet=False):
            assert root is not None
            note = " (the saved file — unsaved edits are not analysed)" if view.is_dirty else ""
            self._status(f"{LABEL}: analysing {view.path.name}{note}…")
            self._start(root, Path(view.path), announce=True)

    def analyse_project_command(self, c: api.CommandContext) -> None:
        root = self._root(c.window)
        if self._usable(root, quiet=False):
            assert root is not None
            self._status(f"{LABEL}: analysing the project…")
            self._start(root, None, announce=True)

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
        self._start(root, Path(path), announce=False)

    # -- one run ------------------------------------------------------------------------------
    def _start(self, root: Path, file: Path | None, *, announce: bool) -> None:
        key = str(file) if file is not None else ""
        previous = self._tasks.pop(key, None)
        if previous is not None:
            previous.cancel()
        holder: list[api.Task] = []

        def forget() -> None:
            if holder and self._tasks.get(key) is holder[0]:
                del self._tasks[key]

        def done(result: Result) -> None:
            forget()
            self._show(root, file, result, announce)

        def failed(exc: BaseException) -> None:
            forget()
            self.ctx.log.error(f"{LABEL}: {type(exc).__name__}: {exc}")

        task = self.ctx.run_async(
            analyse(root, file, self.settings()), on_done=done, on_error=failed
        )
        holder.append(task)
        if not task.done:
            self._tasks[key] = task

    def _show(self, root: Path, file: Path | None, result: Result, announce: bool) -> None:
        if result.report is None:
            line = f"{LABEL}: {result.message}"
            self.ctx.log.warning(f"{line}\n{result.detail}" if result.detail else line)
            self._status(line)
            return
        severity = self.settings().severity
        by_file: dict[str, tuple[report.Finding, ...]] = {}
        for name, found in result.report.files.items():
            path = Path(name)
            key = str(path if path.is_absolute() else root / path)
            by_file[key] = (*by_file.get(key, ()), *found)
        # a project run replaces everything; a file run that file (and what it reports for
        # others, e.g. a trait the file uses)
        stale = set(self._shown) if file is None else {str(file)}
        for name in stale - by_file.keys():
            self.collection.set(name, [])
            self._shown.discard(name)
        for name, found in by_file.items():
            self.collection.set(name, to_diagnostics(found, severity))
            self._shown.add(name)
        for problem in result.report.errors:
            self.ctx.log.warning(f"{LABEL}: {problem}")
        count = result.report.count
        if announce or result.report.errors:
            what = file.name if file is not None else "the project"
            text = f"{LABEL}: {count} finding{'s' * (count != 1)} in {what}"
            if result.report.errors:
                text += f"; {result.report.errors[0]}"
            self._status(text)

    def _cancel_all(self) -> None:
        tasks, self._tasks = self._tasks, {}
        for task in tasks.values():
            task.cancel()

    def _status(self, text: str) -> None:
        window = self.ctx.window
        if window is not None:
            window.status_message(text)


def activate(ctx: api.PluginContext) -> None:
    Checker(ctx).activate()
