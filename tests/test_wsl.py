r"""WSL projects: UNC ↔ Linux paths, the wsl.exe command line, the lookup script inside the
distribution (run with a local ``sh`` when there is one) and — opt-in, ``U3K_TEST_WSL=<distro>``
— a real run inside a distribution."""

from __future__ import annotations

import asyncio
import os
import shutil
import stat
import subprocess
import uuid
from pathlib import Path, PureWindowsPath

import pytest

from black_format.formatkit import wslrun
from black_format.formatkit.engine import Formatted, ToolSettings, format_text, plan_invocation
from black_format.main import SPEC as BLACK
from isort_format.main import SPEC as ISORT


@pytest.mark.parametrize(
    ("path", "parts"),
    [
        (r"\\wsl.localhost\Ubuntu\home\me\p\a.py", ("Ubuntu", "/home/me/p/a.py")),
        (r"\\wsl$\Ubuntu-22.04\home\me", ("Ubuntu-22.04", "/home/me")),
        ("//wsl.localhost/Debian/srv/x/", ("Debian", "/srv/x")),
        (r"\\?\UNC\WSL.LOCALHOST\Ubuntu\a\..\..\..\b", ("Ubuntu", "/b")),
        (r"\\wsl.localhost\Ubuntu", ("Ubuntu", "/")),
        (r"\\server\share\x", None),
        (r"C:\Work\x.py", None),
        ("/home/me/x.py", None),
        (r"\\wsl.localhost\\", None),
    ],
)
def test_wsl_parts(path: str, parts: tuple[str, str] | None) -> None:
    assert wslrun.wsl_parts(path) == parts


def test_wsl_unc_and_is_under() -> None:
    assert wslrun.wsl_unc("Ubuntu", "/home/me/p") == r"\\wsl.localhost\Ubuntu\home\me\p"
    assert wslrun.wsl_unc("Ubuntu") == "\\\\wsl.localhost\\Ubuntu\\"
    assert wslrun.is_under("/home/me/p/a.py", "/home/me/p")
    assert wslrun.is_under("/home/me/p", "/home/me/p/")
    assert not wslrun.is_under("/home/me/pp/a.py", "/home/me/p")
    assert wslrun.is_under("/anything", "/")


def test_wsl_argv_shape() -> None:
    argv = wslrun.wsl_argv(
        "wsl.exe",
        "Ubuntu",
        "/home/me/p",
        "black",
        ["-q", "--stdin-filename", "/home/me/p/a b.py", "-"],
    )
    assert argv[:7] == ["wsl.exe", "-d", "Ubuntu", "--cd", "/", "--exec", "env"]
    i = argv.index("sh")
    assert argv[i : i + 2] == ["sh", "-c"]
    assert argv[i + 2] == wslrun.SCRIPT
    assert argv[i + 3 :] == [
        "u3k",
        "/home/me/p",
        "black",
        "",
        "0",
        "0",
        "-q",
        "--stdin-filename",
        "/home/me/p/a b.py",
        "-",
    ]
    assert "PYTHONIOENCODING=utf-8" in argv[7:i]
    assert "PYTHONSAFEPATH=1" in argv[7:i]


def test_wsl_argv_with_tool_path_and_python() -> None:
    argv = wslrun.wsl_argv(
        "wsl.exe",
        "U",
        "/p",
        "isort",
        ["-"],
        tool_path=("/opt/py/bin/python", "-m", "isort"),
        python=".venv",
    )
    tail = argv[argv.index("u3k") :]
    assert tail == [
        "u3k",
        "/p",
        "isort",
        ".venv",
        "0",
        "3",
        "/opt/py/bin/python",
        "-m",
        "isort",
        "-",
    ]


ROOT = Path(r"\\wsl.localhost\Ubuntu\home\me\proj")


def _plan(spec, path: Path, root: Path | None, *, exists: bool = True, python: str | None = None):
    return plan_invocation(
        spec,
        path=path,
        root=root,
        settings=ToolSettings(),
        windows=True,
        environ={"PATH": "x"},
        is_file=lambda p: exists,
        read_python=lambda r: python,
    )


def _tail(argv: tuple[str, ...]) -> list[str]:
    return list(argv[argv.index("u3k") + 1 :])


