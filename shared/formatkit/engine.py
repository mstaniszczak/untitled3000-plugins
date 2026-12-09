"""One formatting run, without editor objects: plan the command, run it, judge the output.

:func:`format_text` is a coroutine (the plugin hands it to ``ctx.run_async``): the
blocking lookup runs in a worker thread, the tool as an asyncio subprocess. The text goes
to the tool's stdin, so the tool reads the *buffer* (unsaved edits included) while the
file name it is told (black ``--stdin-filename``, isort ``--filename``) makes it find the
project's configuration (``pyproject.toml``, ``setup.cfg``, ``.isort.cfg`` …) next to the
file. The result is :class:`Formatted`, :class:`Unchanged` or :class:`Failed` — a failure
never changes anything.

A tool whose configuration is code (``ToolSpec.config_is_code``: ``prettier.config.js``,
``.php-cs-fixer.php``) does not run for a file in a folder that is not trusted — running
it there would run the folder's code, whichever copy of the tool is used.

A tool that only rewrites files (``ToolSpec.in_place``: php-cs-fixer) gets a copy of the
buffer under the file's own name in a temporary folder, runs in the project folder (where
its configuration is) and the copy is read back; the file on disk is never touched.

Safety rules: a non-zero exit never uses stdout (black echoes the input on a syntax
error); empty output for a non-empty input is refused (an excluded or broken tool must not
blank the file); the output must be UTF-8; the line breaks of the buffer are kept (tools
echo some files in text mode, which turns ``\\n`` into ``\\r\\n`` on Windows).
"""

from __future__ import annotations

import asyncio
import os
import posixpath
import re
import shlex
import shutil
import sys
import tempfile
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from . import lookup, process, wslrun
from .textedit import detect_eol, to_lf, with_eol

IS_WINDOWS = sys.platform == "win32"
DEFAULT_TIMEOUT = 5.0
PYTHON_SUFFIXES = frozenset({".py", ".pyi", ".pyw"})

type FailureKind = Literal[
    "missing", "config", "timeout", "syntax", "error", "encoding", "untrusted"
]

#: ``build_args(filename, extra_args)`` → the tool's arguments (filename None: unknown)
type ArgsBuilder = Callable[[str | None, Sequence[str]], list[str]]
#: ``failure(returncode, stderr)`` → ``(kind, message)`` for a failed run, None for success
type FailureCheck = Callable[[int, str], tuple[FailureKind, str] | None]


@dataclass(frozen=True, slots=True)
class ToolSpec:
    """What a formatter plugin tells the engine about its tool."""

    plugin: str  # the plugin's name (settings namespace), e.g. "black_format"
    tool: str  # the executable / package name, e.g. "black"
    label: str  # shown in messages
    command_id: str
    order: int  # save participant order (lower runs first)
    build_args: ArgsBuilder
    failure: FailureCheck
    filename_must_exist: bool = False  # isort skips a --filename that is not on disk
    done_message: str = "formatted"
    unchanged_message: str = "already formatted"
    # which files the tool formats: the editor's syntax ids, else the file name's suffix
    syntaxes: tuple[str, ...] = ("python",)
    suffixes: frozenset[str] = PYTHON_SUFFIXES
    noun: str = "Python"  # "not a Python file"
    # folders of the project that hold its own copy of the tool, relative to the project
    # folder ("node_modules/.bin", "vendor/bin"); looked in only when the folder is trusted
    project_bin_dirs: tuple[str, ...] = ()
    uvx: bool = True  # a Python tool: ``uvx <tool>`` is the last resort
    # the tool rewrites a file instead of stdin → stdout: it formats a temporary copy of
    # the buffer (``build_args`` gets the copy's path; ``failure`` its stderr and stdout)
    in_place: bool = False
    # the tool executes the project's configuration (prettier.config.js, .php-cs-fixer.php):
    # it does not run at all for a file in a folder that is not trusted
    config_is_code: bool = False
    default_name: str = "buffer.txt"  # in_place: the copy's name for an untitled buffer

    def handles(self, syntax: str | None, path: Path | None) -> bool:
        """A buffer this tool formats: by the editor's syntax id, or by the file name."""
        if syntax in self.syntaxes:
            return True
        return path is not None and path.suffix.lower() in self.suffixes


