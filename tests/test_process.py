from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from shared.formatkit import process
from tests.conftest import fake_tool


def _alive(pid: int) -> bool:
    if os.name == "nt":
        out = subprocess.run(
            ["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True, check=False
        ).stdout
        return str(pid) in out
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def test_runs_with_stdin_and_collects_output() -> None:
    r = asyncio.run(process.run(fake_tool("format"), stdin=b"a=b\n", timeout=30))
    assert (r.returncode, r.stdout, r.timed_out) == (0, b"a = b\n", False)


def test_exit_code_and_stderr() -> None:
    r = asyncio.run(process.run(fake_tool("fail"), stdin=b"", timeout=30))
    assert r.returncode == 2
    assert b"boom" in r.stderr


def test_missing_program_raises_oserror(tmp_path: Path) -> None:
    with pytest.raises(OSError):
        asyncio.run(process.run([str(tmp_path / "no-such-tool")], stdin=b"", timeout=5))


def test_timeout_kills_the_whole_tree(tmp_path: Path) -> None:
    pid_file = tmp_path / "child.pid"
    env = {**os.environ, "FAKE_PID_FILE": str(pid_file)}
    started = time.monotonic()

    async def go() -> process.ProcessResult:
        return await process.run(fake_tool("sleep"), stdin=b"x", env=env, timeout=2.0)

    r = asyncio.run(go())
    assert r.timed_out
    assert time.monotonic() - started < 20
    child = int(pid_file.read_text(encoding="utf-8"))
    deadline = time.monotonic() + 10
    while _alive(child) and time.monotonic() < deadline:
        time.sleep(0.2)
    assert not _alive(child), "the tool's child process survived the timeout"


def test_cancellation_kills_the_process(tmp_path: Path) -> None:
    pid_file = tmp_path / "child.pid"
    env = {**os.environ, "FAKE_PID_FILE": str(pid_file)}

    async def go() -> None:
        task = asyncio.create_task(process.run(fake_tool("sleep"), stdin=b"", env=env, timeout=60))
        for _ in range(200):
            if pid_file.exists() and pid_file.read_text(encoding="utf-8"):
                break
            await asyncio.sleep(0.05)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(go())
    child = int(pid_file.read_text(encoding="utf-8"))
    deadline = time.monotonic() + 10
    while _alive(child) and time.monotonic() < deadline:
        time.sleep(0.2)
    assert not _alive(child)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows creation flags")
def test_no_console_window_flag() -> None:
    assert process._creation_kwargs() == {"creationflags": subprocess.CREATE_NO_WINDOW}


def test_output_over_the_cap_stops_the_tool() -> None:
    """A tool that keeps writing is killed; nothing of its output is kept."""
    started = time.monotonic()
    r = asyncio.run(process.run(fake_tool("flood"), stdin=b"x", timeout=60, max_output=1_000_000))
    assert r.too_large and not r.timed_out
    assert (r.stdout, r.stderr) == (b"", b"")
    assert time.monotonic() - started < 30


def test_large_input_and_output_below_the_cap() -> None:
    data = b"line of text\n" * 200_000  # 2.6 MB each way: no deadlock on full pipes
    r = asyncio.run(process.run(fake_tool("echo"), stdin=data, timeout=60))
    assert (r.returncode, r.too_large) == (0, False)
    assert r.stdout == data
