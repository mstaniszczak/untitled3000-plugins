"""The hooks of the C / C++ pack (plugin API 1.8.0): they run in worker threads of the editor,
get everything in their argument and never touch the GUI parts of the API.

* :func:`server_start` — clangd's command line from the ``cpp.clangd.*`` settings
  (``--background-index``, ``--header-insertion``, ``--clang-tidy``, ``--query-driver``,
  ``--compile-commands-dir`` made absolute or found in the project's build trees, more
  arguments, ``fallbackFlags``) and LLVM's install folders to find it in;
* :func:`lldb_start` / :func:`gdb_start` — the native debug adapters: the program found
  (``"debuggerPath"``, the ``cpp.debug.*`` path settings, ``PATH``, LLVM's folders), the
  launch / attach arguments checked and completed the way the editor's own C / C++ debugging
  did (``program`` and ``cwd`` made absolute, ``.exe`` added on Windows, ``pid`` as a number,
  ``stopOnEntry`` from ``debug.stop_on_entry``, ``"env": {"NAME": null}`` removed from the
  adapter's environment) and, for lldb-dap on Windows, the folder of the Python DLL LLVM's
  lldb is linked against;
* :func:`templates` — the program the project most likely builds, for the launch template's
  input and the starter ``launch.json``.
"""

from __future__ import annotations

import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from untitled3000 import api

from . import project, toolchain

# == clangd =====================================================================================
COMPILE_COMMANDS_FLAG = "--compile-commands-dir"


def is_clangd(program: str) -> bool:
    """``program`` is clangd (``clangd``, ``clangd-18``, a full path to ``clangd.exe`` …)."""
    return Path(program).stem.lower().startswith("clangd")


def _has_flag(argv: Sequence[str], flag: str) -> bool:
    return any(a == flag or a.startswith(flag + "=") for a in argv)


def clangd_args(settings: Mapping[str, Any]) -> list[str]:
    """clangd's command-line flags for the pack's ``clangd.*`` settings."""
    out: list[str] = []
    bg = settings.get("clangd.background_index", True)
    out.append("--background-index" if bg else "--background-index=false")
    insertion = settings.get("clangd.header_insertion", "never")
    if isinstance(insertion, str) and insertion:
        out.append(f"--header-insertion={insertion}")
    if settings.get("clangd.clang_tidy"):
        out.append("--clang-tidy")
    drivers = settings.get("clangd.query_driver") or []
    if isinstance(drivers, str):
        drivers = [drivers]
    drivers = [d for d in drivers if isinstance(d, str) and d]
    if drivers:
        out.append("--query-driver=" + ",".join(drivers))
    ccdir = settings.get("clangd.compile_commands_dir")
    if isinstance(ccdir, str) and ccdir:
        out.append(f"{COMPILE_COMMANDS_FLAG}={ccdir}")
    extra = settings.get("clangd.args") or []
    if isinstance(extra, list):
        out += [a for a in extra if isinstance(a, str)]
    return out


def with_compile_commands_dir(argv: Sequence[str], root: Path) -> tuple[list[str], list[str]]:
    """``argv`` with an absolute ``--compile-commands-dir`` (a relative one is relative to the
    project), or one found in the project's build trees when none is given; and a note."""
    out: list[str] = []
    configured = False
    for arg in argv:
        if arg.startswith(COMPILE_COMMANDS_FLAG + "="):
            configured = True
            value = os.path.expandvars(os.path.expanduser(arg.split("=", 1)[1]))
            p = Path(value)
            arg = f"{COMPILE_COMMANDS_FLAG}={p if p.is_absolute() else root / p}"
        elif arg == COMPILE_COMMANDS_FLAG:
            configured = True
        out.append(arg)
    if configured:
        return out, []
    found = project.find_compile_commands_dir(root)
    if found is None:
        return out, []
    out.append(f"{COMPILE_COMMANDS_FLAG}={found}")
    return out, [f"compile_commands.json: {found}"]


def server_start(start: api.ServerStart) -> api.ServerLaunch | None:
    """clangd's start: the ``cpp.clangd.*`` settings as flags (flags already in the
    command — the user's ``lsp.servers.clangd.command`` — win), ``clangd.path`` instead of
    the program, ``fallbackFlags`` in the initialization options, the compilation database,
    and LLVM's install folders to look for clangd in. A command that does not run clangd
    is left alone."""
    if not start.command or not is_clangd(start.command[0]):
        return None
    s = start.pack_settings
    command = list(start.command)
    path = s.get("clangd.path")
    if isinstance(path, str) and path:
        command[0] = path
    for arg in clangd_args(s):
        flag = arg.split("=", 1)[0]
        if not arg.startswith("-") or not _has_flag(command, flag):
            command.append(arg)
    init = start.initialization_options
    flags = s.get("clangd.fallback_flags") or []
    flags = [f for f in flags if isinstance(f, str)] if isinstance(flags, list) else []
    if flags and (init is None or isinstance(init, Mapping)):
        init = dict(init or {})
        init.setdefault("fallbackFlags", flags)
    command, notes = with_compile_commands_dir(command, start.root)
    return start.launch(
        command=command,
        initialization_options=init,
        search_dirs=toolchain.llvm_bin_dirs(),
        notes=notes,
    )


