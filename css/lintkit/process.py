"""Run a program on the editor's asyncio loop: no window, no input, a time limit, a limit on
what is read from it, and the whole process tree ended when it is over or the caller is
cancelled (Windows: ``taskkill /T`` by its full path; POSIX: its own process group)."""

from __future__ import annotations

import asyncio
import contextlib
import os
import signal
import subprocess
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

WINDOWS = sys.platform == "win32"
_NULL = asyncio.subprocess.DEVNULL
_PIPE = asyncio.subprocess.PIPE


@dataclass(frozen=True, slots=True)
class Output:
    code: int | None  # None: ended by us, see ``problem``
    stdout: str = ""
    stderr: str = ""
    problem: str = ""  # "timeout" / "output" (more than the limit)


def _taskkill() -> str:
    """``taskkill`` by its absolute path: a bare name is looked up in the current folder first
    on Windows, and that is the project's."""
    root = os.environ.get("SYSTEMROOT") or os.environ.get("WINDIR") or r"C:\Windows"
    return os.path.join(root, "System32", "taskkill.exe")


async def kill_tree(proc: asyncio.subprocess.Process) -> None:
    """End ``proc`` and what it started, and wait for it (bounded). Never raises."""
    if proc.returncode is not None:
        return
    if sys.platform == "win32":
        with contextlib.suppress(OSError, TimeoutError):
            killer = await asyncio.create_subprocess_exec(
                _taskkill(),
                "/F",
                "/T",
                "/PID",
                str(proc.pid),
                stdin=_NULL,
                stdout=_NULL,
                stderr=_NULL,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
            await asyncio.wait_for(killer.wait(), 5)
    else:
        with contextlib.suppress(OSError):
            os.killpg(proc.pid, signal.SIGKILL)
    with contextlib.suppress(OSError):
        proc.kill()
    with contextlib.suppress(TimeoutError):
        await asyncio.wait_for(proc.wait(), 5)


async def _read(stream: asyncio.StreamReader | None, limit: int, over: asyncio.Event) -> bytes:
    """Everything up to ``limit`` bytes; more sets ``over``. The rest is read and dropped, so
    the program never blocks on a full pipe."""
    chunks: list[bytes] = []
    size = 0
    while stream is not None:
        chunk = await stream.read(65536)
        if not chunk:
            break
        if size < limit:
            chunks.append(chunk[: limit - size])
        size += len(chunk)
        if size > limit:
            over.set()
    return b"".join(chunks)


async def run(
    argv: Sequence[str], *, cwd: str, env: Mapping[str, str], timeout: float, limit: int
) -> Output:
    """Run ``argv`` to its end. ``OSError`` when it cannot be started."""
    kwargs: dict[str, object] = {}
    if WINDOWS:
        kwargs["creationflags"] = 0x08000000  # CREATE_NO_WINDOW
    else:
        kwargs["start_new_session"] = True
    proc = await asyncio.create_subprocess_exec(
        *argv,
        cwd=cwd,
        env=dict(env),
        stdin=_NULL,
        stdout=_PIPE,
        stderr=_PIPE,
        **kwargs,  # type: ignore[arg-type]
    )
    over = asyncio.Event()
    out_task = asyncio.ensure_future(_read(proc.stdout, limit, over))
    err_task = asyncio.ensure_future(_read(proc.stderr, limit, over))
    watcher = asyncio.ensure_future(over.wait())
    waiter = asyncio.ensure_future(proc.wait())
    problem = ""
    try:
        done, _ = await asyncio.wait(
            {waiter, watcher}, timeout=timeout, return_when=asyncio.FIRST_COMPLETED
        )
        if over.is_set():
            problem = "output"
        elif waiter not in done:
            problem = "timeout"
        if problem:
            await kill_tree(proc)
            return Output(None, problem=problem)
        out, err = await asyncio.wait_for(asyncio.gather(out_task, err_task), 5)
    except TimeoutError:  # it ended, but something it started keeps the pipes open
        return Output(None, problem="timeout")
    except BaseException:  # cancelled: a newer run replaces this one
        await asyncio.shield(kill_tree(proc))
        raise
    finally:
        for task in (out_task, err_task, watcher, waiter):
            task.cancel()
    return Output(proc.returncode, out.decode("utf-8", "replace"), err.decode("utf-8", "replace"))
