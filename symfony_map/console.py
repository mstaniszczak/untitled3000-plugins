"""The live reading: ask the project's own ``bin/console`` (``--format=json``).

It sees what the static reading cannot — routes of bundles and imported resources, every
console command — but it *runs the project's code*, so the plugin only uses it in a trusted
folder (``ctx.is_trusted``) and with programs from machine-scope settings.

The parsing is pure; :func:`run` is the only function that starts a process."""

from __future__ import annotations

import contextlib
import json
import os
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .index import inside
from .scan import Command, Psr4, Route, locate, valid_command

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
MAX_OUTPUT = 4_000_000  # bytes read from a console call; more ends it
MAX_CONSOLE_BYTES = 1_000_000  # a "console" script larger than this is not run


class ConsoleError(Exception):
    """``bin/console`` could not be run, failed, or answered something else than JSON."""


def find_program(executable: str, root: Path, env: Mapping[str, str]) -> str | None:
    """The file ``executable`` names, found here and not by the system: a name with a folder
    (absolute, or relative to the project) as it is, a bare name in the absolute ``PATH``
    folders only - never in the current folder, which on Windows is searched first and is
    the project. On Windows also with ``.exe`` / ``.com`` added (a ``.cmd`` shim is not
    started: spell it out in the setting to use one). None when there is no such file."""
    windows = sys.platform == "win32"
    suffixes = ("", ".exe", ".com") if windows else ("",)

    def usable(p: Path) -> str | None:
        for suffix in suffixes:
            q = Path(str(p) + suffix)
            if q.is_file() and (windows or os.access(q, os.X_OK)):
                return str(q)
        return None

    if not executable:
        return None
    if os.path.dirname(executable) or Path(executable).is_absolute():
        path = Path(executable)
        return usable(path if path.is_absolute() else root / path)
    for folder in (env.get("PATH") or env.get("Path") or "").split(os.pathsep):
        folder = folder.strip().strip('"')
        if folder and os.path.isabs(folder):
            found = usable(Path(folder) / executable)
            if found:
                return found
    return None


def argv(php: Sequence[str], console: str, args: Sequence[str]) -> list[str]:
    return [*php, console, *args, "--no-interaction", "--no-ansi"]


def _taskkill() -> str:
    """``taskkill.exe`` by its full path in the Windows system directory (a bare name would be
    looked for in the current folder, the project, first)."""
    import ctypes

    buf = ctypes.create_unicode_buffer(260)
    ctypes.windll.kernel32.GetSystemDirectoryW(buf, 260)  # type: ignore[attr-defined]
    return os.path.join(buf.value or r"C:\Windows\System32", "taskkill.exe")


def kill_tree(proc: subprocess.Popen[bytes]) -> None:
    """End ``proc`` and its children (a console may start more processes)."""
    with contextlib.suppress(OSError, subprocess.SubprocessError):
        if sys.platform == "win32":
            subprocess.run(
                [_taskkill(), "/PID", str(proc.pid), "/T", "/F"],
                capture_output=True,
                timeout=5,
                creationflags=NO_WINDOW,
                check=False,
            )
        else:
            os.killpg(proc.pid, signal.SIGKILL)
    with contextlib.suppress(OSError):
        proc.kill()


def _drain(stream: Any, sink: bytearray, limit: int, over: threading.Event) -> None:
    """Read ``stream`` to its end, keeping at most ``limit`` bytes; sets ``over`` when more
    came (the caller then ends the process)."""
    with contextlib.suppress(OSError, ValueError):
        while chunk := stream.read(65536):
            room = limit - len(sink)
            if room > 0:
                sink += chunk[:room]
            if len(chunk) > room:
                over.set()


@dataclass(frozen=True, slots=True)
class Result:
    """What a console call left: both streams (cut at the limits), the exit code (None when it
    was ended), and why it was ended."""

    out: str
    err: str
    code: int | None
    timed_out: bool = False
    cancelled: bool = False
    cut: bool = False  # more than ``max_output`` bytes came