# == debug adapters =============================================================================
@dataclass(frozen=True, slots=True)
class Native:
    """One native debug adapter: its program names, its path setting, the hint."""

    type: str
    names: tuple[str, ...]
    setting: str  # the pack's setting with a configured path
    install_hint: str
    llvm: bool  # look in LLVM's install folders too


LLDB = Native(
    "lldb-dap",
    ("lldb-dap", "lldb-vscode"),  # lldb-vscode: LLVM 17 and older
    "debug.lldb_dap_path",
    "install LLVM (it ships lldb-dap) or set cpp.debug.lldb_dap_path",
    True,
)
GDB = Native(
    "gdb",
    ("gdb",),
    "debug.gdb_path",
    "install GDB 14 or newer (built with Python) or set cpp.debug.gdb_path",
    False,
)
# keys the editor's Python debugger reads; never meaningful for a native adapter
_PYTHON_KEYS = ("python", "module", "justMyCode", "django", "pytest", "connect", "host", "port")


def program_path(program: str, os_name: str) -> str:
    """``program`` as given, or with ``.exe`` appended on Windows when only that exists."""
    if (
        os_name == "windows"
        and not os.path.exists(program)
        and not program.lower().endswith(".exe")
        and os.path.isfile(program + ".exe")
    ):
        return program + ".exe"
    return program


def _pid(raw: Any) -> int | None:
    if raw is None or raw == "":
        return None
    if isinstance(raw, bool):
        raise api.HookError('"pid" must be a process id (a number)')
    if isinstance(raw, int):
        return raw
    if isinstance(raw, str) and raw.strip().isdigit():
        return int(raw.strip())
    raise api.HookError(f'"pid" must be a process id (a number), not {raw!r}')


def _string(args: Mapping[str, Any], key: str) -> str | None:
    v = args.get(key)
    if v is None or v == "":
        return None
    if not isinstance(v, str):
        raise api.HookError(f'"{key}" must be a string')
    return v


def _find_adapter(start: api.AdapterStart, native: Native, configured: str | None) -> str:
    if configured:
        exe = toolchain.configured_program(configured, start.root, start.find_program)
        if exe is None:
            raise api.HookError(
                f"{start.label}: {configured} not found (cpp.{native.setting} / debuggerPath)"
            )
        return exe
    extra = toolchain.llvm_bin_dirs() if native.llvm else []
    exe = start.find_program(*native.names, extra_dirs=extra)
    if exe is None:
        raise api.HookError(f"{native.names[0]} not found: {native.install_hint}")
    return exe


def _base(start: api.AdapterStart) -> str | None:
    """Where relative paths start: the project, else the active file's folder."""
    if start.root is not None:
        return str(start.root)
    return str(Path(start.file).parent) if start.file else None


def _cwd(start: api.AdapterStart, args: Mapping[str, Any]) -> str | None:
    """``"cwd"`` made absolute (relative: to the project, else the file's folder), or that
    base folder when the configuration has none."""
    base = _base(start)
    cwd = _string(args, "cwd") or base
    if cwd and base and not os.path.isabs(cwd):
        cwd = os.path.join(base, cwd)
    return cwd


def _launch_arguments(start: api.AdapterStart, args: dict[str, Any]) -> dict[str, Any]:
    args.pop("pid", None)  # attach only: never sent with a launch (as in 0.9)
    args.pop("processId", None)
    base = _base(start)
    cwd = _cwd(start, args)
    program = _string(args, "program")
    if not program:
        raise api.HookError('needs "program" (the executable to debug)')
    if not os.path.isabs(program):
        if not (cwd or base):
            raise api.HookError(
                f'"program" {program} is relative and there is no project: give its full '
                "path (or ${fileDirname}/…)"
            )
        program = os.path.join(cwd or base or "", program)
    program = program_path(os.path.normpath(program), start.os)
    if not os.path.isfile(program):
        raise api.HookError(f'program not found: {program} (build it first, or fix "program")')
    argv = args.get("args", [])
    if isinstance(argv, str) or not isinstance(argv, list):
        raise api.HookError('"args" must be a list of strings, e.g. ["--verbose"]')
    if not all(isinstance(a, str) for a in argv):
        raise api.HookError('"args" must be a list of strings')
    stop = args.get("stopOnEntry")
    if stop is not None and not isinstance(stop, bool):
        raise api.HookError('"stopOnEntry" must be true or false')
    args.update(
        program=program,
        args=list(argv),
        stopOnEntry=start.stop_on_entry if stop is None else stop,
    )
    if cwd:
        args["cwd"] = os.path.normpath(cwd)
    return args


