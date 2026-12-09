"""The live reading: ask the project's own ``bin/console`` (``--format=json``).

It sees what the static reading cannot — routes of bundles and imported resources, every
console command — but it *runs the project's code*, so the plugin only uses it in a trusted
folder (``ctx.is_trusted``) and with programs from machine-scope settings.

The parsing is pure; :func:`run` is the only function that starts a process."""

from __future__ import annotations

import json
import os
import subprocess
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from .scan import Command, Psr4, Route, locate

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
MAX_OUTPUT = 4_000_000


class ConsoleError(Exception):
    """``bin/console`` could not be run, failed, or answered something else than JSON."""


def argv(php: Sequence[str], console: str, args: Sequence[str]) -> list[str]:
    return [*php, console, *args, "--no-interaction", "--no-ansi"]


def run(
    php: Sequence[str],
    console: str,
    args: Sequence[str],
    *,
    cwd: Path,
    timeout: float,
    env: dict[str, str] | None = None,
) -> str:
    """The output of ``php bin/console <args>`` (stdout; stderr when it failed)."""
    command = argv(php, console, args)
    try:
        done = subprocess.run(
            command,
            cwd=str(cwd),
            env={**os.environ, **(env or {})},
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=timeout,
            check=False,
            creationflags=NO_WINDOW,
        )
    except FileNotFoundError:
        raise ConsoleError(f"{command[0]} not found (setting symfony_map.php)") from None
    except subprocess.TimeoutExpired:
        raise ConsoleError(f"bin/console {args[0]} took longer than {timeout:g} s") from None
    except OSError as e:
        raise ConsoleError(f"cannot run {command[0]}: {e.strerror or e}") from None
    out = done.stdout[:MAX_OUTPUT].decode("utf-8", "replace")
    if done.returncode != 0:
        err = (done.stderr.decode("utf-8", "replace").strip() or out.strip()).splitlines()
        text = next((line.strip() for line in err if line.strip()), "no message")
        raise ConsoleError(f"bin/console {args[0]} failed (exit {done.returncode}): {text}")
    return out


def _json(text: str, what: str) -> Any:
    start = min((i for i in (text.find("{"), text.find("[")) if i >= 0), default=-1)
    if start < 0:
        raise ConsoleError(f"{what}: no JSON in the answer")
    try:
        return json.loads(text[start:])  # deprecation notices may come before it
    except ValueError as e:
        raise ConsoleError(f"{what}: {e}") from None


def parse_routes(text: str, psr4: Psr4) -> list[Route]:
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
        file, line = locate(controller, psr4) if controller else ("", 0)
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
        if isinstance(c, dict) and c.get("name") and not c.get("hidden")
    ]
    return sorted(out, key=lambda c: c.name)
