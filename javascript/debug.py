"""The ``adapter_start`` hook of the Node.js debugger (plugin API 1.8.0): it runs in a worker
thread of the editor, gets everything in its argument and never touches the GUI parts of the API.

The adapter itself is ``node_bridge.py`` (a process of the pack, standard library only, started
with the Python the pack's ``${python}`` placeholder names). This hook prepares what the editor
sends it, so that every mistake is **one clear line before a session starts**:

* **launch**: the ``program`` made absolute and checked; the Node that runs it is found here (the
  launch key ``runtimeExecutable``, else the machine setting ``javascript.debug.node_executable``,
  else ``node`` on ``PATH``), asked for its version and handed over as ``runtimeExecutable``. A
  Node that is missing or older than :data:`MIN_NODE` is a message, not a session that never stops;
* **attach**: ``address`` must be a loopback address (the inspector gives full control of the
  program) and ``port`` a port number; nothing else is looked up;
* the keys of the configuration are checked (a wrong type is a message naming the key) and the
  project folder is handed over as ``cwd`` when the configuration has none.
"""

from __future__ import annotations

import contextlib
import os
import re
import signal
import subprocess
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from untitled3000 import api

SETTING = "debug.node_executable"
MIN_NODE = (18, 0)
VERSION_TIMEOUT_S = 5.0
_VERSION = re.compile(r"^v(\d+)\.(\d+)\.(\d+)")


def _string(args: Mapping[str, Any], key: str) -> str | None:
    value = args.get(key)
    if value is None or value == "":
        return None
    if not isinstance(value, str):
        raise api.HookError(f'"{key}" must be a string')
    return value


def _strings(args: Mapping[str, Any], key: str) -> list[str]:
    value = args.get(key)
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(a, str) for a in value):
        raise api.HookError(
            f'"{key}" must be a list of strings, e.g. ["--max-old-space-size=4096"]'
        )
    return list(value)


def _absolute(path: str, base: str | None, what: str) -> str:
    if os.path.isabs(path):
        return os.path.normpath(path)
    if not base:
        raise api.HookError(
            f'"{what}" {path} is relative and there is no project: give its full path '
            "(or ${fileDirname}/...)"
        )
    return os.path.normpath(os.path.join(base, path))


def find_node(
    executable: str, root: Path, env: Mapping[str, str], os_name: str, *, trusted: bool
) -> str | None:
    """The file ``spawn(executable)`` would run: a name with a folder (an absolute path, or
    ``bin/node`` relative to the project, only in a trusted folder) as it is, a bare name in the
    absolute ``PATH`` folders (never in the project's folder: Windows would look there first);
    on Windows also with ``.exe`` / ``.com`` added (never ``.cmd`` / ``.bat``: they cannot start
    the inspector the way ``node.exe`` does). None when there is no such file."""
    suffixes = ("", ".exe", ".com") if os_name == "windows" else ("",)

    def usable(p: Path) -> str | None:
        for suffix in suffixes:
            q = Path(str(p) + suffix)
            if q.is_file() and (os_name == "windows" or os.access(q, os.X_OK)):
                return str(q)
        return None

    if not executable:
        return None
    if os.path.dirname(executable) or Path(executable).is_absolute():
        path = Path(executable)
        if not path.is_absolute():
            if not trusted:
                raise api.HookError(
                    f"{executable}: a Node inside the project is only started in a trusted "
                    "folder (Project: Trust This Folder); or give its full path"
                )
            path = root / path
        return usable(path)
    path_var = env.get("PATH") or env.get("Path") or ""
    for folder in path_var.split(os.pathsep):
        folder = folder.strip().strip('"')
        if folder and os.path.isabs(folder):
            found = usable(Path(folder) / executable)
            if found:
                return found
    return None


def _taskkill() -> str:
    """``taskkill.exe`` of the Windows system directory, by its full path: a bare name would be
    searched in the current folder (the project) first."""
    import ctypes

    buf = ctypes.create_unicode_buffer(260)
    ctypes.windll.kernel32.GetSystemDirectoryW(buf, 260)  # type: ignore[attr-defined]
    return os.path.join(buf.value or r"C:\Windows\System32", "taskkill.exe")


def _kill_tree(proc: subprocess.Popen[bytes]) -> None:
    with contextlib.suppress(OSError, subprocess.SubprocessError):
        if sys.platform == "win32":
            subprocess.run(
                [_taskkill(), "/PID", str(proc.pid), "/T", "/F"],
                capture_output=True,
                timeout=5,
                creationflags=subprocess.CREATE_NO_WINDOW,
                check=False,
            )
        else:
            os.killpg(proc.pid, signal.SIGKILL)
    with contextlib.suppress(OSError):
        proc.kill()