@dataclass(frozen=True, slots=True)
class ToolSettings:
    """The plugin's settings (``<plugin>.<key>``), already checked."""

    on_save: bool = False  # format on save is opt-in
    timeout_s: float = DEFAULT_TIMEOUT
    extra_args: tuple[str, ...] = ()
    tool_path: tuple[str, ...] = ()

    @classmethod
    def from_lookup(cls, get: Callable[[str, Any], Any]) -> ToolSettings:
        """From ``get(key, default)`` (``ctx.settings.get_own``); wrong types → defaults."""
        on_save = get("on_save", False)
        timeout = get("timeout_s", DEFAULT_TIMEOUT)
        if isinstance(timeout, bool) or not isinstance(timeout, int | float) or timeout <= 0:
            timeout = DEFAULT_TIMEOUT
        extra = get("extra_args", [])
        if isinstance(extra, str):
            extra_args = tuple(shlex.split(extra))
        elif isinstance(extra, list) and all(isinstance(a, str) for a in extra):
            extra_args = tuple(extra)
        else:
            extra_args = ()
        return cls(
            on_save=on_save if isinstance(on_save, bool) else False,
            timeout_s=float(timeout),
            extra_args=extra_args,
            tool_path=lookup.parse_tool_path(get("tool_path", "")),
        )


@dataclass(frozen=True, slots=True)
class Invocation:
    argv: tuple[str, ...]
    cwd: str | None
    env: Mapping[str, str] | None
    display: str  # for the log
    source: str  # where the tool came from (lookup.Resolved.source, "wsl")
    distro: str | None = None  # set: runs inside this WSL distribution


@dataclass(frozen=True, slots=True)
class Formatted:
    text: str
    invocation: Invocation


@dataclass(frozen=True, slots=True)
class Unchanged:
    invocation: Invocation | None = None


@dataclass(frozen=True, slots=True)
class Failed:
    kind: FailureKind
    message: str
    detail: str = ""  # stderr / the command line, for the plugin log
    invocation: Invocation | None = field(default=None)


type Outcome = Formatted | Unchanged | Failed


def is_python(syntax: str | None, path: Path | None) -> bool:
    """A Python buffer: the editor's syntax id, or a Python file name."""
    if syntax == "python":
        return True
    return path is not None and path.suffix.lower() in PYTHON_SUFFIXES


_CODING = re.compile(r"^[ \t\f]*#.*?coding[:=][ \t]*([-\w.]+)")


def declared_encoding(text: str) -> str | None:
    """The PEP 263 coding cookie of the first two lines, None without one."""
    for line in text.splitlines()[:2]:
        m = _CODING.match(line)
        if m:
            return m.group(1)
    return None


def _is_utf8(name: str) -> bool:
    return name.lower().replace("_", "-") in ("utf-8", "utf8", "utf-8-sig")


def first_line(text: str) -> str:
    return next((ln.strip() for ln in text.splitlines() if ln.strip()), "")


# -- planning (blocking: file checks) ------------------------------------------------------
def plan_invocation(
    spec: ToolSpec,
    *,
    path: Path | None,
    root: Path | None,
    settings: ToolSettings,
    trusted: bool = True,
    folder_trusted: bool = False,
    windows: bool = IS_WINDOWS,
    search_path: str | None = None,
    environ: Mapping[str, str] | None = None,
    is_file: Callable[[Path], bool] = Path.is_file,
    read_python: Callable[[Path | None], str | None] = lookup.project_python,
    copy: Path | None = None,
) -> Invocation:
    """The command for one run (``copy``: the temporary copy an ``in_place`` tool
    rewrites, instead of the file's name). Raises :class:`lookup.ToolNotFound` /
    :class:`lookup.ConfigError`. ``is_file`` / ``read_python`` (the project.json
    interpreter) are the file system accesses (tests). ``trusted`` False (the folder is not
    trusted): the project does not choose the program — no project.json ``python``, no
    ``.venv`` / ``venv`` (:mod:`lookup`). ``folder_trusted``: the folder of a WSL file that
    lies *outside* the project root (the tool runs there, so its ``.venv`` would be used) is
    trusted — asked for that folder, not for ``root``; False: that folder's venv is skipped."""
    base_env = dict(os.environ if environ is None else environ)
    wsl = wslrun.wsl_parts(path) if (windows and path is not None) else None
    if wsl is not None:
        assert path is not None
        return _plan_wsl(
            spec, path, wsl, root, settings, trusted, folder_trusted, base_env, is_file, read_python
        )
    in_root = root is not None and path is not None and path.is_relative_to(root)
    # the project root (or the file's folder when the file is not in the project)
    folder = root if path is None or in_root else path.parent
    cwd = str(folder) if folder is not None else None
    resolved = lookup.resolve_native(
        spec.tool,
        root=root,
        tool_path=settings.tool_path,
        python=read_python(root) if trusted else None,
        search_path=search_path,
        windows=windows,
        trusted=trusted,
        bin_dirs=spec.project_bin_dirs,
        uvx=spec.uvx,
    )
    if copy is not None:
        filename: str | None = str(copy)
    else:
        filename = _filename(spec, path, str(path) if path is not None else None, is_file)
    argv = (*resolved.argv, *spec.build_args(filename, settings.extra_args))
    # PYTHONSAFEPATH (Python 3.11+): `python -m black` / a script must not import the
    # project's black.py / click.py from the current folder
    env = {**base_env, "PYTHONIOENCODING": "utf-8", "PYTHONSAFEPATH": "1"}
    return Invocation(argv, cwd, env, shlex.join(argv), resolved.source)


