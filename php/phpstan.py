"""PHPStan for the pack, without the editor: finding the program, one bounded run and reading
its JSON report. ``phpstan_checker.py`` is the layer that talks to the editor.

``phpstan analyse --error-format=json --no-progress --no-interaction [extra args] [files]``
runs in the project folder (its ``phpstan.neon`` / ``phpstan.neon.dist`` / ``phpstan.dist.neon``
decides the level and the paths). PHPStan prints the report on stdout and exits 1 when it found
something. The run is bounded: a time limit (the whole process tree is ended when it runs out),
a limit on what is read from the tool, no console window, no input.

Based on untitled3000-plugins#19 by bstaniszczak (its report reader and its settings).
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import math
import os
import shlex
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .xdebug import procs

TOOL = "phpstan"
#: the project's own copy, searched in a trusted folder only
PROJECT_DIRS = ("vendor/bin",)
DEFAULT_TIMEOUT = 60.0
MAX_TIMEOUT = 3600.0
SEVERITIES = ("error", "warning", "info", "hint")
#: what is read from the tool: the report of a big project is megabytes, anything above this
#: is a runaway (the run is ended and reported)
MAX_OUTPUT = 16 * 1024 * 1024
MAX_STDERR = 64 * 1024
#: findings kept in all (a project run of a legacy code base can report hundreds of thousands)
MAX_FINDINGS = 5000
#: PHPStan's exit codes: 0 clean, 1 findings (also: a failed run, then there is no report)
FOUND = 1
WINDOWS = sys.platform == "win32"
#: characters ``cmd.exe`` reads as syntax inside the arguments of a ``.bat`` / ``.cmd`` file
_CMD_SPECIAL = frozenset('&|^%"<>!\r\n')


class ToolNotFound(Exception):
    """PHPStan is nowhere (not in the project's ``vendor/bin``, not on ``PATH``)."""


class ConfigError(Exception):
    """The ``tool_path`` setting points to something that does not exist."""


class RefusedPath(Exception):
    """An argument that ``cmd.exe`` would read as syntax, for a ``.bat`` tool."""


# -- the settings ------------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class Settings:
    on_save: bool = True
    timeout_s: float = DEFAULT_TIMEOUT
    severity: str = "warning"
    extra_args: tuple[str, ...] = ()
    tool_path: tuple[str, ...] = ()

    @classmethod
    def from_lookup(cls, get: Callable[[str, Any], Any]) -> Settings:
        """From ``get(key, default)`` (the pack's ``phpstan.*`` keys); a value of the wrong
        type counts as not set."""
        on_save = get("phpstan.on_save", True)
        timeout = get("phpstan.timeout_s", DEFAULT_TIMEOUT)
        if (
            isinstance(timeout, bool)
            or not isinstance(timeout, int | float)
            or not math.isfinite(timeout)
            or not 1 <= timeout <= MAX_TIMEOUT
        ):
            timeout = DEFAULT_TIMEOUT
        severity = get("phpstan.severity", "warning")
        extra = get("phpstan.extra_args", [])
        extra_args: tuple[str, ...] = ()
        if isinstance(extra, str):
            with contextlib.suppress(ValueError):
                # on Windows a backslash is a path separator: no escapes, quotes stripped
                words = shlex.split(extra, posix=not WINDOWS)
                extra_args = tuple(
                    w[1:-1] if WINDOWS and len(w) > 1 and w[0] == w[-1] and w[0] in "\"'" else w
                    for w in words
                )
        elif isinstance(extra, list) and all(isinstance(a, str) for a in extra):
            extra_args = tuple(extra)
        return cls(
            on_save=on_save if isinstance(on_save, bool) else True,
            timeout_s=float(timeout),
            severity=severity if severity in SEVERITIES else "warning",
            extra_args=extra_args,
            tool_path=parse_tool_path(get("phpstan.tool_path", "")),
        )


def parse_tool_path(value: Any) -> tuple[str, ...]:
    """The ``phpstan.tool_path`` setting as a command prefix; anything unusable → ``()``."""
    if isinstance(value, str):
        return (value.strip(),) if value.strip() else ()
    if isinstance(value, list) and value and all(isinstance(v, str) for v in value):
        return tuple(value)
    return ()


# -- the report --------------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class Finding:
    message: str
    line: int | None  # 1-based; None: the whole file
    identifier: str = ""
    tip: str = ""

    @property
    def text(self) -> str:
        return f"{self.message}\nTip: {self.tip}" if self.tip else self.message


@dataclass(frozen=True, slots=True)
class Report:
    files: dict[str, tuple[Finding, ...]] = field(default_factory=dict)  # by PHPStan's path
    errors: tuple[str, ...] = ()  # problems of the run itself (configuration …)
    truncated: bool = False  # more findings than MAX_FINDINGS: the rest was dropped

    @property
    def count(self) -> int:
        return sum(len(found) for found in self.files.values())


class ReportError(ValueError):
    """The output is not PHPStan's JSON report."""


_CONTEXT = " (in context of "


def file_of(key: str) -> str:
    """The file of a ``files`` key: a trait's findings are keyed
    ``/abs/T.php (in context of class App\\X)``."""
    cut = key.find(_CONTEXT)
    return key[:cut] if cut != -1 and key.endswith(")") else key


MAX_STARTS = 50  # places in the output a JSON object is tried from


def _json_object(output: str) -> dict[str, Any]:
    """The report in ``output``: other text around it (PHP's own warnings) is skipped."""
    start = output.find("{")
    for _ in range(MAX_STARTS):
        if start == -1:
            break
        try:
            data, _end = json.JSONDecoder().raw_decode(output, start)
        except (ValueError, RecursionError, MemoryError):
            start = output.find("{", start + 1)
            continue
        if isinstance(data, dict) and ("files" in data or "totals" in data):
            return data
        start = output.find("{", start + 1)
    raise ReportError("no JSON report in PHPStan's output")


def _finding(item: Any) -> Finding | None:
    if not isinstance(item, dict) or not isinstance(item.get("message"), str):
        return None
    line = item.get("line")
    identifier, tip = item.get("identifier"), item.get("tip")
    return Finding(
        item["message"],
        line if isinstance(line, int) and not isinstance(line, bool) and line > 0 else None,
        identifier if isinstance(identifier, str) else "",
        tip if isinstance(tip, str) else "",
    )


def parse_report(output: str) -> Report:
    """The report in ``output``; :class:`ReportError` when there is none. At most
    :data:`MAX_FINDINGS` findings are kept."""
    try:
        data = _json_object(output)
    except (RecursionError, MemoryError):
        raise ReportError("the report is too deeply nested") from None
    files: dict[str, list[Finding]] = {}
    kept = 0
    truncated = False
    raw = data.get("files")
    for key, entry in raw.items() if isinstance(raw, dict) else ():
        messages = entry.get("messages") if isinstance(entry, dict) else None
        if not isinstance(key, str) or not isinstance(messages, list):
            continue
        found = [f for f in map(_finding, messages) if f is not None]
        room = MAX_FINDINGS - kept
        if len(found) > room:
            found, truncated = found[: max(room, 0)], True
        if found:
            kept += len(found)
            files.setdefault(file_of(key), []).extend(found)
    errors = data.get("errors")
    return Report(
        {name: tuple(found) for name, found in files.items()},
        tuple(e for e in errors if isinstance(e, str)) if isinstance(errors, list) else (),
        truncated,
    )


# -- finding the program -----------------------------------------------------------------------
def find_program(name: str, folders: Sequence[str], *, windows: bool = WINDOWS) -> str | None:
    """The program ``name`` in the given folders (absolute ones only, never the current
    folder). On Windows only a name with an extension of ``PATHEXT`` counts: Composer also
    writes an extension-less PHP script next to ``phpstan.bat`` that Windows cannot run."""
    exts = [""]
    if windows:
        pathext = os.environ.get("PATHEXT", ".COM;.EXE;.BAT;.CMD").lower().split(";")
        exts = [e for e in pathext if e.startswith(".")]
    for folder in folders:
        folder = folder.strip().strip('"') if windows else folder
        if not folder or not os.path.isabs(folder):
            continue
        for ext in exts:
            candidate = os.path.join(folder, name + ext)
            if os.path.isfile(candidate) and (windows or os.access(candidate, os.X_OK)):
                return candidate
    return None


def _locate(value: str, root: Path, trusted: bool) -> str | None:
    """A ``tool_path`` entry: an absolute path, a path relative to the project (trusted
    folders only), or a program on ``PATH``."""
    value = os.path.expandvars(os.path.expanduser(value.strip()))
    if not value:
        return None
    if "/" in value or os.sep in value or (WINDOWS and "\\" in value):
        path = Path(value)
        if not path.is_absolute():
            if not trusted:
                return None
            path = root / path
        if path.is_file():
            return str(path)
        return find_program(path.name, [str(path.parent)]) if WINDOWS else None
    return find_program(value, os.environ.get("PATH", os.defpath).split(os.pathsep))


def _runnable_on_windows(exe: str) -> bool:
    pathext = os.environ.get("PATHEXT", ".COM;.EXE;.BAT;.CMD").lower().split(";")
    return exe.lower().endswith(tuple(e for e in pathext if e.startswith(".")))


def resolve(root: Path, settings: Settings, *, trusted: bool) -> tuple[str, ...]:
    """The command prefix to run (blocking file checks: not on the GUI thread):
    ``tool_path``, else the project's ``vendor/bin/phpstan``, else ``phpstan`` on ``PATH``.
    :class:`ConfigError` for a ``tool_path`` that is not there, :class:`ToolNotFound`."""
    if settings.tool_path:
        exe = _locate(settings.tool_path[0], root, trusted)
        if exe is None:
            raise ConfigError(f"phpstan.tool_path {settings.tool_path[0]!r} not found")
        if WINDOWS and not _runnable_on_windows(exe):
            raise ConfigError(
                f"phpstan.tool_path {settings.tool_path[0]!r} is not a program Windows can "
                'run (.exe, .bat, .cmd): use ["php", "phpstan.phar"] for a phar'
            )
        return (exe, *settings.tool_path[1:])
    if trusted:
        found = find_program(TOOL, [str(root / d) for d in PROJECT_DIRS])
        if found:
            return (found,)
    found = find_program(TOOL, os.environ.get("PATH", os.defpath).split(os.pathsep))
    if found:
        return (found,)
    raise ToolNotFound(
        "PHPStan not found: composer require --dev phpstan/phpstan (or put phpstan on PATH)"
    )


# -- one run -----------------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class Result:
    report: Report | None  # None: the run failed
    message: str = ""  # why it failed (one line)
    detail: str = ""  # the command and what the tool said, for the log
    missing: bool = False  # the failure is "PHPStan is not installed"
    excluded: bool = False  # the configuration excludes every file asked for: no findings


def build_args(extra: Sequence[str], files: Sequence[Path]) -> list[str]:
    return [
        "analyse",
        "--error-format=json",
        "--no-progress",
        "--no-interaction",
        *extra,
        *(str(f) for f in files),
    ]


def _message(*outputs: str) -> str:
    """What PHPStan said about a failure: the first ``[ERROR]`` line, else the first line
    that is not blank and not a ``Note:`` (it prints which configuration it uses first)."""
    lines = [ln.strip() for text in outputs for ln in text.splitlines() if ln.strip()]
    for line in lines:
        if "[ERROR]" in line:
            return line[:200]
    for line in lines:
        if not line.startswith("Note:"):
            return line[:200]
    return "no message"


async def _read(
    stream: asyncio.StreamReader | None, limit: int, over: asyncio.Event | None
) -> bytes:
    """Everything up to ``limit`` bytes; more sets ``over`` (when given; else the excess is
    just dropped). The rest is read and thrown away, so the tool never blocks on a full
    pipe."""
    chunks: list[bytes] = []
    size = 0
    while stream is not None:
        chunk = await stream.read(65536)
        if not chunk:
            break
        if size < limit:
            chunks.append(chunk[: limit - size])
        size += len(chunk)
        if size > limit and over is not None:
            over.set()
    return b"".join(chunks)


async def run_tool(
    argv: Sequence[str], cwd: str, env: Mapping[str, str], seconds: float
) -> tuple[int | None, str, str, str]:
    """``(exit code, stdout, stderr, problem)``: ``problem`` is ``"timeout"`` / ``"output"``
    (the exit code is then None) or ``""``. The process tree is ended in both cases and when
    the caller is cancelled. ``OSError`` when the program cannot be started."""
    proc = await procs.spawn(argv, cwd, env)
    over = asyncio.Event()
    out_task = asyncio.ensure_future(_read(proc.stdout, MAX_OUTPUT, over))
    err_task = asyncio.ensure_future(_read(proc.stderr, MAX_STDERR, None))
    watcher = asyncio.ensure_future(over.wait())
    waiter = asyncio.ensure_future(proc.wait())
    problem = ""
    try:
        done, _ = await asyncio.wait(
            {waiter, watcher}, timeout=seconds, return_when=asyncio.FIRST_COMPLETED
        )
        if waiter not in done:
            problem = "output" if watcher in done else "timeout"
            await procs.kill_tree(proc)
        out, err = await asyncio.wait_for(asyncio.gather(out_task, err_task), 5)
    except BaseException:  # cancelled: a newer run replaces this one
        await asyncio.shield(procs.kill_tree(proc))
        raise
    finally:
        for task in (out_task, err_task, watcher, waiter):
            task.cancel()
    code = None if problem else proc.returncode
    return code, out.decode("utf-8", "replace"), err.decode("utf-8", "replace"), problem


def _check_cmd_arguments(argv: Sequence[str]) -> None:
    """A ``.bat`` / ``.cmd`` program runs through ``cmd.exe``, which reads ``&`` ``|`` ``%`` …
    in an argument as syntax: a file named ``a&calc&.php`` must not run anything."""
    if WINDOWS and argv[0].lower().endswith((".bat", ".cmd")):
        for arg in argv:
            if _CMD_SPECIAL & set(arg):
                raise RefusedPath(
                    f"not analysed: {arg!r} has a character cmd.exe would read as a command"
                )


async def analyse(
    root: Path, files: Sequence[Path], settings: Settings, *, trusted: bool
) -> Result:
    """One PHPStan run in ``root`` for ``files`` (empty: the paths of the project's
    configuration). Never raises for a failed tool. Not in an untrusted folder at all: the
    project's configuration and bootstrap files are code, whatever program runs."""
    if not trusted:
        return Result(None, "this folder is not trusted: PHPStan is not run")
    try:
        prefix = await asyncio.to_thread(resolve, root, settings, trusted=trusted)
    except ToolNotFound as e:
        return Result(None, str(e), missing=True)
    except ConfigError as e:
        return Result(None, str(e))
    argv = (*prefix, *build_args(settings.extra_args, files))
    display = shlex.join(argv)
    try:
        _check_cmd_arguments(argv)
        code, stdout, stderr, problem = await run_tool(
            argv, str(root), dict(os.environ), settings.timeout_s
        )
    except RefusedPath as e:
        return Result(None, str(e), display)
    except OSError as e:
        return Result(None, f"cannot start PHPStan: {e.strerror or e}", display)
    detail = f"{display}\n{stderr}".rstrip()
    if problem == "timeout":
        return Result(
            None,
            f"stopped after {settings.timeout_s:g} s (setting php.phpstan.timeout_s)",
            detail,
        )
    if problem == "output":
        return Result(None, f"stopped: more than {MAX_OUTPUT >> 20} MB of output", detail)
    try:
        parsed = await asyncio.to_thread(parse_report, stdout)
    except ReportError:
        if files and "No files found to analyse" in stdout + stderr:
            # phpstan.neon (excludePaths) leaves the file out: not a failure
            return Result(Report(), detail=detail, excluded=True)
        said = _message(stderr, stdout)
        return Result(None, f"failed (exit {code}): {said}", f"{detail}\n{stdout[:4000]}")
    if not parsed.files and parsed.errors and code not in (0, FOUND):
        return Result(None, f"failed: {parsed.errors[0][:200]}", detail)
    return Result(parsed, detail=detail)
