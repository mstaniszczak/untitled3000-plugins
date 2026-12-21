"""The start hooks of the PHP pack (plugin API 1.8.0). They run in worker threads of the
editor, get everything in their argument and never touch the GUI parts of the API.

* :func:`intelephense_start` — intelephense's ``settings`` from the pack's
  ``php.intelephense.*`` settings (the PHP version, the largest file indexed). Whatever the
  user put into ``lsp.servers.intelephense.settings`` wins. The licence key (the user's
  ``initialization_options``) is passed on untouched and never written to a note.
* :func:`twiggy_start` — twiggy's complete ``twiggy`` settings section (twiggy replaces
  *all* its defaults with what it is sent, and crashes on a missing ``diagnostics``, on a
  PHP it cannot start and on a console that prints no JSON), and ``framework: "ignore"``
  whenever running the project's PHP cannot work or must not happen: an untrusted folder,
  no PHP, no console, a console that fails. A single file (no folder) is refused with a
  message: twiggy needs a workspace folder.
* :func:`phpactor_start` — refuses to start on native Windows: phpactor needs PHP's
  ``posix`` extension, which PHP for Windows does not have.

The program of each server is found by the editor (a bare name: ``PATH`` with ``PATHEXT`` on
Windows, so npm's ``intelephense.cmd`` / ``twiggy-language-server.cmd`` shims and Composer's
``phpactor.bat`` are found; ``node_modules/.bin`` and ``vendor/bin`` of the project only in
a trusted folder). Only twiggy's PHP is looked up here, the way twiggy's Node starts it.
"""

from __future__ import annotations

import contextlib
import copy
import json
import os
import signal
import subprocess
import sys
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from untitled3000 import api


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _fill(tree: dict[str, Any], path: tuple[str, ...], value: Any) -> None:
    """Set ``tree[path…] = value`` unless the tree has a value there already (the user's) or
    something that is not an object on the way (left alone)."""
    node = tree
    for key in path[:-1]:
        child = node.setdefault(key, {})
        if not isinstance(child, dict):
            return
        node = child
    node.setdefault(path[-1], value)


def _launch(start: api.ServerStart, tree: dict[str, Any], notes: tuple[str, ...] = ()) -> Any:
    """``start.launch`` with ``tree`` as the settings; None when nothing changed."""
    if tree == dict(start.settings) and not notes:
        return None
    return start.launch(settings=tree, notes=notes)


#: the largest ``intelephense.files.maxSize`` the pack sends (100 MB): a bigger value only
#: makes intelephense read huge generated files
MAX_FILE_SIZE = 100_000_000


def _size(value: Any) -> int | None:
    """``value`` as a size in bytes: a positive whole number (``5e6`` is read as a float by
    JSON and counts), at most :data:`MAX_FILE_SIZE`; None for anything else."""
    if isinstance(value, bool):
        return None
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    if isinstance(value, int) and value > 0:
        return min(value, MAX_FILE_SIZE)
    return None


def intelephense_start(start: api.ServerStart) -> api.ServerLaunch | None:
    """Fill intelephense's settings from ``php.intelephense.*``, below what the user's own
    ``lsp.servers.intelephense.settings`` say."""
    tree = copy.deepcopy(dict(start.settings))
    version = _text(start.pack_settings.get("intelephense.php_version"))
    if version:
        _fill(tree, ("intelephense", "environment", "phpVersion"), version)
    size = _size(start.pack_settings.get("intelephense.max_file_size"))
    if size is not None:
        _fill(tree, ("intelephense", "files", "maxSize"), size)
    return _launch(start, tree)


def phpactor_start(start: api.ServerStart) -> api.ServerLaunch | None:
    """phpactor needs PHP's ``posix`` extension, which PHP for Windows does not have (its
    ``php -m`` lists no ``posix``): it cannot run on native Windows, so say so instead of
    starting a server that dies."""
    if start.os == "windows":
        raise api.HookError(
            "phpactor does not run on native Windows (it needs PHP's posix extension, which "
            "PHP for Windows lacks): use intelephense"
        )
    return None