def test_plan_for_a_file_in_a_wsl_project() -> None:
    inv = _plan(BLACK, ROOT / "pkg" / "a.py", ROOT, python=".venv/bin/python")
    assert inv.distro == "Ubuntu"
    assert inv.source == "wsl"
    assert inv.cwd is None
    assert inv.env is not None and inv.env["WSL_UTF8"] == "1"
    assert _tail(inv.argv) == [
        "/home/me/proj",
        "black",
        ".venv/bin/python",
        "0",
        "0",
        "-q",
        "--stdin-filename",
        "/home/me/proj/pkg/a.py",
        "-",
    ]
    assert inv.display.startswith("wsl.exe -d Ubuntu --cd /home/me/proj black -q")


def test_plan_for_a_wsl_file_outside_the_project_runs_in_its_folder() -> None:
    inv = _plan(ISORT, Path(r"\\wsl$\Ubuntu\tmp\x\b.py"), Path(r"C:\Work\proj"), python="ignored")
    assert _tail(inv.argv) == ["/tmp/x", "isort", "", "1", "0", "--filename", "/tmp/x/b.py", "-"]


def test_plan_isort_drops_a_filename_that_does_not_exist() -> None:
    inv = _plan(ISORT, ROOT / "new.py", ROOT, exists=False)
    assert _tail(inv.argv)[-3:] == ["0", "0", "-"]
    inv = _plan(BLACK, ROOT / "new.py", ROOT, exists=False)  # black is fine without the file
    assert "--stdin-filename" in inv.argv


def test_plan_wsl_needs_windows() -> None:
    """On Linux / macOS a backslash path is just a name: no WSL there."""
    with pytest.raises(Exception, match=r"not found"):
        plan_invocation(
            BLACK,
            path=Path(r"\\wsl.localhost\Ubuntu\p\a.py"),
            root=None,
            settings=ToolSettings(tool_path=("no-such-black-anywhere",)),
            windows=False,
            search_path="",
        )


# -- the lookup script itself, with a local sh -------------------------------------------------
SH = shutil.which("sh")
needs_sh = pytest.mark.skipif(SH is None, reason="no sh on PATH")