def _filename(
    spec: ToolSpec, path: Path | None, name: str | None, is_file: Callable[[Path], bool]
) -> str | None:
    if path is None or name is None:
        return None
    if spec.filename_must_exist and not is_file(path):
        return None
    return name


def _plan_wsl(
    spec: ToolSpec,
    path: Path,
    wsl: tuple[str, str],
    root: Path | None,
    settings: ToolSettings,
    trusted: bool,
    folder_trusted: bool,
    base_env: dict[str, str],
    is_file: Callable[[Path], bool],
    read_python: Callable[[Path | None], str | None],
) -> Invocation:
    distro, linux_file = wsl
    root_parts = wslrun.wsl_parts(root) if root is not None else None
    in_root = (
        root_parts is not None
        and root_parts[0].casefold() == distro.casefold()
        and wslrun.is_under(linux_file, root_parts[1])
    )
    if in_root:
        assert root_parts is not None
        linux_cwd = root_parts[1]
        python = (read_python(root) if trusted else None) or ""
    else:
        linux_cwd = posixpath.dirname(linux_file) or "/"
        python = ""
    args = spec.build_args(_filename(spec, path, linux_file, is_file), settings.extra_args)
    argv = wslrun.wsl_argv(
        wslrun.find_wsl_exe(),
        distro,
        linux_cwd,
        spec.tool,
        args,
        tool_path=settings.tool_path,
        python=python,
        safe=not (trusted if in_root else folder_trusted),
        uvx=spec.uvx,
        bin_dirs=spec.project_bin_dirs,
    )
    display = wslrun.wsl_display(distro, linux_cwd, [*(settings.tool_path or (spec.tool,)), *args])
    env = {**base_env, **wslrun.WSL_EXE_ENV}
    return Invocation(tuple(argv), None, env, display, "wsl", distro)


# -- one run ----------------------------------------------------------------------------------
async def format_text(
    spec: ToolSpec,
    text: str,
    *,
    path: Path | None,
    root: Path | None,
    settings: ToolSettings,
    trusted: bool = True,
    folder_trusted: bool = False,
    search_path: str | None = None,
) -> Outcome:
    """Format ``text`` (the buffer) with the project's tool; never raises for a failed
    tool — see :class:`Failed`. ``trusted``: see :func:`plan_invocation`."""
    if not text.strip():
        return Unchanged()
    coding = declared_encoding(text) if "python" in spec.syntaxes else None  # PEP 263
    if coding is not None and not _is_utf8(coding):
        return Failed("encoding", f"the file declares coding {coding!r}; only UTF-8 is supported")
    if spec.config_is_code:
        in_root = path is None or (root is not None and path.is_relative_to(root))
        if not (trusted if in_root else folder_trusted):
            return Failed(
                "untrusted",
                f"this folder is not trusted, and {spec.label}'s configuration there is code "
                "it would run — trust the folder first (Project: Trust This Folder)",
            )
    copy: Path | None = None
    if spec.in_place:
        if IS_WINDOWS and path is not None and wslrun.wsl_parts(path) is not None:
            return Failed("error", "files inside WSL are not supported yet")
        try:
            copy = await asyncio.to_thread(_write_copy, spec, text, path)
        except OSError as e:
            return Failed("error", f"cannot write a temporary copy: {e}")
    try:
        try:
            inv = await asyncio.to_thread(
                plan_invocation,
                spec,
                path=path,
                root=root,
                settings=settings,
                trusted=trusted,
                folder_trusted=folder_trusted,
                search_path=search_path,
                copy=copy,
            )
        except lookup.ConfigError as e:
            return Failed("config", f"{e} (setting {spec.plugin}.tool_path)")
        except lookup.ToolNotFound as e:
            return Failed("missing", str(e))
        try:
            result = await process.run(
                inv.argv,
                stdin=b"" if copy is not None else text.encode("utf-8"),
                cwd=inv.cwd,
                env=inv.env,
                timeout=settings.timeout_s,
            )
        except OSError as e:
            return Failed("missing", f"cannot start {spec.label}: {e}", inv.display, inv)
        if copy is not None:
            result = await asyncio.to_thread(_read_copy, copy, result)
        return judge(spec, text, result, inv, settings.timeout_s)
    finally:
        if copy is not None:
            await asyncio.to_thread(shutil.rmtree, copy.parent, True)


