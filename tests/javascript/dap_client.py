"""A small DAP client for the tests: starts the pack's adapter process (``node_bridge.py``)
the way the editor does and talks to it over stdin / stdout. Every wait is bounded."""

from __future__ import annotations

import contextlib
import json
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

BRIDGE = Path(__file__).resolve().parents[2] / "javascript" / "node_bridge.py"
WAIT = 12.0


class DapError(AssertionError):
    pass


class DapClient:
    def __init__(self, env: dict[str, str] | None = None) -> None:
        self.proc = subprocess.Popen(
            [sys.executable, str(BRIDGE)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
            creationflags=0x08000000 if sys.platform == "win32" else 0,
        )
        self.messages: queue.Queue[dict[str, Any] | None] = queue.Queue()
        self.events: list[dict[str, Any]] = []
        self.stderr = b""
        self._seq = 0
        threading.Thread(target=self._read, daemon=True).start()
        threading.Thread(target=self._read_err, daemon=True).start()

    def _read_err(self) -> None:
        assert self.proc.stderr is not None
        self.stderr = self.proc.stderr.read()

    def _read(self) -> None:
        assert self.proc.stdout is not None
        buf = b""
        try:
            while True:
                chunk = self.proc.stdout.read1(65536)  # type: ignore[attr-defined]
                if not chunk:
                    break
                buf += chunk
                while True:
                    end = buf.find(b"\r\n\r\n")
                    if end < 0:
                        break
                    length = int(buf[:end].split(b":")[1])
                    if len(buf) < end + 4 + length:
                        break
                    self.messages.put(json.loads(buf[end + 4 : end + 4 + length]))
                    buf = buf[end + 4 + length :]
        finally:
            self.messages.put(None)

    def send(self, command: str, **arguments: Any) -> int:
        self._seq += 1
        body = json.dumps(
            {"seq": self._seq, "type": "request", "command": command, "arguments": arguments}
        ).encode()
        assert self.proc.stdin is not None
        self.proc.stdin.write(b"Content-Length: %d\r\n\r\n%s" % (len(body), body))
        self.proc.stdin.flush()
        return self._seq

    def _next(self, deadline: float) -> dict[str, Any]:
        left = max(deadline - time.monotonic(), 0.01)
        try:
            msg = self.messages.get(timeout=left)
        except queue.Empty:
            raise DapError(f"nothing arrived in time; events so far: {self._names()}") from None
        if msg is None:
            raise DapError(f"the adapter ended; stderr: {self.stderr.decode(errors='replace')}")
        return msg

    def _names(self) -> list[str]:
        return [e["event"] for e in self.events]

    def request(self, command: str, *, ok: bool = True, **arguments: Any) -> dict[str, Any]:
        """Send and wait for the response (events met on the way are kept)."""
        seq = self.send(command, **arguments)
        deadline = time.monotonic() + WAIT
        while True:
            msg = self._next(deadline)
            if msg.get("type") == "event":
                self.events.append(msg)
            elif msg.get("request_seq") == seq:
                if msg["success"] != ok:
                    raise DapError(f"{command}: {msg}")
                return msg.get("body") or {} if ok else msg

    def event(self, name: str, *, timeout: float = WAIT, **match: Any) -> dict[str, Any]:
        """The next event ``name`` whose body has the ``match`` items (earlier ones are used
        up)."""
        deadline = time.monotonic() + timeout
        while True:
            for i, ev in enumerate(self.events):
                body = ev.get("body", {})
                if ev["event"] == name and all(body.get(k) == v for k, v in match.items()):
                    del self.events[i]
                    return body
            msg = self._next(deadline)
            if msg.get("type") == "event":
                self.events.append(msg)

    def pump(self, seconds: float) -> None:
        """Read what arrives for up to ``seconds`` into the event list (nothing is used up)."""
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            try:
                msg = self.messages.get(timeout=max(deadline - time.monotonic(), 0.01))
            except queue.Empty:
                return
            if msg is None:
                self.messages.put(None)
                return
            if msg.get("type") == "event":
                self.events.append(msg)

    def output(self) -> str:
        """All ``output`` events seen so far, joined (and kept)."""
        return "".join(e["body"].get("output", "") for e in self.events if e["event"] == "output")

    def has_event(self, name: str) -> bool:
        return name in self._names()

    def close(self) -> None:
        """End the adapter: ``disconnect``, then make sure the process is gone."""
        try:
            if self.proc.poll() is None:
                with contextlib.suppress(DapError, OSError):
                    self.request("disconnect")
        finally:
            try:
                assert self.proc.stdin is not None
                self.proc.stdin.close()
            except OSError:
                pass
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(timeout=10)
