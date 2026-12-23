"""The editor's side of the bridge: requests on stdin, responses and events on stdout (DAP:
``Content-Length`` framed JSON).

A bridge subclasses :class:`DapServer` and defines ``async def on_<command>(self, args)`` for
each request it supports: the returned dict is the response body, a :class:`DapFailure` (or any
other exception) a failed response with its text. Requests are handled one after the other, in
the order they arrive; a handler that must not hold up the next request starts a task with
:meth:`DapServer.spawn`.

stdout belongs to the protocol: nothing else is ever printed to it. stdin is read by a thread
(pipes cannot be awaited on Windows) that hands the messages to the event loop.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import queue
import sys
import threading
import time
from collections.abc import Coroutine
from typing import Any, BinaryIO, NoReturn

log = logging.getLogger(__name__)

#: the editor never sends a request this large
MAX_MESSAGE_BYTES = 64 * 1024 * 1024


#: messages waiting for the writer thread; further program output is dropped beyond this
MAX_QUEUED = 20000

#: requests answered at once, beside the one being handled (a pause must reach Node while an
#: evaluate that never ends is still being waited for)
PRIORITY = frozenset({"disconnect", "terminate", "pause"})


class DapFailure(Exception):
    """A request cannot be done; the text is shown to the user."""


def encode(message: dict[str, Any]) -> bytes:
    body = json.dumps(message, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return b"Content-Length: %d\r\n\r\n%s" % (len(body), body)


class FrameParser:
    """``Content-Length`` framed JSON objects out of a byte stream (messages that are not
    JSON objects are skipped; a header without a usable length raises ``ValueError``)."""

    def __init__(self) -> None:
        self._buf = bytearray()

    def feed(self, data: bytes) -> list[dict[str, Any]]:
        self._buf += data
        out: list[dict[str, Any]] = []
        while True:
            end = self._buf.find(b"\r\n\r\n")
            if end < 0:
                if len(self._buf) > 8192:
                    raise ValueError("no header end in the stream")
                return out
            length = -1
            for line in bytes(self._buf[:end]).split(b"\r\n"):
                name, _, value = line.partition(b":")
                if name.strip().lower() == b"content-length":
                    with contextlib.suppress(ValueError):
                        length = int(value)
            if not 0 <= length <= MAX_MESSAGE_BYTES:
                raise ValueError("a message without a usable Content-Length")
            start = end + 4
            if len(self._buf) < start + length:
                return out
            body = bytes(self._buf[start : start + length])
            del self._buf[: start + length]
            try:
                message = json.loads(body.decode("utf-8"))
            except ValueError:
                continue
            if isinstance(message, dict):
                out.append(message)


class DapServer:
    def __init__(self, stdin: BinaryIO | None = None, stdout: BinaryIO | None = None) -> None:
        self._in = stdin if stdin is not None else sys.stdin.buffer
        self._out = stdout if stdout is not None else sys.stdout.buffer
        self._seq = 0
        self._outq: queue.Queue[bytes] = queue.Queue()
        self._writer: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
        self._tasks: set[asyncio.Task[Any]] = set()
        self._done = asyncio.Event()
        self.exit_code = 0

    # -- sending ------------------------------------------------------------------------
    def _send(self, message: dict[str, Any]) -> None:
        """Queue a message for the writer thread: a full pipe (an editor that does not read)
        must not stall the event loop."""
        self._seq += 1
        data = encode({"seq": self._seq, **message})
        if self._writer is None:
            self._loop = asyncio.get_running_loop()
            self._writer = threading.Thread(target=self._write_loop, daemon=True)
            self._writer.start()
        self._outq.put(data)

    def _write_loop(self) -> None:
        while True:
            data = self._outq.get()
            try:
                self._out.write(data)
                self._out.flush()
            except (OSError, ValueError):  # the editor is gone
                self._outq.task_done()
                if self._loop is not None:
                    with contextlib.suppress(RuntimeError):
                        self._loop.call_soon_threadsafe(self._done.set)
                while True:  # drop the rest, so that nobody waits for it
                    self._outq.get()
                    self._outq.task_done()
            self._outq.task_done()

    def drain(self, seconds: float = 2.0) -> None:
        """Wait (bounded) until what was queued is written."""
        deadline = time.monotonic() + seconds
        while self._outq.unfinished_tasks and time.monotonic() < deadline:
            time.sleep(0.01)

    def event(self, name: str, body: dict[str, Any] | None = None) -> None:
        self._send({"type": "event", "event": name, "body": body or {}})

    def output(self, text: str, category: str = "console") -> None:
        if text and self._outq.qsize() < MAX_QUEUED:
            self.event("output", {"category": category, "output": text})

    def spawn(self, coro: Coroutine[Any, Any, Any]) -> asyncio.Task[Any]:
        """Run ``coro`` beside the request loop; a failure is logged, not lost."""
        task = asyncio.ensure_future(coro)
        self._tasks.add(task)
        task.add_done_callback(self._task_done)
        return task

    def _task_done(self, task: asyncio.Task[Any]) -> None:
        self._tasks.discard(task)
        if not task.cancelled() and task.exception() is not None:
            log.error("bridge task failed", exc_info=task.exception())

    def finish(self, exit_code: int = 0) -> None:
        """End :meth:`run` once the requests already read are answered."""
        self.exit_code = exit_code
        self._done.set()

    # -- receiving ----------------------------------------------------------------------
    def _read_stdin(self, loop: asyncio.AbstractEventLoop) -> None:
        parser = FrameParser()
        read = getattr(self._in, "read1", self._in.read)
        try:
            while True:
                data = read(65536)
                if not data:
                    break
                for msg in parser.feed(data):
                    loop.call_soon_threadsafe(self._enqueue, msg)
        except (OSError, ValueError):
            pass
        finally:
            with contextlib.suppress(RuntimeError):  # the loop is closed already
                loop.call_soon_threadsafe(self._queue.put_nowait, None)

    def _enqueue(self, msg: dict[str, Any]) -> None:
        if msg.get("type") == "request" and msg.get("command") in PRIORITY:
            # ending the session must not wait for a request that is still being handled
            self.spawn(self._handle(msg))
        else:
            self._queue.put_nowait(msg)

    async def _handle(self, msg: dict[str, Any]) -> None:
        if msg.get("type") != "request":
            return
        command = str(msg.get("command", ""))
        base = {"type": "response", "request_seq": msg.get("seq"), "command": command}
        handler = getattr(self, f"on_{command}", None)
        if handler is None:
            self._send({**base, "success": False, "message": f"{command} is not supported"})
            return
        args = msg.get("arguments")
        try:
            body = await handler(args if isinstance(args, dict) else {})
        except DapFailure as e:
            self._send({**base, "success": False, "message": str(e)})
        except Exception as e:
            log.exception("request %s failed", command)
            self._send({**base, "success": False, "message": f"{type(e).__name__}: {e}"})
        else:
            self._send({**base, "success": True, "body": body or {}})
            after = getattr(self, f"after_{command}", None)
            if after is not None:
                after()

    async def _serve(self) -> None:
        while True:
            msg = await self._queue.get()
            if msg is None:  # stdin closed: the editor is gone
                self._done.set()
                return
            await self._handle(msg)

    async def close(self) -> None:
        """Release what the bridge holds (processes, sockets); called once at the end."""

    async def run(self) -> int:
        loop = asyncio.get_running_loop()
        threading.Thread(target=self._read_stdin, args=(loop,), daemon=True).start()
        serve = asyncio.ensure_future(self._serve())
        await self._done.wait()
        serve.cancel()
        try:
            await self.close()
        finally:
            for task in list(self._tasks):
                task.cancel()
        return self.exit_code


def main(server_type: type[DapServer]) -> NoReturn:
    """Run a bridge until the editor disconnects or closes the pipe."""
    logging.basicConfig(level=logging.WARNING, stream=sys.stderr)

    async def run() -> None:
        server = server_type()
        code = await server.run()
        server.drain()
        # leave at once: the stdin thread may sit in a read the interpreter cannot interrupt,
        # and waiting for the tasks that are being cancelled could take long
        with contextlib.suppress(OSError, ValueError):
            sys.stdout.flush()
        os._exit(code)

    asyncio.run(run())
    os._exit(0)