def execute(
    php: Sequence[str],
    console: str,
    args: Sequence[str],
    *,
    cwd: Path,
    timeout: float,
    env: Mapping[str, str] | None = None,
    max_output: int = MAX_OUTPUT,
    cancel: threading.Event | None = None,
    command_line: Sequence[str] = (),
) -> Result:
    """Run ``php bin/console <args>``. The program is looked up by :func:`find_program`; the
    call is ended with its children after ``timeout`` seconds, when ``cancel`` is set or when
    it prints more than ``max_output`` bytes; the console script must lie inside ``cwd``.
    ``ConsoleError`` when it cannot be started at all."""
    environment = dict(os.environ if env is None else env)
    if command_line:  # the whole command is the user's (a container, the Symfony CLI)
        head, rest, setting = command_line[0], list(command_line[1:]), "console_command"
    else:
        script = cwd / console
        if not inside(str(cwd), str(script)) or not script.is_file():
            raise ConsoleError(f"{console} is not a file of the project")
        if script.stat().st_size > MAX_CONSOLE_BYTES:
            raise ConsoleError(f"{console} is too large to be a console script")
        head, rest, setting = (php[0] if php else "php"), [*php[1:], console], "php"
    program = find_program(head, cwd, environment)
    if program is None:
        raise ConsoleError(f"{head} not found (setting symfony_map.{setting})")
    command = [program, *rest, *args, "--no-interaction", "--no-ansi"]
    windows = sys.platform == "win32"
    try:
        proc = subprocess.Popen(
            command,
            cwd=str(cwd),
            env=environment,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            creationflags=NO_WINDOW,
            start_new_session=not windows,
        )
    except OSError as e:
        raise ConsoleError(f"cannot run {php[0]}: {e.strerror or e}") from None
    out, err = bytearray(), bytearray()
    over = threading.Event()
    readers = [
        threading.Thread(target=_drain, args=(proc.stdout, out, max_output, over), daemon=True),
        threading.Thread(
            target=_drain, args=(proc.stderr, err, 100_000, threading.Event()), daemon=True
        ),
    ]
    for t in readers:
        t.start()
    deadline = time.monotonic() + max(timeout, 0.05)
    timed_out = cancelled = False
    while proc.poll() is None:
        if over.is_set():
            break
        if cancel is not None and cancel.is_set():
            cancelled = True
            break
        if time.monotonic() > deadline:
            timed_out = True
            break
        time.sleep(0.02)
    ended = proc.poll() is None
    if ended:
        kill_tree(proc)
    with contextlib.suppress(subprocess.TimeoutExpired):
        proc.wait(timeout=5)
    for t in readers:
        t.join(timeout=2)
    return Result(
        out.decode("utf-8", "replace"),
        err.decode("utf-8", "replace"),
        None if ended else proc.returncode,
        timed_out,
        cancelled,
        over.is_set(),
    )


def run(
    php: Sequence[str],
    console: str,
    args: Sequence[str],
    *,
    cwd: Path,
    timeout: float,
    env: Mapping[str, str] | None = None,
    max_output: int = MAX_OUTPUT,
    cancel: threading.Event | None = None,
    command_line: Sequence[str] = (),
) -> str:
    """The output of ``php bin/console <args>`` (stdout); ``ConsoleError`` when it failed, ran
    out of time or was cancelled. Output over ``max_output`` bytes is cut."""
    r = execute(
        php,
        console,
        args,
        cwd=cwd,
        timeout=timeout,
        env=env,
        max_output=max_output,
        cancel=cancel,
        command_line=command_line,
    )
    if r.cancelled:
        raise ConsoleError(f"bin/console {args[0]} was cancelled")
    if r.timed_out:
        raise ConsoleError(f"bin/console {args[0]} took longer than {timeout:g} s")
    if r.code != 0 and not r.cut:
        lines = (r.err.strip() or r.out.strip()).splitlines()
        first = next((line.strip() for line in lines if line.strip()), "no message")
        raise ConsoleError(f"bin/console {args[0]} failed (exit {r.code}): {first[:200]}")
    return r.out


def _json(text: str, what: str) -> Any:
    start = min((i for i in (text.find("{"), text.find("[")) if i >= 0), default=-1)
    if start < 0:
        raise ConsoleError(f"{what}: no JSON in the answer")
    try:
        return json.loads(text[start:])  # deprecation notices may come before it
    except ValueError as e:
        raise ConsoleError(f"{what}: {e}") from None


def parse_routes(text: str, psr4: Psr4, root: Path | None = None) -> list[Route]:
    """``debug:router --format=json``: ``{name: {path, method, defaults: {_controller}}}``."""
    data = _json(text, "debug:router")
    if not isinstance(data, dict):
        raise ConsoleError("debug:router: not an object")
    out: list[Route] = []
    for name, info in data.items():
        if not isinstance(info, dict):
            continue
        defaults = info.get("defaults")
        controller = defaults.get("_controller") if isinstance(defaults, dict) else None
        controller = controller if isinstance(controller, str) else ""
        method = str(info.get("method") or "ANY")
        methods = () if method == "ANY" else tuple(m for m in method.split("|") if m)
        file, line = locate(controller, psr4, root) if controller else ("", 0)
        out.append(Route(str(name), str(info.get("path") or ""), methods, controller, file, line))
    return sorted(out, key=lambda r: r.name)


def parse_commands(text: str) -> list[Command]:
    """``list --format=json``: ``{commands: [{name, description, hidden}]}``."""
    data = _json(text, "list")
    commands = data.get("commands") if isinstance(data, dict) else None
    if not isinstance(commands, list):
        raise ConsoleError("list: no commands in the answer")
    out = [
        Command(str(c["name"]), str(c.get("description") or ""))
        for c in commands
        if isinstance(c, dict)
        and isinstance(c.get("name"), str)
        and valid_command(c["name"])
        and not c.get("hidden")
    ]
    return sorted(out, key=lambda c: c.name)


def container_json(text: str) -> Any:
    """``debug:container --format=json``: ``{definitions: {id: ...}, aliases: {id: ...}}``."""
    data = _json(text, "debug:container")
    if not isinstance(data, dict) or not isinstance(data.get("definitions"), dict):
        raise ConsoleError("debug:container: no services in the answer")
    return data