# == twiggy =====================================================================================
#: what twiggy (26.x) uses when it is sent nothing. Once the editor sends it settings,
#: twiggy replaces *all* of this with what it got (a missing ``diagnostics`` crashes it), so
#: the section is always sent complete.
TWIGGY_DEFAULTS: dict[str, Any] = {
    "autoInsertSpaces": True,
    "inlayHints": {"macro": True, "block": True, "macroArguments": True},
    "phpExecutable": "php",
    "symfonyConsolePath": "./bin/console",
    "vanillaTwigEnvironmentPath": "",
    "framework": "symfony",
    "diagnostics": {"twigCsFixer": True},
}
FRAMEWORKS = ("symfony", "craft", "twig", "ignore")
#: pack setting → twiggy's own key
_TWIGGY_KEYS = {
    "twiggy.framework": "framework",
    "twiggy.php_executable": "phpExecutable",
    "twiggy.symfony_console_path": "symfonyConsolePath",
    "twiggy.vanilla_twig_environment_path": "vanillaTwigEnvironmentPath",
}
#: the whole probe of the console (``debug:router`` and ``debug:twig``) may take this long;
#: a start hook has 5 s in all
PROBE_SECONDS = 3.0


def _complete_twiggy(section: dict[str, Any]) -> None:
    """Fill what ``section`` lacks from :data:`TWIGGY_DEFAULTS`; a value of the wrong type
    (a string for a boolean …) is replaced, a partial object is completed."""
    for key, default in TWIGGY_DEFAULTS.items():
        have = section.get(key)
        if isinstance(default, dict):
            if not isinstance(have, dict):
                section[key] = copy.deepcopy(default)
                continue
            for sub, value in default.items():
                if not isinstance(have.get(sub), type(value)):
                    have[sub] = value
        elif not isinstance(have, type(default)):
            section[key] = default


def _environment(start: api.ServerStart) -> dict[str, str]:
    env = dict(os.environ)
    for name, value in start.env.items():
        env[name] = value
    return env


def find_php(executable: str, root: Path, env: Mapping[str, str], os_name: str) -> str | None:
    """The file Node's ``spawn(executable)`` would run: a name with a folder (an absolute
    path, or ``bin/php`` relative to the project) as it is, a bare name in the ``PATH``
    folders; on Windows also with ``.exe`` / ``.com`` added (never ``.bat`` / ``.cmd``:
    ``spawn`` cannot start those). None when there is no such file."""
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
        return usable(path if path.is_absolute() else root / path)
    path_var = env.get("PATH") or env.get("Path") or ""
    for folder in path_var.split(os.pathsep):
        folder = folder.strip().strip('"')
        if folder and os.path.isabs(folder):
            found = usable(Path(folder) / executable)
            if found:
                return found
    return None


def run_limited(
    argv: Sequence[str], cwd: Path, env: Mapping[str, str], seconds: float
) -> tuple[int | None, str, str]:
    """Run ``argv`` for at most ``seconds``: ``(exit code, stdout, stderr)``; the exit code is
    None when the time ran out, after the process **and its children** were ended. No window
    on Windows. ``OSError`` when the program cannot be started."""
    windows = sys.platform == "win32"
    proc = subprocess.Popen(
        list(argv),
        cwd=cwd,
        env=dict(env),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        creationflags=subprocess.CREATE_NO_WINDOW if windows else 0,
        start_new_session=not windows,
    )
    try:
        out, err = proc.communicate(timeout=max(seconds, 0.05))
    except subprocess.TimeoutExpired:
        _kill_tree(proc)
        try:
            out, err = proc.communicate(timeout=2)
        except subprocess.TimeoutExpired:
            out = err = b""
        return None, out.decode("utf-8", "replace"), err.decode("utf-8", "replace")
    return proc.returncode, out.decode("utf-8", "replace"), err.decode("utf-8", "replace")


def _taskkill() -> str:
    """``taskkill.exe`` of the Windows system directory, by its full path: a bare name would be
    searched in the current folder (the project) first."""
    import ctypes

    buf = ctypes.create_unicode_buffer(260)
    ctypes.windll.kernel32.GetSystemDirectoryW(buf, 260)  # type: ignore[attr-defined]
    return os.path.join(buf.value or r"C:\Windows\System32", "taskkill.exe")


def _kill_tree(proc: subprocess.Popen[bytes]) -> None:
    """End ``proc`` and its children (PHP's console may start more processes)."""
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


def _first_line(text: str) -> str:
    for line in text.splitlines():
        if line.strip():
            return line.strip()[:80]
    return ""


