"""A minimal WebSocket client (RFC 6455) for the V8 inspector, standard library only.

What it checks, because the peer is another process on this machine and not to be trusted
blindly: the handshake (status 101, ``Upgrade`` / ``Connection`` headers, the exact
``Sec-WebSocket-Accept`` of our key, no extension or sub-protocol that was not offered), every
frame (reserved bits clear, the server's frames unmasked, control frames short and unfragmented,
a declared length checked **before** anything is read) and the size of a whole message.
Connections are only made to a loopback address (:func:`check_loopback`).
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import hashlib
import ipaddress
import os
import struct

GUID = b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
MAX_FRAME = 32 * 1024 * 1024  # one frame's payload
MAX_MESSAGE = 64 * 1024 * 1024  # a message of several frames
MAX_FRAGMENTS = 256  # frames of one message
FRAGMENT_COST = 64  # counted per frame on top of its payload: many tiny ones add up
MAX_HEADERS = 16 * 1024  # the handshake response
OPEN_TIMEOUT = 10.0

OP_CONT, OP_TEXT, OP_BINARY, OP_CLOSE, OP_PING, OP_PONG = 0x0, 0x1, 0x2, 0x8, 0x9, 0xA


class WebSocketError(Exception):
    """The handshake failed or the peer broke the protocol."""


def check_loopback(host: str) -> str:
    """The address to connect to for ``host``: ``127.0.0.1`` for ``localhost``, the address
    itself when it is a loopback one (``127.x.x.x``, ``::1``); ``ValueError`` otherwise (the
    inspector gives full control of the program: it is never reached over the network)."""
    h = host.strip().strip("[]").lower()
    if h == "localhost":
        return "127.0.0.1"
    try:
        address = ipaddress.ip_address(h)
    except ValueError:
        raise ValueError(
            f"{host!r} is not a loopback address (127.0.0.1, ::1, localhost)"
        ) from None
    if not address.is_loopback:
        raise ValueError(f"{host} is not a loopback address (127.0.0.1, ::1, localhost)")
    return str(address)


def accept_key(key: str) -> str:
    return base64.b64encode(hashlib.sha1(key.encode("ascii") + GUID).digest()).decode("ascii")


def host_header(host: str, port: int) -> str:
    return f"[{host}]:{port}" if ":" in host else f"{host}:{port}"


def check_handshake(head: bytes, key: str) -> None:
    """``WebSocketError`` unless ``head`` (the response up to the blank line) is a valid
    answer to our upgrade request."""
    lines = head.decode("latin-1").split("\r\n")
    status = lines[0].split(" ", 2)
    if len(status) < 2 or not status[0].startswith("HTTP/1.") or status[1] != "101":
        raise WebSocketError(f"the inspector refused the connection ({lines[0][:80]!r})")
    headers: dict[str, str] = {}
    for line in lines[1:]:
        name, sep, value = line.partition(":")
        if not sep:
            raise WebSocketError("a malformed header in the handshake")
        headers[name.strip().lower()] = value.strip()
    if headers.get("upgrade", "").lower() != "websocket":
        raise WebSocketError("the answer is not a WebSocket upgrade")
    if "upgrade" not in headers.get("connection", "").lower():
        raise WebSocketError("the answer is not a WebSocket upgrade")
    if headers.get("sec-websocket-accept") != accept_key(key):
        raise WebSocketError("the handshake answer does not belong to our request")
    if "sec-websocket-extensions" in headers or "sec-websocket-protocol" in headers:
        raise WebSocketError("the inspector answered with an extension we did not ask for")


def encode_frame(opcode: int, payload: bytes, mask: bytes | None = None) -> bytes:
    """A final frame; client frames are masked (``mask``: 4 bytes, random when omitted)."""
    mask = os.urandom(4) if mask is None else mask
    n = len(payload)
    if n < 126:
        head = struct.pack("!BB", 0x80 | opcode, 0x80 | n)
    elif n < 65536:
        head = struct.pack("!BBH", 0x80 | opcode, 0x80 | 126, n)
    else:
        head = struct.pack("!BBQ", 0x80 | opcode, 0x80 | 127, n)
    return head + mask + _xor(payload, mask)


def _xor(data: bytes, mask: bytes) -> bytes:
    """``data`` XOR the repeating 4-byte ``mask`` (done on whole integers: fast in Python)."""
    n = len(data)
    if not n:
        return b""
    key = (mask * (n // 4 + 1))[:n]
    return (int.from_bytes(data, "big") ^ int.from_bytes(key, "big")).to_bytes(n, "big")


class WebSocket:
    def __init__(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        max_message: int = MAX_MESSAGE,
    ) -> None:
        self._reader = reader
        self._writer = writer
        self._max_message = max_message
        self._lock = asyncio.Lock()
        self.closed = False

    async def send(self, text: str) -> None:
        await self._write(encode_frame(OP_TEXT, text.encode("utf-8")))

    async def _write(self, data: bytes) -> None:
        if self.closed:
            raise WebSocketError("the connection is closed")
        async with self._lock:
            try:
                self._writer.write(data)
                await self._writer.drain()
            except (OSError, RuntimeError):
                self.closed = True
                raise WebSocketError("the connection is closed") from None

    async def _read_frame(self) -> tuple[bool, int, bytes]:
        head = await self._reader.readexactly(2)
        fin = bool(head[0] & 0x80)
        if head[0] & 0x70:
            raise WebSocketError("a frame with reserved bits (no extension was agreed)")
        opcode = head[0] & 0x0F
        if head[1] & 0x80:
            raise WebSocketError("the server's frame is masked")
        n = head[1] & 0x7F
        if n == 126:
            (n,) = struct.unpack("!H", await self._reader.readexactly(2))
        elif n == 127:
            (n,) = struct.unpack("!Q", await self._reader.readexactly(8))
        if opcode >= 0x8 and (n > 125 or not fin):
            raise WebSocketError("a control frame that is too long or fragmented")
        if n > MAX_FRAME:
            raise WebSocketError(f"a frame of {n} bytes is over the limit")
        return fin, opcode, await self._reader.readexactly(n) if n else b""

    async def recv(self) -> str | None:
        """The next text message; ``None`` when the connection ended (closed by Node, or lost).
        ``WebSocketError`` for a protocol violation."""
        parts: list[bytes] = []
        size = 0
        try:
            while True:
                fin, opcode, payload = await self._read_frame()
                if opcode == OP_PING:
                    with contextlib.suppress(WebSocketError):
                        await self._write(encode_frame(OP_PONG, payload))
                elif opcode == OP_PONG:
                    continue
                elif opcode == OP_CLOSE:
                    with contextlib.suppress(WebSocketError):
                        await self._write(encode_frame(OP_CLOSE, payload[:2]))
                    self.closed = True
                    return None
                elif opcode in (OP_TEXT, OP_BINARY, OP_CONT):
                    if (opcode == OP_CONT) != bool(parts):
                        raise WebSocketError("a frame out of order")
                    size += len(payload) + FRAGMENT_COST
                    if size > self._max_message or len(parts) >= MAX_FRAGMENTS:
                        raise WebSocketError("a message over the size limit")
                    parts.append(payload)
                    if fin:
                        try:
                            return b"".join(parts).decode("utf-8")
                        except UnicodeDecodeError:
                            raise WebSocketError("a message that is not UTF-8") from None
                else:
                    raise WebSocketError(f"unknown frame type {opcode}")
        except (asyncio.IncompleteReadError, ConnectionError, OSError):
            self.closed = True
            return None

    async def close(self) -> None:
        if not self.closed:
            self.closed = True
            with contextlib.suppress(OSError, RuntimeError):
                self._writer.write(encode_frame(OP_CLOSE, b"\x03\xe8"))
        with contextlib.suppress(OSError, RuntimeError):
            self._writer.close()
            await asyncio.wait_for(self._writer.wait_closed(), 2)


async def connect(
    host: str,
    port: int,
    path: str,
    *,
    timeout: float = OPEN_TIMEOUT,
    max_message: int = MAX_MESSAGE,
) -> WebSocket:
    """Open ``ws://host:port/path`` (``host`` a loopback address)."""
    address = check_loopback(host)
    if not path.startswith("/") or any(c in path for c in " \r\n") or not path.isascii():
        raise WebSocketError("a bad inspector path")
    try:
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(address, port, limit=MAX_HEADERS), timeout
        )
    except (OSError, TimeoutError) as e:
        raise WebSocketError(f"cannot connect to {host_header(address, port)}: {e}") from None
    key = base64.b64encode(os.urandom(16)).decode("ascii")
    request = (
        f"GET {path} HTTP/1.1\r\nHost: {host_header(address, port)}\r\nUpgrade: websocket\r\n"
        f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n"
    )
    try:
        writer.write(request.encode("ascii"))
        head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout)
        check_handshake(head[:-4], key)
    except (asyncio.IncompleteReadError, asyncio.LimitOverrunError, OSError, TimeoutError) as e:
        writer.close()
        raise WebSocketError(
            f"the inspector did not answer the handshake ({type(e).__name__})"
        ) from None
    except WebSocketError:
        writer.close()
        raise
    return WebSocket(reader, writer, max_message)