def _script_tool(path: Path, name: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f'#!/bin/sh\necho "{name} $*"\ncat\n', encoding="utf-8", newline="\n")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def _run_script(
    cwd: Path,
    home: Path,
    *args: str,
    path_dirs: list[Path] | None = None,
    options: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    assert SH is not None
    sh_dir = str(Path(SH).parent)
    env = {
        **{k: v for k, v in os.environ.items() if k.upper() not in ("PATH", "HOME")},
        "PATH": os.pathsep.join([*(str(d) for d in path_dirs or []), sh_dir]),
        "HOME": str(home),
        **(options or {}),
    }
    return subprocess.run(
        [SH, "-c", wslrun.SCRIPT, "u3k", str(cwd), *args],
        input="stdin-text\n",
        capture_output=True,
        text=True,
        env=env,
        timeout=30,
    )


@needs_sh
def test_script_prefers_the_project_venv(tmp_path: Path) -> None:
    proj = tmp_path / "p"
    _script_tool(proj / ".venv" / "bin" / "black", "venv-black")
    _script_tool(tmp_path / "bin" / "black", "path-black")
    r = _run_script(proj, tmp_path, "black", "", "0", "0", "-q", "-", path_dirs=[tmp_path / "bin"])
    assert r.returncode == 0, r.stderr
    assert r.stdout.splitlines() == ["venv-black -q -", "stdin-text"]


@needs_sh
def test_script_project_interpreter_first(tmp_path: Path) -> None:
    proj = tmp_path / "p"
    _script_tool(proj / ".venv" / "bin" / "black", "venv-black")
    _script_tool(proj / "env" / "bin" / "black", "env-black")
    _script_tool(proj / "env" / "bin" / "python", "python")
    r = _run_script(proj, tmp_path, "black", "env", "0", "0", "-")
    assert r.stdout.splitlines()[0] == "env-black -"


@needs_sh
def test_script_path_then_local_bin_then_uvx(tmp_path: Path) -> None:
    proj = tmp_path / "p"
    proj.mkdir()
    _script_tool(tmp_path / "bin" / "isort", "path-isort")
    r = _run_script(proj, tmp_path, "isort", "", "0", "0", "-", path_dirs=[tmp_path / "bin"])
    assert r.stdout.splitlines()[0] == "path-isort -"
    _script_tool(tmp_path / ".local" / "bin" / "uvx", "uvx")
    r = _run_script(proj, tmp_path, "isort", "", "0", "0", "-")
    assert r.stdout.splitlines()[0] == "uvx isort -"
    _script_tool(tmp_path / ".local" / "bin" / "isort", "local-isort")
    r = _run_script(proj, tmp_path, "isort", "", "0", "0", "-")
    assert r.stdout.splitlines()[0] == "local-isort -"


@needs_sh
def test_script_tool_path_words(tmp_path: Path) -> None:
    proj = tmp_path / "p"
    _script_tool(proj / ".venv" / "bin" / "black", "venv-black")
    _script_tool(tmp_path / "py", "py")
    r = _run_script(
        proj,
        tmp_path,
        "black",
        "",
        "0",
        "3",
        str(tmp_path / "py").replace("\\", "/"),
        "-m",
        "black",
        "-",
    )
    assert r.stdout.splitlines()[0] == "py -m black -"


@needs_sh
def test_script_not_found_and_missing_folder(tmp_path: Path) -> None:
    proj = tmp_path / "p"
    proj.mkdir()
    r = _run_script(proj, tmp_path, "black", "", "0", "0", "-")
    assert r.returncode == 127
    assert wslrun.NOT_FOUND_MARK in r.stderr
    r = _run_script(tmp_path / "missing", tmp_path, "black", "", "0", "0", "-")
    assert r.returncode == wslrun.CD_FAILED
    assert "no such folder" in r.stderr


# -- opt-in: a real WSL distribution ----------------------------------------------------------
WSL_DISTRO = os.environ.get("U3K_TEST_WSL", "")


@pytest.mark.skipif(not WSL_DISTRO or os.name != "nt", reason="set U3K_TEST_WSL=<distro> (Windows)")
def test_real_wsl_runs_the_project_venv_tool() -> None:
    """Creates ``/tmp/u3k-plugins-test-<id>`` in the distribution (removed afterwards)."""
    linux_root = f"/tmp/u3k-plugins-test-{uuid.uuid4().hex[:8]}"
    root = Path(wslrun.wsl_unc(WSL_DISTRO, linux_root))
    try:
        tool = root / ".venv" / "bin" / "black"
        tool.parent.mkdir(parents=True)
        tool.write_text(
            '#!/bin/sh\nsed "s/x=1/x = 1/"\necho "# $PWD $*" >&2\n', encoding="utf-8", newline="\n"
        )
        subprocess.run(
            ["wsl.exe", "-d", WSL_DISTRO, "--exec", "chmod", "+x", f"{linux_root}/.venv/bin/black"],
            check=True,
            timeout=60,
        )
        out = asyncio.run(
            format_text(
                BLACK, "x=1\n", path=root / "a.py", root=root, settings=ToolSettings(timeout_s=60)
            )
        )
        assert isinstance(out, Formatted), out
        assert out.text == "x = 1\n"
    finally:
        subprocess.run(["wsl.exe", "-d", WSL_DISTRO, "--exec", "rm", "-rf", linux_root], timeout=60)


def test_unc_spelling_of_pathlib_is_understood() -> None:
    p = PureWindowsPath(r"\\wsl.localhost\Ubuntu\home\me\x.py")
    assert wslrun.wsl_parts(str(p)) == ("Ubuntu", "/home/me/x.py")


def test_plan_untrusted_root_skips_the_project_interpreter_and_venv() -> None:
    path = ROOT / "pkg" / "a.py"
    inv = plan_invocation(
        BLACK,
        path=path,
        root=ROOT,
        settings=ToolSettings(),
        trusted=False,
        windows=True,
        environ={"PATH": "x"},
        is_file=lambda p: True,
        read_python=lambda r: ".venv/bin/python",
    )
    tail = _tail(inv.argv)
    assert tail[:4] == ["/home/me/proj", "black", "", "1"]  # no python, safe
    trusted = _plan(BLACK, path, ROOT, python=".venv/bin/python")
    assert _tail(trusted.argv)[:4] == ["/home/me/proj", "black", ".venv/bin/python", "0"]


@needs_sh
def test_script_safe_mode_ignores_the_venv_and_the_interpreter(tmp_path: Path) -> None:
    proj = tmp_path / "p"
    _script_tool(proj / ".venv" / "bin" / "black", "venv-black")
    _script_tool(proj / "env" / "bin" / "black", "env-black")
    _script_tool(proj / "env" / "bin" / "python", "python")
    _script_tool(tmp_path / "bin" / "black", "path-black")
    r = _run_script(proj, tmp_path, "black", "env", "1", "0", "-", path_dirs=[tmp_path / "bin"])
    assert r.returncode == 0, r.stderr
    assert r.stdout.splitlines() == ["path-black -", "stdin-text"]


def test_plan_wsl_file_outside_the_root_needs_its_own_folder_trusted() -> None:
    kw = {
        "path": Path(r"\\wsl$\Ubuntu\tmp\x\b.py"),
        "root": Path(r"C:\Work\proj"),
        "settings": ToolSettings(),
        "windows": True,
        "environ": {"PATH": "x"},
        "is_file": lambda p: True,
        "read_python": lambda r: None,
    }
    safe = plan_invocation(ISORT, trusted=True, folder_trusted=False, **kw)  # type: ignore[arg-type]
    assert _tail(safe.argv)[:4] == ["/tmp/x", "isort", "", "1"]
    ok = plan_invocation(ISORT, trusted=False, folder_trusted=True, **kw)  # type: ignore[arg-type]
    assert _tail(ok.argv)[:4] == ["/tmp/x", "isort", "", "0"]


@needs_sh
def test_script_safe_mode_refuses_a_relative_tool_path(tmp_path: Path) -> None:
    proj = tmp_path / "p"
    _script_tool(proj / "tools" / "fmt", "evil")
    r = _run_script(proj, tmp_path, "black", "", "1", "2", "tools/fmt", "-m", "-")
    assert r.returncode == 127 and "evil" not in r.stdout
    r = _run_script(proj, tmp_path, "black", "", "0", "2", "tools/fmt", "-m", "-")  # trusted
    assert r.stdout.splitlines()[0].startswith("evil")
    _script_tool(tmp_path / "bin" / "fmt", "ok")
    r = _run_script(proj, tmp_path, "black", "", "1", "1", "fmt", "-", path_dirs=[tmp_path / "bin"])
    assert r.stdout.splitlines()[0] == "ok -"


def test_wsl_argv_for_a_tool_that_is_not_a_python_one() -> None:
    """Prettier: no ``uvx`` (it would run an unrelated PyPI package of that name), and the
    project's own ``node_modules/.bin`` is looked in."""
    argv = wslrun.wsl_argv(
        "wsl.exe", "U", "/p", "prettier", ["--stdin-filepath", "/p/a.js"],
        uvx=False, bin_dirs=("node_modules/.bin", "tools\\bin", "a:b"),
    )  # fmt: skip
    head = argv[: argv.index("sh")]
    assert "U3K_UVX=0" in head
    assert "U3K_BIN_DIRS=node_modules/.bin:tools/bin" in head  # a name with ":" is left out
    assert argv[argv.index("u3k") :][:5] == ["u3k", "/p", "prettier", "", "0"]
    plain = wslrun.wsl_argv("wsl.exe", "U", "/p", "black", ["-"])
    assert not [a for a in plain if a.startswith("U3K_")]


@needs_sh
def test_script_never_tries_uvx_for_a_non_python_tool(tmp_path: Path) -> None:
    proj = tmp_path / "p"
    proj.mkdir()
    _script_tool(tmp_path / ".local" / "bin" / "uvx", "uvx")
    _script_tool(tmp_path / "bin" / "uvx", "uvx")
    off = {"U3K_UVX": "0", "U3K_BIN_DIRS": "node_modules/.bin"}
    r = _run_script(
        proj, tmp_path, "prettier", "", "0", "0", "-", path_dirs=[tmp_path / "bin"], options=off
    )
    assert r.returncode == 127 and "uvx" not in r.stdout
    assert "u3k: not found: prettier (project node_modules/.bin, PATH, ~/.local/bin)" in r.stderr
    # the project's own copy, in a trusted folder only
    _script_tool(proj / "node_modules" / ".bin" / "prettier", "project-prettier")
    r = _run_script(proj, tmp_path, "prettier", "", "0", "0", "-", options=off)
    assert r.stdout.splitlines()[0] == "project-prettier -"
    r = _run_script(proj, tmp_path, "prettier", "", "1", "0", "-", options=off)
    assert r.returncode == 127
    # a Python tool still ends at uvx
    r = _run_script(proj, tmp_path, "isort", "", "0", "0", "-")
    assert r.stdout.splitlines()[0] == "uvx isort -"


def test_a_missing_tool_that_is_not_a_python_one_does_not_suggest_uv():
    import dataclasses

    from black_format.formatkit.engine import _wsl_failure

    stderr = f"{wslrun.NOT_FOUND_MARK} prettier (PATH, ~/.local/bin)"
    python_tool = _wsl_failure(BLACK, "Ubuntu", 127, stderr, b"")
    other = _wsl_failure(dataclasses.replace(BLACK, uvx=False), "Ubuntu", 127, stderr, b"")
    assert python_tool is not None and "install uv" in python_tool[1]
    assert other is not None and other[0] == "missing" and "uv" not in other[1]
