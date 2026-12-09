r"""Running a tool inside a WSL distribution (a project under ``\\wsl.localhost\<distro>\…``).

A file in WSL is formatted by the distribution's own tool, with the distribution's Python
and the project's Linux virtual environment — the Windows black would neither find
``.venv/bin`` nor run the project's version.

Paths (same rules as the editor): ``\\wsl.localhost\<distro>\…`` and the older
``\\wsl$\<distro>\…``, either slash, the ``\\?\UNC\`` prefix, any host case →
``(distro, /linux/path)``; ``..`` never climbs above ``/``.

The command line (like the editor's git-in-WSL transport, ``core/wsl.py``):
``wsl.exe -d <distro> --cd / --exec env PYTHONIOENCODING=utf-8 PYTHONSAFEPATH=1 sh -c
SCRIPT u3k <cwd> <tool> <python> <safe> <n> [tool_path…] <args…>``. ``safe`` 1 (the folder
is not trusted): the script skips the project interpreter and ``.venv`` / ``venv``.

* ``--exec`` hands every argument over unchanged (spaces, quotes, non-ASCII) — ``--`` would
  go through the login shell, which splits and expands them again.
* ``--cd`` is ``/`` and the script changes the directory itself: ``wsl.exe --cd <missing
  dir>`` prints an error and exits 0 without running anything.
* The script finds the tool inside the distribution: the ``tool_path`` setting (the first
  ``n`` arguments) → the script next to the project interpreter (project.json ``"python"``)
  → ``.venv/bin``, ``venv/bin`` → the project's own folders for the tool (``U3K_BIN_DIRS``:
  ``node_modules/.bin``; trusted folders only) → ``PATH`` → ``~/.local/bin`` → ``uvx`` (on
  PATH or in ``~/.local/bin``) — only for a Python tool: with ``U3K_UVX=0`` (prettier)
  ``uvx <tool>`` would download and run an unrelated PyPI package of that name, so it is
  never tried; none → exit 127 with :data:`NOT_FOUND_MARK` on stderr.
* The tool runs in its own session (``setsid``) with stdin passed through; killing
  ``wsl.exe`` on a timeout hangs up the relay's terminal and the script's trap ends the
  tool's whole process group (SIGTERM, SIGKILL 3 s later).

Pure functions (string work), no file system access.
"""

from __future__ import annotations

import os
import posixpath
import shlex
from collections.abc import Sequence
from pathlib import Path

from .lookup import find_program

_WSL_HOSTS = frozenset({"wsl.localhost", "wsl$"})
WSL_HOST = "wsl.localhost"

#: Environment of the ``wsl.exe`` process itself: its own messages in UTF-8.
WSL_EXE_ENV = {"WSL_UTF8": "1"}

#: ``wsl.exe``'s exit code when WSL itself failed (unknown distribution, WSL broken …).
WSL_SERVICE_ERROR = 0xFFFFFFFF

#: Exit code of the script when the project folder does not exist in the distribution.
CD_FAILED = 128

#: stderr marker of the script when the tool was not found (exit code 127).
NOT_FOUND_MARK = "u3k: not found:"

SCRIPT = """\
cd "$1" 2>/dev/null || { echo "u3k: no such folder: $1" >&2; exit 128; }
tool=$2 py=$3 safe=$4 n=$5
shift 5
if [ "$n" -eq 0 ]; then
  found=
  if [ -n "$py" ] && [ "$safe" != 1 ]; then
    [ -d "$py" ] && py=$py/bin/python
    case $py in */*) ;; *) py=$(command -v "$py" 2>/dev/null) ;; esac
    if [ -n "$py" ] && [ -x "${py%/*}/$tool" ]; then found=${py%/*}/$tool; fi
  fi
  if [ -z "$found" ] && [ "$safe" != 1 ]; then
    for d in .venv venv; do
      if [ -x "$d/bin/$tool" ]; then found=$PWD/$d/bin/$tool; break; fi
    done
  fi
  if [ -z "$found" ] && [ "$safe" != 1 ] && [ -n "$U3K_BIN_DIRS" ]; then
    old_ifs=$IFS
    IFS=:
    for d in $U3K_BIN_DIRS; do
      if [ -x "$d/$tool" ]; then found=$PWD/$d/$tool; break; fi
    done
    IFS=$old_ifs
  fi
  uvx=${U3K_UVX:-1}
  if [ -n "$found" ]; then set -- "$found" "$@"
  elif command -v "$tool" >/dev/null 2>&1; then set -- "$tool" "$@"
  elif [ -x "$HOME/.local/bin/$tool" ]; then set -- "$HOME/.local/bin/$tool" "$@"
  elif [ "$uvx" != 0 ] && command -v uvx >/dev/null 2>&1; then set -- uvx "$tool" "$@"
  elif [ "$uvx" != 0 ] && [ -x "$HOME/.local/bin/uvx" ]; then
    set -- "$HOME/.local/bin/uvx" "$tool" "$@"
  elif [ "$uvx" != 0 ]; then
    echo "u3k: not found: $tool (project .venv/bin, PATH, ~/.local/bin, uvx)" >&2
    exit 127
  else
    echo "u3k: not found: $tool (${U3K_BIN_DIRS:+project $U3K_BIN_DIRS, }PATH, ~/.local/bin)" >&2
    exit 127
  fi
fi
if [ "$safe" = 1 ] && [ "$n" -gt 0 ]; then
  # an untrusted folder: the user's tool_path must not resolve against the project folder
  first=$1
  case $first in
    /*) ;;
    */*) echo "u3k: not found: $first (tool_path must be absolute or a command on PATH)" >&2
         exit 127 ;;
    *) first=$(command -v "$first" 2>/dev/null) || first=
       case $first in
         /*) ;;
         *) echo "u3k: not found: $1 (tool_path)" >&2; exit 127 ;;
       esac ;;
  esac
  shift
  set -- "$first" "$@"
fi
command -v setsid >/dev/null 2>&1 || exec "$@"
exec 3<&0
setsid "$@" <&3 3<&- &
p=$!
exec 3<&-
trap 'kill -TERM "-$p" 2>/dev/null; (sleep 3; kill -KILL "-$p" 2>/dev/null) &' HUP INT TERM
while :; do
  wait "$p"
  r=$?
  kill -0 "$p" 2>/dev/null || exit "$r"
done"""


