"""A fake Xdebug for the tests: connects to the adapter's port, sends ``<init>`` and answers
DBGp commands from a table, the way a PHP script would. Commands that the test answers itself
(``run``, the steps) are only recorded: the test calls :meth:`FakeXdebug.respond` when the
"script" is supposed to stop. Every wait is bounded."""

from __future__ import annotations

import base64
import contextlib
import queue
import re
import socket
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from xml.sax.saxutils import escape, quoteattr

NS = 'xmlns="urn:debugger_protocol_v1" xmlns:xdebug="https://xdebug.org/dbgp/xdebug"'
WAIT = 10.0
_TOKEN = re.compile(r'"((?:[^"\\]|\\.)*)"|(\S+)')


@dataclass
class Command:
    name: str
    tid: int
    args: dict[str, str] = field(default_factory=dict)
    data: str = ""


def parse_command(raw: bytes) -> Command:
    text = raw.decode("utf-8")
    data = ""
    if " -- " in text:
        text, _, encoded = text.partition(" -- ")
        data = base64.b64decode(encoded).decode("utf-8")
    tokens = [
        m.group(1).replace('\\"', '"').replace("\\\\", "\\")
        if m.group(1) is not None
        else m.group(2)
        for m in _TOKEN.finditer(text)
    ]
    cmd = Command(tokens[0], 0, data=data)
    i = 1
    while i < len(tokens):
        flag = tokens[i]
        if flag.startswith("-") and i + 1 < len(tokens):
            if flag == "-i":
                cmd.tid = int(tokens[i + 1])
            else:
                cmd.args[flag[1:]] = tokens[i + 1]
            i += 2
        else:
            i += 1
    return cmd


def packet(xml: str) -> bytes:
    body = xml.encode("utf-8")
    return str(len(body)).encode() + b"\0" + body + b"\0"


def init_packet(fileuri: str) -> bytes:
    return packet(
        f'<?xml version="1.0" encoding="iso-8859-1"?>\n<init {NS} fileuri={quoteattr(fileuri)} '
        'language="PHP" protocol_version="1.0" appid="1" idekey="u3k"/>'
    )


def b64(text: str) -> str:
    return base64.b64encode(text.encode("utf-8")).decode("ascii")


def prop(name: str, kind: str, value: str = "", **attrs: object) -> str:
    """A ``<property>`` the way Xdebug writes it (string values base64 encoded)."""
    extra = "".join(f" {k}={quoteattr(str(v))}" for k, v in attrs.items())
    encoded = ' encoding="base64"' if value or kind == "string" else ""
    body = b64(value) if encoded else ""
    return (
        f"<property name={quoteattr(name)} fullname={quoteattr(name)} type={quoteattr(kind)}"
        f"{extra}{encoded}>{escape(body)}</property>"
    )


class FakeXdebug:
    def __init__(self, port: int, fileuri: str, *, host: str = "127.0.0.1", init: bool = True):
        self.sock = socket.create_connection((host, port), timeout=WAIT)
        self.commands: queue.Queue[Command | None] = queue.Queue()
        self.seen: list[Command] = []
        self.handlers: dict[str, Callable[[Command], str | None]] = {
            "feature_set": lambda c: "",
            "breakpoint_set": lambda c: f'id="{9000 + c.tid}"',
            "breakpoint_remove": lambda c: "",
        }
        self.closed = threading.Event()
        threading.Thread(target=self._read, daemon=True).start()
        if init:
            self.send_raw(init_packet(fileuri))

    # -- what the adapter sends -----------------------------------------------------
    def _read(self) -> None:
        buf = b""
        try:
            while True:
                chunk = self.sock.recv(65536)
                if not chunk:
                    break
                buf += chunk
                while b"\0" in buf:
                    raw, _, buf = buf.partition(b"\0")
                    cmd = parse_command(raw)
                    self.seen.append(cmd)
                    self.commands.put(cmd)
                    handler = self.handlers.get(cmd.name)
                    if handler is not None:
                        inner = handler(cmd)
                        if inner is not None:
                            self.respond(cmd, inner)
        except OSError:
            pass
        finally:
            self.closed.set()
            self.commands.put(None)

    def next_command(self, name: str | None = None) -> Command:
        """The next command (of that name: others are skipped)."""
        while True:
            try:
                cmd = self.commands.get(timeout=WAIT)
            except queue.Empty:
                raise AssertionError(
                    f"no {name or 'command'} arrived; seen {self._names()}"
                ) from None
            if cmd is None:
                raise AssertionError(f"the adapter closed the connection; seen {self._names()}")
            if name is None or cmd.name == name:
                return cmd

    def _names(self) -> list[str]:
        return [c.name for c in self.seen]

    # -- what the "script" sends ----------------------------------------------------
    def send_raw(self, data: bytes) -> None:
        self.sock.sendall(data)

    def respond(self, cmd: Command, inner: str = "", **attrs: str) -> None:
        """A ``<response>`` to ``cmd``: ``attrs`` on the element, ``inner`` between the tags
        (when ``inner`` starts with ``id=`` it is attributes: a shortcut for breakpoint ids)."""
        extra = "".join(f" {k}={quoteattr(v)}" for k, v in attrs.items())
        if inner.startswith("id="):
            extra += " " + inner
            inner = ""
        self.send_raw(
            packet(
                f'<?xml version="1.0"?>\n<response {NS} command={quoteattr(cmd.name)} '
                f'transaction_id="{cmd.tid}"{extra}>{inner}</response>'
            )
        )

    def stop_at(self, cmd: Command, uri: str, line: int, **attrs: str) -> None:
        """The answer to a ``run`` / step command: the script stopped at ``uri``:``line``."""
        message = f'<xdebug:message filename={quoteattr(uri)} lineno="{line}"/>'
        self.respond(cmd, message, status="break", reason="ok", **attrs)

    def end(self, cmd: Command) -> None:
        self.respond(cmd, "", status="stopping", reason="ok")

    def close(self) -> None:
        with contextlib.suppress(OSError):
            self.sock.close()