def probe_console(php: str, console: Path, root: Path, env: Mapping[str, str]) -> tuple[str, str]:
    """Run what twiggy runs at start (``php -d display_errors=stderr <console> debug:router
    --format json`` and ``debug:twig``) and check both print JSON: twiggy crashes on a
    console that does not. ``("ok", "")``; ``("slow", message)`` when :data:`PROBE_SECONDS`
    ran out (twiggy would wait too: not an error); ``("failed", message)``."""
    deadline = time.monotonic() + PROBE_SECONDS
    for command in ("debug:router", "debug:twig"):
        argv = [php, "-d", "display_errors=stderr", str(console), command, "--format", "json"]
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return "slow", f"the console did not answer within {PROBE_SECONDS:g} s: not checked"
        try:
            code, out, err = run_limited(argv, root, env, remaining)
        except OSError as e:
            return "failed", f"PHP cannot be started ({e.strerror or e})"
        if code is None:
            return "slow", f"the console did not answer within {PROBE_SECONDS:g} s: not checked"
        try:
            json.loads(out)
        except ValueError:
            why = _first_line(err) or _first_line(out) or f"exit code {code}"
            return "failed", f"{command} printed no JSON ({why})"
    return "ok", ""


def _craft_ready(root: Path) -> bool:
    """A Craft CMS install twiggy can load: ``craft`` + ``bootstrap.php`` + the CMS in
    ``vendor`` in the project or in one of its folders."""
    bases = [root, *sorted(p for p in root.glob("*") if p.is_dir())]
    return any(
        (b / "craft").exists()
        and (b / "bootstrap.php").is_file()
        and (b / "vendor" / "craftcms" / "cms" / "bootstrap" / "web.php").is_file()
        for b in bases
    )


def _unusable(
    start: api.ServerStart, section: dict[str, Any], framework: str
) -> tuple[str | None, str | None]:
    """Why twiggy's ``framework`` cannot work in this trusted folder (None: it can), and a
    harmless remark. May run the project's console: trusted folders only."""
    env = _environment(start)
    php = find_php(section["phpExecutable"], start.root, env, start.os)
    if php is None:
        return (
            f"PHP not found: {section['phpExecutable']} - set php.twiggy.php_executable or put "
            "php on PATH",
            None,
        )
    if os.path.dirname(section["phpExecutable"]) and not os.path.isabs(section["phpExecutable"]):
        section["phpExecutable"] = php  # unambiguous for twiggy's Node
    if framework == "symfony":
        console = Path(section["symfonyConsolePath"])
        console = console if console.is_absolute() else start.root / console
        if not console.is_file():
            return f"no Symfony console at {section['symfonyConsolePath']}", None
        status, message = probe_console(php, console, start.root, env)
        if status == "failed":
            return message, None
        return None, message or None
    if framework == "craft" and not _craft_ready(start.root):
        return "no Craft CMS install (craft, bootstrap.php, vendor/craftcms) found", None
    if framework == "twig":
        env_file = section["vanillaTwigEnvironmentPath"]
        path = Path(env_file) if env_file else None
        if path is None or not (path if path.is_absolute() else start.root / path).is_file():
            return "framework twig needs php.twiggy.vanilla_twig_environment_path (a file)", None
    return None, None


def twiggy_start(start: api.ServerStart) -> api.ServerLaunch | None:
    """twiggy's complete ``twiggy`` section: the user's ``lsp.servers.twiggy.settings`` first,
    then ``php.twiggy.*``, then twiggy's own defaults. ``framework`` becomes ``"ignore"``
    (with a one-line note) when it is unknown, the folder is not trusted, or running the
    project's PHP cannot work (no PHP, no console, a console that prints no JSON …): twiggy
    then works from the templates alone instead of crashing."""
    if start.single_file:
        raise api.HookError(
            "twiggy needs a project folder: open the folder, not a single file "
            "(a language server for Twig has no workspace without it)"
        )
    tree = copy.deepcopy(dict(start.settings))
    section = tree.get("twiggy")
    if not isinstance(section, dict):
        section = tree["twiggy"] = {}
    for pack_key, key in _TWIGGY_KEYS.items():
        value = _text(start.pack_settings.get(pack_key))
        if value and section.get(key) in (None, ""):
            section[key] = value
    framework = section.get("framework", TWIGGY_DEFAULTS["framework"])  # before completing
    _complete_twiggy(section)
    notes: list[str] = []
    reason: str | None = None
    if framework not in FRAMEWORKS:
        reason = f"unknown framework {framework!r}: one of {', '.join(FRAMEWORKS)}"
    elif framework != "ignore" and not start.trusted:
        reason = "the folder is not trusted: the project's PHP is not run"
    elif framework != "ignore":
        reason, remark = _unusable(start, section, framework)
        if remark:
            notes.append(f"twiggy: {remark}")
    if reason is not None:
        section["framework"] = "ignore"
        notes.insert(0, f"twiggy.framework: ignore ({reason})")
    return start.launch(settings=tree, notes=tuple(notes))