def wsl_parts(path: str | os.PathLike[str]) -> tuple[str, str] | None:
    r"""``(distro, linux_path)`` of a WSL path, None for anything else."""
    s = os.fspath(path).replace("/", "\\")
    if s[:8].upper() == "\\\\?\\UNC\\":
        s = "\\\\" + s[8:]
    elif s[:2] != "\\\\" or s[2:4] in ("?\\", ".\\"):
        return None
    parts = s[2:].split("\\")
    if len(parts) < 2 or parts[0].casefold() not in _WSL_HOSTS or not parts[1]:
        return None
    rest = "/".join(p for p in parts[2:] if p)
    return parts[1], posixpath.normpath("/" + rest)


def wsl_unc(distro: str, linux_path: str = "/") -> str:
    r"""``\\wsl.localhost\<distro>\…`` of ``linux_path`` (canonical spelling)."""
    rest = posixpath.normpath("/" + linux_path.replace("\\", "/")).strip("/")
    return f"\\\\{WSL_HOST}\\{distro}\\" + rest.replace("/", "\\")


def is_under(linux_path: str, linux_root: str) -> bool:
    root = posixpath.normpath(linux_root)
    return root == "/" or linux_path == root or linux_path.startswith(root.rstrip("/") + "/")


def find_wsl_exe() -> str:
    system_root = os.environ.get("SYSTEMROOT") or r"C:\Windows"
    system = Path(system_root) / "System32" / "wsl.exe"
    if system.is_file():  # never a wsl.exe of the current folder
        return str(system)
    return find_program("wsl.exe") or str(system)


def wsl_argv(
    wsl_exe: str,
    distro: str,
    linux_cwd: str,
    tool: str,
    args: Sequence[str],
    *,
    tool_path: Sequence[str] = (),
    python: str = "",
    safe: bool = False,
    uvx: bool = True,
    bin_dirs: Sequence[str] = (),
    env: Sequence[str] = ("PYTHONIOENCODING=utf-8", "PYTHONSAFEPATH=1"),
) -> list[str]:
    """The Windows argv that runs ``tool args`` inside ``distro`` (module docstring).
    ``uvx`` False: not a Python tool, ``uvx`` is never tried; ``bin_dirs``: folders of the
    project that hold its own copy of the tool (relative, ``/`` separators)."""
    options = [*(() if uvx else ("U3K_UVX=0",))]
    dirs = [d.replace("\\", "/").strip("/") for d in bin_dirs if d and ":" not in d]
    if dirs:
        options.append("U3K_BIN_DIRS=" + ":".join(dirs))
    env = (*env, *options)
    return [
        wsl_exe,
        "-d",
        distro,
        "--cd",
        "/",
        "--exec",
        "env",
        *env,
        "sh",
        "-c",
        SCRIPT,
        "u3k",
        linux_cwd,
        tool,
        python,
        "1" if safe else "0",
        str(len(tool_path)),
        *tool_path,
        *args,
    ]


def wsl_display(distro: str, linux_cwd: str, argv: Sequence[str]) -> str:
    """A readable command line for the log (what a user would type)."""
    return shlex.join(("wsl.exe", "-d", distro, "--cd", linux_cwd, *argv))


def is_service_error(returncode: int | None) -> bool:
    """``wsl.exe`` itself failed (the tool did not start)."""
    return returncode is not None and returncode in (WSL_SERVICE_ERROR, -1)
