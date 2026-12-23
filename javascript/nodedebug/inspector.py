"""Finding the inspector: where it listens and the secret path of its WebSocket.

The address comes from only two places: the line ``Debugger listening on ws://127.0.0.1:PORT/TOKEN``
that the Node *we started* prints on its stderr (the port is random: ``--inspect-brk=127.0.0.1:0``),
or the loopback address the user wrote in an ``attach`` configuration (``/json/list`` of that
address names the token). Whatever else a page of that list says (a host, a port) is not used."""

from __future__ import annotations

import asyncio
import json
import re
from typing import Any

from . import ws

#: the line Node prints; the host is a literal address, the token what the inspector prints
LISTENING = re.compile(
    r"Debugger listening on ws://(127\.0\.0\.1|\[::1\]|localhost):(\d{1,5})/([0-9A-Za-z-]{8,64})\b"
)
TOKEN_PATH = re.compile(r"^/[0-9A-Za-z._~-]{1,128}$")
MAX_LIST_BYTES = 1024 * 1024
HTTP_TIMEOUT = 10.0
DEFAULT_PORT = 9229


def parse_listening(text: str) -> tuple[str, int, str] | None:
    """``(host, port, path)`` of the first inspector line in ``text``."""
    m = LISTENING.search(text)
    if m is None:
        return None
    port = int(m.group(2))
    if not 1 <= port <= 65535:
        return None
    return m.group(1).strip("[]"), port, "/" + m.group(3)


def valid_port(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 65535:
        raise ValueError(f"{value!r} is not a port number")
    return value


async def _read_response(reader: asyncio.StreamReader) -> bytes:
    """The whole answer: up to the end of the headers, then ``Content-Length`` bytes (or, without
    that header, up to the end of the connection); never more than the limit (+ 1 byte)."""
    data = b""
    while b"\r\n\r\n" not in data:
        chunk = await reader.read(65536)
        if not chunk:
            return data
        data += chunk
        if len(data) > MAX_LIST_BYTES:
            return data
    head, _, body = data.partition(b"\r\n\r\n")
    m = re.search(rb"(?im)^content-length:[ \t]*(\d{1,9})[ \t]*$", head)
    want = int(m.group(1)) if m else None
    if want is not None and want > MAX_LIST_BYTES:
        return data
    while len(body) <= MAX_LIST_BYTES and (want is None or len(body) < want):
        chunk = await reader.read(65536)
        if not chunk:
            break
        body += chunk
    return head + b"\r\n\r\n" + body


async def http_get_json(host: str, port: int, path: str) -> Any:
    """A tiny HTTP GET of the inspector's ``/json/list``: no proxy, no redirects, the answer
    limited to :data:`MAX_LIST_BYTES`."""
    address = ws.check_loopback(host)
    reader, writer = await asyncio.wait_for(
        asyncio.open_connection(address, port, limit=MAX_LIST_BYTES), HTTP_TIMEOUT
    )
    try:
        writer.write(
            f"GET {path} HTTP/1.1\r\nHost: {ws.host_header(address, port)}\r\n"
            "Connection: close\r\n\r\n".encode("ascii")
        )
        data = await asyncio.wait_for(_read_response(reader), HTTP_TIMEOUT)
    finally:
        writer.close()
    if len(data) > MAX_LIST_BYTES + 1024:
        raise ValueError("the inspector's list is too large")
    head, sep, body = data.partition(b"\r\n\r\n")
    status = head.split(b"\r\n", 1)[0].split(b" ")
    if not sep or not status[0].startswith(b"HTTP/1.") or status[1:2] != [b"200"]:
        raise ValueError("the answer is not an inspector's list")
    try:
        return json.loads(body.decode("utf-8"))
    except (ValueError, RecursionError):
        raise ValueError("the answer is not an inspector's list") from None


async def find_target(host: str, port: int) -> str:
    """The WebSocket path of the first debuggable target of the inspector at ``host:port``."""
    targets = await http_get_json(host, port, "/json/list")
    if not isinstance(targets, list):
        raise ValueError("the inspector's list is not a list")
    for target in targets:
        url = target.get("webSocketDebuggerUrl") if isinstance(target, dict) else None
        if isinstance(url, str):
            # only the token is taken from it: host and port are the ones that were asked
            path = "/" + url.rsplit("/", 1)[-1].split("?", 1)[0]
            if TOKEN_PATH.match(path):
                return path
    raise ValueError("the inspector lists nothing to debug")
