"""Run a program to completion on the editor's asyncio loop: stdin in, stdout / stderr out,
a timeout, and the whole process tree killed on timeout or cancellation. The output is
read up to a cap (:data:`MAX_OUTPUT_BYTES` for stdout and stderr together): a tool that
keeps writing is killed instead of filling the editor's memory.

* Windows: ``CREATE_NO_WINDOW`` (a GUI app must not flash console windows); the tree is
  killed with ``taskkill /F /T`` (``uvx`` and ``wsl.exe`` start child processes that would
  outlive their parent).
* POSIX: the child gets its own session, the tree is killed with ``killpg``.

Needs a loop that supports subprocesses — the editor's (the default Proactor loop on
Windows) and ``asyncio.run`` do.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import signal
import subprocess
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

_PIPE = asyncio.subprocess.PIPE
_NULL = asyncio.subprocess.DEVNULL


#: stdout + stderr taken from one run (a formatted file is far smaller)
MAX_OUTPUT_BYTES = 64 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class ProcessResult:
    returncode: int | None
    stdout: bytes
    stderr: bytes
    timed_out: bool = False
    too_large: bool = False  # wrote more than the cap: killed, the output dropped


class _TooLarge(Exception):
    pass


def _creation_kwargs() -> dict[str, object]:
    if sys.platform == "win32":
        return {"creationflags": subprocess.CREATE_NO_WINDOW}
    return {"start_new_session": True}


async def run(
    argv: Sequence[str],
    *,
    stdin: bytes,
    cwd: str | None = None,
    env: Mapping[str, str] | None = None,
    timeout: float = 5.0,
    max_output: int = MAX_OUTPUT_BYTES,
) -> ProcessResult:
    """Run ``argv`` with ``stdin``; on timeout the tree is killed and the result has
    ``timed_out``; after more than ``max_output`` bytes of output it is killed too and
    the result has ``too_large``. Raises ``OSError`` when the program cannot be started
    at all."""
    proc = await asyncio.create_subprocess_exec(
        *argv,
        stdin=_PIPE,
        stdout=_PIPE,
        stderr=_PIPE,
        cwd=cwd,
        env=dict(env) if env is not None else None,
        **_creation_kwargs(),  # pyright: ignore[reportArgumentType]
    )
    try:
        out, err = await asyncio.wait_for(_communicate(proc, stdin, max_output), timeout)
    except TimeoutError:
        await kill_tree(proc)
        return ProcessResult(proc.returncode, b"", b"", timed_out=True)
    except _TooLarge:
        await kill_tree(proc)
        return ProcessResult(proc.returncode, b"", b"", too_large=True)
    except BaseException:  # cancelled (the buffer changed, the plugin stopped …)
        await asyncio.shield(kill_tree(proc))
        raise
    return ProcessResult(proc.returncode, out, err)


async def _communicate(
    proc: asyncio.subprocess.Process, stdin: bytes, max_output: int
) -> tuple[bytes, bytes]:
    """``proc.communicate(stdin)`` that stops reading — :class:`_TooLarge` — once stdout
    and stderr together pass ``max_output`` bytes."""
    assert proc.stdin is not None and proc.stdout is not None and proc.stderr is not None
    total = 0

    async def feed() -> None:
        assert proc.stdin is not None
        with contextlib.suppress(BrokenPipeError, ConnectionResetError):
            proc.stdin.write(stdin)
            await proc.stdin.drain()
        with contextlib.suppress(BrokenPipeError, ConnectionResetError, OSError):
            proc.stdin.close()

    async def read(stream: asyncio.StreamReader) -> bytes:
        nonlocal total
        chunks: list[bytes] = []
        while chunk := await stream.read(65536):
            total += len(chunk)
            if total > max_output:
                raise _TooLarge
            chunks.append(chunk)
        return b"".join(chunks)

    tasks = [
        asyncio.ensure_future(feed()),
        asyncio.ensure_future(read(proc.stdout)),
        asyncio.ensure_future(read(proc.stderr)),
    ]
    try:
        _, out, err = await asyncio.gather(*tasks)
    except BaseException:  # too large, a timeout, cancelled: stop the other readers
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        raise
    await proc.wait()
    assert isinstance(out, bytes) and isinstance(err, bytes)
    return out, err


def _taskkill() -> str:
    """``taskkill`` by its absolute System32 path: a bare name is looked up in the current
    folder first on Windows, and that is the project's."""
    root = os.environ.get("SYSTEMROOT") or os.environ.get("WINDIR") or r"C:\Windows"
    return os.path.join(root, "System32", "taskkill.exe")


async def kill_tree(proc: asyncio.subprocess.Process) -> None:
    """Kill ``proc`` and its descendants and reap it. Never raises."""
    if proc.returncode is None:
        if sys.platform == "win32":
            with contextlib.suppress(OSError, TimeoutError):
                tk = await asyncio.create_subprocess_exec(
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
                await asyncio.wait_for(tk.wait(), 5.0)
        else:
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(proc.pid, signal.SIGKILL)
        if proc.returncode is None:
            with contextlib.suppress(ProcessLookupError, OSError):
                proc.kill()
    # Process.wait() also waits for the pipes to close; a pipe nobody reads any more never
    # sees EOF, so close the transport (dropping unread output) before waiting.
    transport = getattr(proc, "_transport", None)
    if transport is not None:
        with contextlib.suppress(Exception):
            transport.close()
    with contextlib.suppress(Exception):
        await asyncio.wait_for(proc.wait(), 5.0)
