"""The ``adapter_start`` hook of the PHP debugger (plugin API 1.8.0): it runs in a worker
thread of the editor, gets everything in its argument and never touches the GUI parts of the
API.

The adapter itself is ``xdebug_bridge.py`` (a process of the pack, standard library only, started
with the Python the pack's ``${python}`` placeholder names). This hook prepares what the editor
sends it:

* **the program to run** (``"program"``): made absolute, checked; the PHP that runs it is found
  here (the launch key ``runtimeExecutable``, else the machine setting
  ``php.debug.php_executable``, else ``php`` on ``PATH``) and handed over as ``runtimeExecutable``.
  A PHP that cannot be found is a one-line error, not a session that never stops;
* **listening** (no ``"program"``): nothing to look up, the bridge only waits on ``port``;
* the keys of the configuration are checked (a wrong type is a message naming the key) and the
  project folder is handed over as ``projectRoot``: the only place besides ``cwd``, the script's
  folder and the mapped folders whose files the debugger opens as tabs.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from untitled3000 import api

from .hooks import find_php

SETTING = "debug.php_executable"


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
        raise api.HookError(f'"{key}" must be a list of strings, e.g. ["--verbose"]')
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


def php_not_found(configured: str | None, source: str, os_name: str) -> str:
    """The one-line message when no PHP could be found (``source`` says where the configured
    path came from)."""
    if configured:
        return f"PHP not found: {configured} ({source}): fix the path or put php on PATH"
    if os_name == "windows":
        return (
            "PHP not found on PATH: unzip PHP from windows.php.net (with the Xdebug DLL, see the "
            "pack's README), then put its folder on PATH and restart the editor, or set "
            f"php.{SETTING} to the full path of php.exe"
        )
    return f"PHP not found on PATH: install PHP with Xdebug, or set php.{SETTING}"


def _path_mappings(value: Any, base: str | None) -> Any:
    """``pathMappings`` with relative local folders made absolute (to the project)."""

    def local(path: Any) -> Any:
        if isinstance(path, str) and path and base and not os.path.isabs(path):
            return os.path.normpath(os.path.join(base, path))
        return path

    if value is None:
        return None
    if isinstance(value, dict) and all(isinstance(v, str) for v in value.values()):
        return {str(k): local(v) for k, v in value.items()}
    if isinstance(value, list) and all(isinstance(m, dict) for m in value):
        return [{**m, "localRoot": local(m.get("localRoot"))} for m in value]
    raise api.HookError(
        '"pathMappings" must be {"/path/on/the/server": "${workspaceFolder}"} '
        'or [{"remoteRoot": "/path/on/the/server", "localRoot": "..."}]'
    )


def adapter_start(start: api.AdapterStart) -> api.AdapterLaunch | None:
    args: dict[str, Any] = dict(start.arguments)
    root = str(start.root) if start.root is not None else None
    base = root or (str(Path(start.file).parent) if start.file else None)
    program = _string(args, "program")
    php_args = _strings(args, "runtimeArgs")
    script_args = _strings(args, "args")
    hostname = _string(args, "hostname")
    port = args.get("port")
    if port is not None and (
        not isinstance(port, int) or isinstance(port, bool) or not 0 <= port <= 65535
    ):
        raise api.HookError('"port" must be a port number, e.g. 9003')
    stop = args.get("stopOnEntry")
    if stop is not None and not isinstance(stop, bool):
        raise api.HookError('"stopOnEntry" must be true or false')
    env = args.get("env")
    if env is not None and (
        not isinstance(env, dict) or not all(v is None or isinstance(v, str) for v in env.values())
    ):
        raise api.HookError('"env" must be an object of strings (null removes a variable)')
    if args.get("xdebugSettings") is not None and not isinstance(args["xdebugSettings"], dict):
        raise api.HookError('"xdebugSettings" must be an object, e.g. {"max_depth": 3}')
    cwd = _string(args, "cwd")
    cwd = _absolute(cwd, base, "cwd") if cwd else base
    notes: list[str] = []
    if program is None:
        if script_args or php_args:
            raise api.HookError(
                'a PHP configuration runs "program", or listens for Xdebug without one: '
                '"args" and "runtimeArgs" need a "program"'
            )
        args.pop("runtimeExecutable", None)
    else:
        program = _absolute(program, cwd, "program")
        if not os.path.isfile(program):
            raise api.HookError(f'program not found: {program} (fix "program")')
        args["program"] = program
        args["args"] = script_args
        configured = _string(args, "runtimeExecutable")
        source = "runtimeExecutable"
        if configured is None:
            setting = start.pack_settings.get(SETTING)
            configured = setting.strip() if isinstance(setting, str) and setting.strip() else None
            source = f"php.{SETTING}"
        php = find_php(configured or "php", Path(cwd or base or "."), dict(os.environ), start.os)
        if php is None:
            raise api.HookError(php_not_found(configured, source, start.os))
        args["runtimeExecutable"] = php
        notes.append(f"php: {php}")
        if cwd is None:
            cwd = os.path.dirname(program)
    if cwd:
        args["cwd"] = cwd
    if root:
        args["projectRoot"] = root
    mappings = _path_mappings(args.get("pathMappings"), base)
    if mappings is not None:
        args["pathMappings"] = mappings
    args["stopOnEntry"] = start.stop_on_entry if stop is None else stop
    if hostname:
        args["hostname"] = hostname
    return start.launch(arguments=args, notes=notes)