def _attach_arguments(start: api.AdapterStart, args: dict[str, Any]) -> dict[str, Any]:
    pid = _pid(args.pop("pid", args.pop("processId", None)))
    args.pop("processId", None)
    cwd = _cwd(start, args)  # a relative "program" starts there, as for a launch
    for key in ("args", "cwd", "stopOnEntry"):  # launch only
        args.pop(key, None)
    if pid is not None:
        args["pid"] = pid
    program = _string(args, "program")
    if program:
        if not os.path.isabs(program) and cwd:
            program = os.path.join(cwd, program)
        args["program"] = program_path(os.path.normpath(program), start.os)
    return args


def _environment(args: dict[str, Any]) -> dict[str, str | None]:
    """``"env"`` of the configuration: the variables it sets stay in the arguments (the
    debuggee gets them), the ones it unsets (``null``) are removed from the adapter's
    environment, which the debuggee inherits."""
    env = args.pop("env", None)
    if env is None:
        return {}
    if not isinstance(env, Mapping) or not all(
        isinstance(v, str) or v is None for v in env.values()
    ):
        raise api.HookError('"env" must be an object of strings (null removes a variable)')
    given = {str(k): v for k, v in env.items() if v is not None}
    if given:
        args["env"] = given
    return {str(k): None for k, v in env.items() if v is None}


def _native_start(start: api.AdapterStart, native: Native) -> api.AdapterLaunch:
    args: dict[str, Any] = dict(start.arguments)
    configured = args.pop("debuggerPath", None) or start.pack_settings.get(native.setting) or None
    if configured is not None and not isinstance(configured, str):
        raise api.HookError('"debuggerPath" must be a string')
    for key in _PYTHON_KEYS:
        args.pop(key, None)
    exe = _find_adapter(start, native, configured)
    env = _environment(args)
    if start.request == "attach":
        args.pop("env", None)  # the debuggee runs already: only the unset ones matter
        args = _attach_arguments(start, args)
        if native is LLDB and "pid" not in args and not args.get("waitFor"):
            raise api.HookError('an lldb-dap "attach" needs "pid" (or "program" + "waitFor": true)')
        if native is GDB and "pid" not in args and not args.get("target"):
            raise api.HookError('a gdb "attach" needs "pid" or "target" (e.g. "localhost:3333")')
    else:
        args = _launch_arguments(start, args)
    notes: list[str] = []
    if native is LLDB and start.os == "windows":
        notes += _python_dll(start, exe, env)
    return start.launch(command=[exe, *start.command[1:]], arguments=args, env=env, notes=notes)


def _python_dll(start: api.AdapterStart, exe: str, env: dict[str, str | None]) -> list[str]:
    """Windows: the folder of the ``python3XY.dll`` LLVM's lldb needs, first on the adapter's
    ``PATH`` (with ``PYTHONHOME`` for a regular install) unless Windows finds it anyway."""
    dll = toolchain.python_dll_needed(Path(exe).parent)
    if dll is None:
        return []
    configured = start.pack_settings.get("debug.lldb_python_dir") or None
    if configured is not None and not isinstance(configured, str):
        configured = None
    base = {k: v for k, v in os.environ.items() if k.upper() not in {n.upper() for n in env}}
    found, on_path = toolchain.find_dll_dir(dll, configured=configured, env=base)
    if found is None:
        version = f"3.{dll[7:-4]}"
        where = (
            f"{configured} has no {dll} (cpp.debug.lldb_python_dir)"
            if configured
            else f"{dll} was not found"
        )
        raise api.HookError(
            f"lldb-dap needs Python {version}: LLVM's lldb is built against {dll}, and "
            f"{where}. Install Python {version} (python.org, 64-bit), or set "
            f"cpp.debug.lldb_python_dir to a folder that has {dll}"
        )
    if on_path:
        return [f"{dll}: {found} (on PATH)"]
    path_key = next((k for k in base if k.upper() == "PATH"), "PATH")
    env[path_key] = str(found) + os.pathsep + base.get(path_key, "")
    if (found / "Lib" / "os.py").is_file() and not base.get("PYTHONHOME"):
        env["PYTHONHOME"] = str(found)  # a regular install: lldb's Python finds its stdlib
    return [f"{dll}: {found} (added to the adapter's PATH)"]


def lldb_start(start: api.AdapterStart) -> api.AdapterLaunch | None:
    return _native_start(start, LLDB)


def gdb_start(start: api.AdapterStart) -> api.AdapterLaunch | None:
    return _native_start(start, GDB)


# == templates ==================================================================================
def templates(query: api.TemplatesQuery) -> api.Templates | None:
    """The program the project most likely builds (relative to the project): the default of
    the launch template's ``program`` input and ``${value:program}`` of the starter file."""
    root = query.root
    if root is None and query.file:
        root = Path(query.file).parent
    if root is None:
        return None
    guess = project.guess_program(root)
    return api.Templates(inputs={"program": guess}, values={"program": guess})
