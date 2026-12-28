"""One linter of a project, without the editor: its settings, finding the program, one bounded
run and what it found. ``checker.py`` is the layer that talks to the editor.

The project's own copy runs (``node_modules/<package>``, looked for from the file's folder up
to the project folder, so the packages of a monorepo use theirs), started as ``node <script>``:
npm's ``.cmd`` shims are not used, so no file name ever passes through ``cmd.exe``. It runs on
the files on disk with the project's own configuration.
"""

from __future__ import annotations

import asyncio
import json
import math
import os
import re
import shlex
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import process
from .locate import Lines
from .process import WINDOWS

DEFAULT_TIMEOUT = 60.0
MAX_TIMEOUT = 3600.0
#: what is read from the tool (ESLint's report repeats the text of every file it names)
MAX_OUTPUT = 64 * 1024 * 1024
#: findings kept in all
MAX_FINDINGS = 5000
#: a bigger file is not read for exact places: its findings mark whole lines
MAX_TEXT = 4_000_000
SCRIPTS = (".js", ".mjs", ".cjs")
#: folders of a PHP project that hold other people's or generated files: left out when the
#: whole project is checked
PHP_IGNORED = (
    "vendor/**",
    "var/**",
    "public/build/**",
    "public/bundles/**",
    "public/assets/**",
)
_ANSI = re.compile(r"\x1b\[[0-9;]*m")


class ReportError(ValueError):
    """The output is not the linter's JSON report."""


class NotSetUp(Exception):
    """The project does not have the linter: nothing to say unless the user asked."""


class ConfigError(Exception):
    """A setting or the machine: the linter is there but cannot be started."""


@dataclass(frozen=True, slots=True)
class Message:
    """One finding as the report has it (1-based line and column)."""

    text: str
    severity: str  # "error" / "warning"
    line: int | None = None
    column: int | None = None
    end_line: int | None = None
    end_column: int | None = None
    code: str = ""


@dataclass(frozen=True, slots=True)
class Finding:
    """One finding to show: ``span`` in the file's text, else the whole 0-based ``line``."""

    text: str
    severity: str
    line: int
    span: tuple[int, int] | None = None
    code: str = ""


@dataclass(frozen=True, slots=True)
class Checked:
    findings: tuple[Finding, ...]
    text: str | None = None  # what the spans are offsets of


@dataclass(frozen=True, slots=True)
class Linter:
    """What the packs tell apart."""

    key: str  # of the settings and the commands: "eslint"
    label: str  # "ESLint"
    package: str  # the npm package, also the name of its program
    suffixes: frozenset[str]
    args: tuple[str, ...]
    project_args: tuple[str, ...]  # what stands for "the whole project"
    #: the report (stdout, stderr) as messages per file; :class:`ReportError`
    parse: Callable[[str, str], dict[str, list[Message]]]
    #: the tool's words for "this project has no configuration of mine"
    no_config: re.Pattern[str]
    #: the end of a line, as the tool counts lines
    breaks: re.Pattern[str]
    #: configuration files the tool looks for only from its working folder up
    config_files: tuple[str, ...] = ()


# -- the settings ------------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class Settings:
    on_open: bool = True
    on_save: bool = True
    timeout_s: float = DEFAULT_TIMEOUT
    extra_args: tuple[str, ...] = ()
    tool_path: tuple[str, ...] = ()

    @classmethod
    def from_lookup(cls, key: str, get: Callable[[str, Any], Any]) -> Settings:
        """From ``get("<key>.<name>", default)``; a value of the wrong type is not set."""
        on_open, on_save = get(f"{key}.on_open", True), get(f"{key}.on_save", True)
        timeout = get(f"{key}.timeout_s", DEFAULT_TIMEOUT)
        if (
            isinstance(timeout, bool)
            or not isinstance(timeout, int | float)
            or not math.isfinite(timeout)
            or not 1 <= timeout <= MAX_TIMEOUT
        ):
            timeout = DEFAULT_TIMEOUT
        return cls(
            on_open=on_open if isinstance(on_open, bool) else True,
            on_save=on_save if isinstance(on_save, bool) else True,
            timeout_s=float(timeout),
            extra_args=_strings(get(f"{key}.extra_args", [])),
            tool_path=_strings(get(f"{key}.tool_path", "")),
        )


def _strings(value: Any) -> tuple[str, ...]:
    """A list of strings, or one string as a list of one; anything else is empty."""
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        return ()
    return tuple(v.strip() for v in value if v.strip())


# -- finding the program -----------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class Tool:
    argv: tuple[str, ...]
    cwd: Path