def node_version(node: str, cwd: str | None, env: Mapping[str, str]) -> tuple[int, int, int] | None:
    """``(major, minor, patch)`` from ``node --version``; None when it does not answer in
    time or in the form ``v22.1.0``."""
    windows = sys.platform == "win32"
    try:
        proc = subprocess.Popen(
            [node, "--version"],
            cwd=cwd or None,
            env=dict(env),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW if windows else 0,
            start_new_session=not windows,
        )
    except OSError:
        return None
    try:
        out, _ = proc.communicate(timeout=VERSION_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        _kill_tree(proc)
        return None
    m = _VERSION.match(out.decode("utf-8", "replace").strip())
    return (int(m.group(1)), int(m.group(2)), int(m.group(3))) if m else None


def node_not_found(configured: str | None, source: str, os_name: str) -> str:
    """The one-line message when no Node could be found (``source`` says where the configured
    path came from)."""
    if configured:
        return f"Node.js not found: {configured} ({source}): fix the path or put node on PATH"
    if os_name == "windows":
        return (
            "Node.js not found on PATH: install it from nodejs.org, then restart the editor "
            f"(or set javascript.{SETTING} to the full path of node.exe)"
        )
    return f"Node.js not found on PATH: install Node.js, or set javascript.{SETTING}"


def node_too_old(version: tuple[int, int, int] | None, node: str) -> str:
    wanted = f"{MIN_NODE[0]}"
    if version is None:
        return (
            f"{node} does not report a Node.js version (node --version): is it Node.js {wanted}+?"
        )
    have = ".".join(map(str, version))
    return f"Node.js {have} is too old: the debugger needs Node.js {wanted} or newer"


def _port(args: Mapping[str, Any], key: str = "port") -> int | None:
    port = args.get(key)
    if port is None:
        return None
    if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
        raise api.HookError(f'"{key}" must be a port number, e.g. 9229')
    return port


def _no_inspector_flags(flags: Sequence[str]) -> None:
    for flag in flags:
        if re.match(r"^--(inspect|debug)", flag) or flag == "--inspect-publish-uid":
            raise api.HookError(
                f'"runtimeArgs" has {flag}: remove it, the debugger starts the inspector itself '
                "(to debug a process you started, use an attach configuration)"
            )


def adapter_start(start: api.AdapterStart) -> api.AdapterLaunch | None:
    args: dict[str, Any] = dict(start.arguments)
    root = str(start.root) if start.root is not None else None
    base = root or (str(Path(start.file).parent) if start.file else None)
    stop = args.get("stopOnEntry")
    if stop is not None and not isinstance(stop, bool):
        raise api.HookError('"stopOnEntry" must be true or false')
    env = args.get("env")
    if env is not None and (
        not isinstance(env, dict) or not all(v is None or isinstance(v, str) for v in env.values())
    ):
        raise api.HookError('"env" must be an object of strings (null removes a variable)')
    args["stopOnEntry"] = start.stop_on_entry if stop is None else stop
    if start.request == "attach":
        address = _string(args, "address") or _string(args, "host")
        if address is not None:
            from .nodedebug.ws import check_loopback  # the adapter's own check, same rules

            try:
                check_loopback(address)
            except ValueError as e:
                raise api.HookError(f'"address": {e}') from None
        _port(args)
        if args.get("websocketAddress") is not None and not isinstance(
            args["websocketAddress"], str
        ):
            raise api.HookError('"websocketAddress" must be a string, ws://127.0.0.1:9229/<id>')
        return start.launch(arguments=args)
    program = _string(args, "program")
    if program is None:
        raise api.HookError(
            'a launch configuration needs a "program" (the .js file to run, e.g. ${file}); '
            'to debug a process that is already running use "request": "attach"'
        )
    node_args = _strings(args, "runtimeArgs")
    _no_inspector_flags(node_args)
    script_args = _strings(args, "args")
    cwd = _string(args, "cwd")
    cwd = _absolute(cwd, base, "cwd") if cwd else base
    program = _absolute(program, cwd, "program")
    if not os.path.isfile(program):
        raise api.HookError(f'program not found: {program} (fix "program")')
    args["program"] = program
    args["args"] = script_args
    args["runtimeArgs"] = node_args
    configured = _string(args, "runtimeExecutable")
    source = "runtimeExecutable"
    if configured is None:
        setting = start.pack_settings.get(SETTING)
        configured = setting.strip() if isinstance(setting, str) and setting.strip() else None
        source = f"javascript.{SETTING}"
    environment = dict(os.environ)
    node = find_node(
        configured or "node",
        Path(cwd or base or "."),
        environment,
        start.os,
        trusted=start.trusted,
    )
    if node is None:
        raise api.HookError(node_not_found(configured, source, start.os))
    version = node_version(node, cwd, environment)
    if version is None or version < (*MIN_NODE, 0):
        raise api.HookError(node_too_old(version, node))
    args["runtimeExecutable"] = node
    if cwd is None:
        cwd = os.path.dirname(program)
    args["cwd"] = cwd
    notes = [f"node: {node} (v{'.'.join(map(str, version))})"]
    return start.launch(arguments=args, notes=notes)
