"""The WebSocket client: the handshake and every frame of an untrusted peer is checked."""

from __future__ import annotations

import asyncio
import base64
import os
import struct
from collections.abc import Awaitable, Callable

import pytest

from javascript.nodedebug import ws


def frame(
    opcode: int, payload: bytes, *, fin: bool = True, rsv: int = 0, masked: bool = False
) -> bytes:
    n = len(payload)
    head = bytes([(0x80 if fin else 0) | rsv | opcode])
    flag = 0x80 if masked else 0
    if n < 126:
        head += bytes([flag | n])
    elif n < 65536:
        head += bytes([flag | 126]) + struct.pack("!H", n)
    else:
        head += bytes([flag | 127]) + struct.pack("!Q", n)
    return head + payload


async def serve(
    script: Callable[[asyncio.StreamReader, asyncio.StreamWriter, str], Awaitable[None]],
    *,
    accept: str | None = None,
    extra: str = "",
    status: str = "101 Switching Protocols",
) -> tuple[asyncio.Server, int]:
    async def handler(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        head = (await reader.readuntil(b"\r\n\r\n")).decode()
        key = next(
            line.split(":", 1)[1].strip()
            for line in head.split("\r\n")
            if line.lower().startswith("sec-websocket-key")
        )
        answer = accept or ws.accept_key(key)
        writer.write(
            f"HTTP/1.1 {status}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
            f"Sec-WebSocket-Accept: {answer}\r\n{extra}\r\n".encode()
        )
        try:
            await script(reader, writer, head)
        finally:
            writer.close()

    server = await asyncio.start_server(handler, "127.0.0.1", 0)
    return server, server.sockets[0].getsockname()[1]


async def talk(script, **kw):  # type: ignore[no-untyped-def]
    server, port = await serve(script, **kw)
    try:
        return await ws.connect("127.0.0.1", port, "/abc", timeout=5)
    finally:
        server.close()


def run(coro: Awaitable[object]) -> object:
    return asyncio.run(asyncio.wait_for(coro, 20))  # type: ignore[arg-type]


def test_loopback_only() -> None:
    assert ws.check_loopback("localhost") == "127.0.0.1"
    assert ws.check_loopback("[::1]") == "::1"
    assert ws.check_loopback("127.0.0.5") == "127.0.0.5"
    for bad in ("0.0.0.0", "192.168.1.5", "example.com", "10.0.0.1", "::", ""):
        with pytest.raises(ValueError):
            ws.check_loopback(bad)
    with pytest.raises(ValueError):
        run(ws.connect("192.168.1.5", 9229, "/x"))


def test_a_message_round_trip_with_ping_fragments_and_masking() -> None:
    async def script(reader, writer, head):  # type: ignore[no-untyped-def]
        assert "Host: 127.0.0.1:" in head
        sent = await reader.readexactly(2)
        assert sent[1] & 0x80  # the client masks
        n = sent[1] & 0x7F
        mask = await reader.readexactly(4)
        data = bytes(b ^ mask[i % 4] for i, b in enumerate(await reader.readexactly(n)))
        writer.write(frame(ws.OP_PING, b"hi"))
        writer.write(frame(ws.OP_TEXT, b"he", fin=False))
        writer.write(frame(ws.OP_CONT, b"llo ", fin=False))
        writer.write(frame(ws.OP_CONT, data + "ż".encode()))
        await writer.drain()
        pong = await reader.readexactly(2)
        assert pong[0] & 0x0F == ws.OP_PONG
        await reader.read()

    async def go() -> str | None:
        server, port = await serve(script)
        sock = await ws.connect("127.0.0.1", port, "/abc", timeout=5)
        await sock.send("ping")
        msg = await sock.recv()
        await sock.close()
        server.close()
        return msg

    assert run(go()) == "hello pingż"


def test_large_frames_use_the_extended_length() -> None:
    payload = os.urandom(70000)
    assert ws.encode_frame(ws.OP_TEXT, payload, b"\0\0\0\0")[:2] == bytes([0x81, 0x80 | 127])
    out = ws.encode_frame(ws.OP_TEXT, b"abc", b"\x01\x02\x03\x04")
    assert out[6:] == bytes(b ^ m for b, m in zip(b"abc", b"\x01\x02\x03", strict=True))


@pytest.mark.parametrize(
    ("kw", "text"),
    [
        ({"accept": base64.b64encode(b"x" * 20).decode()}, "does not belong"),
        ({"status": "200 OK"}, "refused"),
        ({"extra": "Sec-WebSocket-Extensions: permessage-deflate\r\n"}, "extension"),
        ({"extra": "Sec-WebSocket-Protocol: chat\r\n"}, "extension"),
    ],
)
def test_a_bad_handshake_is_refused(kw: dict[str, str], text: str) -> None:
    async def script(reader, writer, head):  # type: ignore[no-untyped-def]
        await asyncio.sleep(0.2)

    with pytest.raises(ws.WebSocketError, match=text):
        run(talk(script, **kw))


def test_a_handshake_that_never_ends_is_bounded() -> None:
    async def handler(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await reader.readuntil(b"\r\n\r\n")
        writer.write(b"HTTP/1.1 101 x\r\n" + b"X-Pad: " + b"a" * 100_000 + b"\r\n\r\n")
        await asyncio.sleep(0.5)
        writer.close()

    async def go() -> None:
        server = await asyncio.start_server(handler, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        try:
            await ws.connect("127.0.0.1", port, "/x", timeout=5)
        finally:
            server.close()

    with pytest.raises(ws.WebSocketError):
        run(go())


@pytest.mark.parametrize(
    "bad",
    [
        frame(ws.OP_TEXT, b"x", rsv=0x40),  # a reserved bit: no extension was agreed
        frame(ws.OP_TEXT, b"x" * 4 + b"\0" * 0, masked=True) + b"\0" * 4,  # masked by the server
        frame(ws.OP_PING, b"x" * 200),  # a long control frame
        frame(ws.OP_PING, b"x", fin=False),  # a fragmented control frame
        frame(ws.OP_CONT, b"x"),  # a continuation without a start
        bytes([0x81, 127]) + struct.pack("!Q", 1 << 40),  # a declared 1 TB
        bytes([0x83, 1, 0x41]),  # an unknown opcode
        frame(ws.OP_TEXT, b"\xff\xfe"),  # not UTF-8
    ],
)
def test_a_bad_frame_is_a_protocol_error(bad: bytes) -> None:
    async def script(reader, writer, head):  # type: ignore[no-untyped-def]
        writer.write(bad)
        await writer.drain()
        await asyncio.sleep(0.3)

    async def go() -> None:
        server, port = await serve(script)
        try:
            sock = await ws.connect("127.0.0.1", port, "/abc", timeout=5)
            await sock.recv()
        finally:
            server.close()

    with pytest.raises(ws.WebSocketError):
        run(go())


def test_a_message_over_the_limit_is_refused_before_it_is_read() -> None:
    async def script(reader, writer, head):  # type: ignore[no-untyped-def]
        for _ in range(4):
            writer.write(frame(ws.OP_TEXT if _ == 0 else ws.OP_CONT, b"a" * 400, fin=_ == 3))
        await writer.drain()
        await asyncio.sleep(0.3)

    async def go() -> None:
        server, port = await serve(script)
        try:
            sock = await ws.connect("127.0.0.1", port, "/abc", timeout=5, max_message=1000)
            await sock.recv()
        finally:
            server.close()

    with pytest.raises(ws.WebSocketError, match="limit"):
        run(go())


def test_a_close_and_a_lost_connection_end_recv_quietly() -> None:
    async def closing(reader, writer, head):  # type: ignore[no-untyped-def]
        writer.write(frame(ws.OP_CLOSE, b"\x03\xe8"))
        await writer.drain()
        await asyncio.sleep(0.2)

    async def dropping(reader, writer, head):  # type: ignore[no-untyped-def]
        writer.write(frame(ws.OP_TEXT, b"abcdef")[:4])  # half a frame, then gone

    async def go(script: Callable[..., Awaitable[None]]) -> str | None:
        server, port = await serve(script)
        try:
            sock = await ws.connect("127.0.0.1", port, "/abc", timeout=5)
            return await sock.recv()
        finally:
            server.close()

    assert run(go(closing)) is None
    assert run(go(dropping)) is None