def on_path(name: str) -> str | None:
    """``name`` in the absolute folders of ``PATH`` (never the current folder, which is the
    project's); on Windows only an ``.exe``."""
    names = [name] if not WINDOWS or name.lower().endswith(".exe") else [name + ".exe"]
    for folder in os.environ.get("PATH", os.defpath).split(os.pathsep):
        folder = folder.strip().strip('"') if WINDOWS else folder
        if not folder or not os.path.isabs(folder):
            continue
        for n in names:
            candidate = os.path.join(folder, n)
            if os.path.isfile(candidate) and (WINDOWS or os.access(candidate, os.X_OK)):
                return candidate
    return None


def _node(linter: Linter) -> str:
    node = on_path("node")
    if node is None:
        raise ConfigError(
            "Node.js not found on PATH (restart the editor after installing it, or name both in "
            f'the setting {linter.key}.tool_path: ["<node>", "<script>"])'
        )
    return node


def _folders(start: Path, root: Path) -> list[Path]:
    """``start`` and the folders above it, up to the project folder ``root``."""
    if not start.is_relative_to(root):
        return [root]
    return [p for p in (start, *start.parents) if p.is_relative_to(root)]


def package_script(folder: Path, package: str) -> Path | None:
    """The program of ``folder/node_modules/<package>``, from its ``package.json``."""
    base = folder / "node_modules" / package
    try:
        data = json.loads((base / "package.json").read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return None
    entry = data.get("bin") if isinstance(data, dict) else None
    if isinstance(entry, dict):
        entry = entry.get(package)
    if not isinstance(entry, str):
        return None
    script = base / entry
    return script if script.is_file() else None


def resolve(linter: Linter, root: Path, start: Path, settings: Settings) -> Tool:
    """What to run for a file in the folder ``start`` of the project ``root``, and where.
    Blocking file checks: not on the GUI thread. :class:`NotSetUp`, :class:`ConfigError`."""
    folders = _folders(start, root)
    cwd = next((f for f in folders if any((f / n).is_file() for n in linter.config_files)), None)
    if settings.tool_path:
        return Tool(_from_setting(linter, root, settings.tool_path), cwd or root)
    for folder in folders:
        script = package_script(folder, linter.package)
        if script is not None:
            return Tool((_node(linter), str(script)), cwd or folder)
    raise NotSetUp(
        f"not found in the project's node_modules (npm install --save-dev {linter.package})"
    )


def _from_setting(linter: Linter, root: Path, value: tuple[str, ...]) -> tuple[str, ...]:
    """The ``tool_path`` setting as a command: a script runs with Node.js, a relative path is
    relative to the project, a bare name is looked up on ``PATH``."""
    name = os.path.expandvars(os.path.expanduser(value[0]))
    setting = f"{linter.key}.tool_path"
    if WINDOWS and name.lower().endswith((".cmd", ".bat", ".ps1")):
        raise ConfigError(
            f"{setting}: give the script itself (node_modules/{linter.package}/bin/...), not a "
            "shell shim"
        )
    if "/" in name or os.sep in name or name.lower().endswith(SCRIPTS):
        path = root / name  # an absolute path stays as it is
        found = str(path) if path.is_file() else None
    else:
        found = on_path(name)
    if found is None:
        raise ConfigError(f"{setting} {value[0]!r} not found")
    if found.lower().endswith(SCRIPTS):
        return (_node(linter), found, *value[1:])
    if len(value) > 1 and value[1].lower().endswith(SCRIPTS) and (root / value[1]).is_file():
        return (found, str(root / value[1]), *value[2:])  # ["<node>", "node_modules/..."]
    return (found, *value[1:])


# -- one run -----------------------------------------------------------------------------------
@dataclass(slots=True)
class Result:
    files: dict[str, Checked] = field(default_factory=dict)  # only files with findings
    outside: int = 0  # findings in files that are not the project's
    truncated: bool = False
    failure: str = ""  # why (a part of) the run failed, one line
    detail: str = ""  # the command and what the tool said, for the log
    not_set_up: str = ""  # the project does not use the linter (no copy, no configuration)
    #: files asked for that got no answer: what they show stays
    unanswered: set[Path] = field(default_factory=set)

    @property
    def count(self) -> int:
        return sum(len(c.findings) for c in self.files.values())


def said(text: str) -> str:
    """What the tool said about a failure: its first line that says something."""
    for line in text.splitlines():
        line = line.strip()
        if line and not line.startswith("Oops!") and not re.fullmatch(r"\w+: [\d.]+\S*", line):
            return line[:200]
    return "no message"


def _read(path: str) -> str | None:
    """The text as the editor has it (no byte order mark); None when it is too big, not
    UTF-8 or gone."""
    try:
        if os.path.getsize(path) > MAX_TEXT:
            return None
        with open(path, encoding="utf-8-sig", newline="") as f:
            return f.read()
    except (OSError, ValueError):
        return None


def _place(messages: Sequence[Message], path: str, breaks: re.Pattern[str]) -> Checked:
    text = _read(path)
    lines = Lines(text, breaks) if text is not None else None
    out: list[Finding] = []
    for m in messages:
        span = None
        if lines is not None and m.line is not None and m.column is not None:
            span = lines.span(m.line, m.column, m.end_line, m.end_column)
        out.append(Finding(m.text, m.severity, (m.line or 1) - 1, span, m.code))
    return Checked(tuple(out), text)


def _inside(name: str, cwd: Path, root: Path) -> str | None:
    """The file ``name`` of a report as a path below ``root`` spelled as the editor spells it
    (Node reports the real path when the project was opened through a link); None: outside."""
    full = os.path.abspath(os.path.join(cwd, name))
    for base in (os.path.abspath(root), os.path.realpath(root)):
        prefix = base.rstrip(os.sep) + os.sep
        if os.path.normcase(full).startswith(os.path.normcase(prefix)):
            return os.path.join(os.path.abspath(root), full[len(prefix) :])
    return None


def _collect(
    linter: Linter,
    root: Path,
    cwd: Path,
    files: Sequence[Path],
    report: dict[str, list[Message]],
    result: Result,
) -> None:
    """Add a report to ``result`` (reads the files: not on the GUI thread)."""
    asked = {os.path.normcase(f): str(f) for f in files}
    room = MAX_FINDINGS - result.count
    for name, messages in report.items():
        if not messages:
            continue
        path = _inside(name, cwd, root)
        if path is None:
            result.outside += len(messages)
            continue
        path = asked.get(os.path.normcase(path), path)
        if len(messages) > room:
            result.truncated = True
            messages = messages[:room]
        if messages:
            room -= len(messages)
            result.files[path] = _place(messages, path, linter.breaks)


async def _run(
    linter: Linter, root: Path, tool: Tool, files: Sequence[Path], settings: Settings, r: Result
) -> None:
    """One run of ``tool`` (no files: the whole project), added to ``r``."""
    targets = [str(f) for f in files]
    if not files:
        if (root / "composer.json").is_file():
            targets += [f"--ignore-pattern={p}" for p in PHP_IGNORED]
        targets += linter.project_args
    argv = (*tool.argv, *linter.args, *settings.extra_args, *targets)
    r.detail = shlex.join(argv)
    env = {**os.environ, "NO_COLOR": "1"}
    env.pop("FORCE_COLOR", None)
    try:
        out = await process.run(
            argv, cwd=str(tool.cwd), env=env, timeout=settings.timeout_s, limit=MAX_OUTPUT
        )
    except OSError as e:
        r.failure = f"cannot be started: {e.strerror or e}"
        r.unanswered.update(files)
        return
    if out.problem:
        r.failure = (
            f"stopped after {settings.timeout_s:g} s (setting {linter.key}.timeout_s)"
            if out.problem == "timeout"
            else f"stopped: more than {MAX_OUTPUT >> 20} MB of output"
        )
        r.unanswered.update(files)
        return
    try:
        report = await asyncio.to_thread(linter.parse, out.stdout, out.stderr)
    except ReportError:
        text = _ANSI.sub("", out.stderr if out.stderr.strip() else out.stdout)
        r.detail = f"{r.detail}\n{text[:4000]}"
        if linter.no_config.search(text):
            r.not_set_up = "the project has no configuration for it"
            return  # nothing to show for these files
        r.failure = f"failed (exit {out.code}): {said(text)}"
        r.unanswered.update(files)
        return
    await asyncio.to_thread(_collect, linter, root, tool.cwd, files, report, r)


async def check(
    linter: Linter, root: Path, files: Sequence[Path], settings: Settings, *, trusted: bool
) -> Result:
    """Run the linter for ``files`` (empty: the whole project). Never raises for a failed
    tool. Not in an untrusted folder at all: the linter, its configuration and its plugins are
    code of the project."""
    result = Result()
    if not trusted:
        result.failure = "this folder is not trusted"
        result.unanswered.update(files)
        return result
    groups: dict[Tool, list[Path]] = {}
    starts: dict[Path, list[Path]] = {} if files else {root: []}
    for file in files:
        starts.setdefault(file.parent, []).append(file)
    for start, members in starts.items():
        try:
            tool = await asyncio.to_thread(resolve, linter, root, start, settings)
        except NotSetUp as e:
            result.not_set_up = str(e)
        except ConfigError as e:
            result.failure = str(e)
            result.unanswered.update(members)
        else:
            groups.setdefault(tool, []).extend(members)
    for tool, members in groups.items():
        await _run(linter, root, tool, members, settings, result)
    return result
