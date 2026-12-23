"""Starting and ending Node for the bridge: no console window on Windows, the whole process
tree ended with the session, and only what the session started.

* Windows: the bridge puts **itself** into a job object that kills its members when the last
  handle closes (``KILL_ON_JOB_CLOSE``), so Node and whatever Node started die with the bridge
  even if the editor ends the bridge without letting it clean up. The job holds nothing else.
* POSIX: Node gets its own session; ending it is a signal to its process group.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import signal
import sys
from collections.abc import Mapping, Sequence

WINDOWS = sys.platform == "win32"
CREATE_NO_WINDOW = 0x08000000

_job_handle: int | None = None


def taskkill_path() -> str:
    """The absolute path of ``taskkill.exe`` in the Windows system directory (asked from
    Windows, not read from an environment variable a project could set): started by a bare name
    it would be searched in the current folder first, which is the project."""
    import ctypes

    buf = ctypes.create_unicode_buffer(260)
    ctypes.windll.kernel32.GetSystemDirectoryW(buf, 260)  # type: ignore[attr-defined]
    return os.path.join(buf.value or r"C:\Windows\System32", "taskkill.exe")


def kill_with_bridge() -> bool:
    """Windows: make the bridge's own death take its descendants with it. True when it
    worked (it needs Windows 8 or newer for nested jobs); False elsewhere or on failure."""
    global _job_handle
    if not WINDOWS:
        return False
    if _job_handle is not None:
        return True
    import ctypes
    from ctypes import wintypes

    class Basic(ctypes.Structure):
        _fields_ = (
            ("PerProcessUserTimeLimit", ctypes.c_int64),
            ("PerJobUserTimeLimit", ctypes.c_int64),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        )

    class IoCounters(ctypes.Structure):
        _fields_ = tuple((n, ctypes.c_uint64) for n in ("r", "w", "o", "rb", "wb", "ob"))

    class Extended(ctypes.Structure):
        _fields_ = (
            ("BasicLimitInformation", Basic),
            ("IoInfo", IoCounters),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        )

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateJobObjectW.restype = wintypes.HANDLE
    k32.CreateJobObjectW.argtypes = (wintypes.LPVOID, wintypes.LPCWSTR)
    k32.SetInformationJobObject.argtypes = (
        wintypes.HANDLE,
        ctypes.c_int,
        wintypes.LPVOID,
        wintypes.DWORD,
    )
    k32.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
    k32.GetCurrentProcess.restype = wintypes.HANDLE
    job = k32.CreateJobObjectW(None, None)
    if not job:
        return False
    info = Extended()
    info.BasicLimitInformation.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    ok = k32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info))
    if not ok or not k32.AssignProcessToJobObject(job, k32.GetCurrentProcess()):
        k32.CloseHandle(job)
        return False
    _job_handle = job  # never closed: it closes when the bridge ends
    return True


async def spawn(
    argv: Sequence[str],
    cwd: str | None,
    env: Mapping[str, str],
    *,
    stdout: int = asyncio.subprocess.PIPE,
    stderr: int = asyncio.subprocess.PIPE,
) -> asyncio.subprocess.Process:
    """Start ``argv`` without a window and without a console input. ``OSError`` when it
    cannot be started."""
    kwargs: dict[str, object] = {}
    if WINDOWS:
        kwargs["creationflags"] = CREATE_NO_WINDOW
    else:
        kwargs["start_new_session"] = True
    return await asyncio.create_subprocess_exec(
        *argv,
        cwd=cwd or None,
        env=dict(env),
        stdin=asyncio.subprocess.DEVNULL,
        stdout=stdout,
        stderr=stderr,
        **kwargs,  # type: ignore[arg-type]
    )


async def kill_tree(process: asyncio.subprocess.Process) -> None:
    """End ``process`` and its children, and wait for it (bounded)."""
    if process.returncode is not None:
        return
    if WINDOWS:
        with contextlib.suppress(OSError):
            killer = await asyncio.create_subprocess_exec(
                taskkill_path(),
                "/PID",
                str(process.pid),
                "/T",
                "/F",
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
                creationflags=CREATE_NO_WINDOW,
            )
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(killer.wait(), 5)
    else:
        with contextlib.suppress(OSError):
            os.killpg(process.pid, signal.SIGKILL)
    with contextlib.suppress(ProcessLookupError):
        process.kill()
    with contextlib.suppress(TimeoutError):
        await asyncio.wait_for(process.wait(), 5)


async def run_quietly(
    argv: Sequence[str], env: Mapping[str, str], seconds: float
) -> tuple[int, str]:
    """``(exit code, stdout)`` of a short program, ended when it takes longer than ``seconds``
    (exit code -1) or when the caller is cancelled. ``OSError`` when it cannot be started."""
    proc = await spawn(
        argv, None, env, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL
    )
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), seconds)
    except TimeoutError:
        await kill_tree(proc)
        return -1, ""
    except BaseException:
        with contextlib.suppress(ProcessLookupError):
            proc.kill()  # at once: this may be a cancellation, there is no time to wait
        raise
    return proc.returncode or 0, out.decode("utf-8", "replace")