def _write_copy(spec: ToolSpec, text: str, path: Path | None) -> Path:
    """The buffer as a file of its own name (rules look at it: PSR-4 class names) in a new
    temporary folder; ``newline=""``: the buffer's line breaks as they are."""
    folder = Path(tempfile.mkdtemp(prefix=f"u3k-{spec.tool}-"))
    copy = folder / (path.name if path is not None else spec.default_name)
    try:
        copy.write_text(text, encoding="utf-8", newline="")
    except OSError:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    return copy


def _read_copy(copy: Path, result: process.ProcessResult) -> process.ProcessResult:
    """The run of an ``in_place`` tool as if it had written the file to stdout: what it
    printed (stdout too) becomes the message text for ``ToolSpec.failure``."""
    said = result.stderr + (b"\n" if result.stderr and result.stdout else b"") + result.stdout
    try:
        out = copy.read_bytes() if result.returncode == 0 else b""
    except OSError:
        out = b""
    return process.ProcessResult(result.returncode, out, said, result.timed_out, result.too_large)


def judge(
    spec: ToolSpec,
    text: str,
    result: process.ProcessResult,
    inv: Invocation,
    timeout_s: float = DEFAULT_TIMEOUT,
) -> Outcome:
    """Turn a finished run into an outcome (module docstring: the safety rules)."""
    stderr = result.stderr.decode("utf-8", errors="replace")
    detail = f"{inv.display}\n{stderr}".rstrip()
    if result.timed_out:
        return Failed(
            "timeout",
            f"timed out after {timeout_s:g} s (setting {spec.plugin}.timeout_s)",
            inv.display,
            inv,
        )
    if result.too_large:
        return Failed(
            "error",
            f"{spec.label} wrote more than {process.MAX_OUTPUT_BYTES // (1024 * 1024)} MB "
            "of output — stopped, not formatted",
            inv.display,
            inv,
        )
    code = result.returncode if result.returncode is not None else -1
    if inv.distro is not None:
        failed = _wsl_failure(spec, inv.distro, code, stderr, result.stdout)
        if failed is not None:
            return Failed(failed[0], failed[1], detail, inv)
    verdict = spec.failure(code, stderr)
    if verdict is not None:
        return Failed(verdict[0], verdict[1], detail, inv)
    try:
        out = result.stdout.decode("utf-8")
    except UnicodeDecodeError:
        return Failed("error", f"{spec.label} wrote output that is not UTF-8", detail, inv)
    if not out.strip():
        return Failed("error", f"{spec.label} returned no text (file excluded?)", detail, inv)
    if to_lf(out) == to_lf(text):
        return Unchanged(inv)
    return Formatted(with_eol(out, detect_eol(text)), inv)


def _wsl_failure(
    spec: ToolSpec, distro: str, code: int, stderr: str, stdout: bytes
) -> tuple[FailureKind, str] | None:
    if wslrun.is_service_error(code):
        msg = first_line(
            stdout.decode("utf-8", errors="replace").replace("\x00", "")
        ) or first_line(stderr)
        return "error", f"WSL could not run {spec.label} in {distro}: {msg}"
    if code == wslrun.CD_FAILED and "u3k: no such folder" in stderr:
        return "error", f"{first_line(stderr)} (WSL {distro})"
    if code == 127 and wslrun.NOT_FOUND_MARK in stderr:
        if not spec.uvx:  # not a Python tool: uvx is never tried for it
            return "missing", (
                f"{spec.label} not found in WSL {distro}: install it in the project or on the "
                "distribution's PATH"
            )
        return "missing", (
            f"{spec.label} not found in WSL {distro}: install it in the project's .venv, on PATH, "
            "or install uv there"
        )
    return None
