"""The bridge keeps going when Node (or something posing as it) sends malformed messages."""

from __future__ import annotations

import asyncio
import io
import json

import pytest

from javascript.nodedebug import bridge, ws
from javascript.nodedebug.dap import DapFailure


class FakeSocket:
    def __init__(self, messages: list[str]) -> None:
        self.messages = list(messages)
        self.closed = False

    async def recv(self) -> str | None:
        await asyncio.sleep(0)
        return self.messages.pop(0) if self.messages else None

    async def send(self, text: str) -> None:
        pass

    async def close(self) -> None:
        self.closed = True


def make() -> tuple[bridge.NodeBridge, io.BytesIO]:
    out = io.BytesIO()
    return bridge.NodeBridge(io.BytesIO(), out), out


BAD = [
    "not json",
    "[1, 2]",
    json.dumps({"method": "Debugger.paused", "params": {"hitBreakpoints": [[1], {"a": 1}]}}),
    json.dumps({"method": "Debugger.paused", "params": {"callFrames": "x", "hitBreakpoints": 5}}),
    json.dumps({"method": "Debugger.breakpointResolved", "params": {"breakpointId": ["x"]}}),
    json.dumps(
        {
            "method": "Debugger.breakpointResolved",
            "params": {"breakpointId": "b", "location": [1, 2]},
        }
    ),
    json.dumps({"method": "Debugger.scriptParsed", "params": {"scriptId": [], "url": 5}}),
    json.dumps(
        {"method": "Runtime.executionContextDestroyed", "params": {"executionContextId": "a"}}
    ),
    json.dumps({"method": "Runtime.consoleAPICalled", "params": {"args": [1, None, {"type": 3}]}}),
    json.dumps({"id": [1], "result": {}}),
    json.dumps({"id": 99999, "result": []}),
    json.dumps({"id": True, "result": {}}),
    json.dumps({"method": ["x"], "params": {}}),
    json.dumps({"method": "Debugger.paused", "params": None}),
]


def test_a_malformed_message_is_dropped_and_the_loop_goes_on() -> None:
    b, _out = make()
    b.dap_ids["b"] = 7
    good = json.dumps(
        {"method": "Debugger.scriptParsed", "params": {"scriptId": "5", "url": "file:///a.js"}}
    )
    sock = FakeSocket([*BAD, good])
    asyncio.run(b._receive(sock))  # type: ignore[arg-type]
    assert b.scripts.get("5") == "file:///a.js"  # the message after all the bad ones
    assert sock.closed  # the socket is always closed
    assert b.ws is None


def test_odd_numbers_in_a_breakpoint_answer_are_tolerated() -> None:
    assert bridge._int("abc", 3) == 3 and bridge._int(None) == 0
    assert bridge._int(True, 5) == 5 and bridge._int(4.0) == 4


def test_script_urls_are_capped() -> None:
    b, _out = make()
    b.cdp_Debugger_scriptParsed({"scriptId": "1", "url": "x" * 50_000})
    assert len(b.scripts["1"]) == bridge.MAX_URL
    for i in range(2, 3000):
        b.cdp_Debugger_scriptParsed({"scriptId": str(i), "url": "y" * bridge.MAX_URL})
    assert sum(map(len, b.scripts.values())) <= bridge.MAX_URL_TOTAL


def test_a_request_node_never_answers_ends_with_a_message() -> None:
    async def go() -> None:
        b, _out = make()
        b.ws = FakeSocket([])  # type: ignore[assignment]
        with pytest.raises(DapFailure, match=r"did not answer Runtime\.enable"):
            await b.cdp("Runtime.enable", 0.2)
        assert not b._pending

    asyncio.run(go())


def test_only_the_main_context_ends_the_session() -> None:
    b, _out = make()
    b.process = object()  # type: ignore[assignment]
    sock = FakeSocket([])
    b.ws = sock  # type: ignore[assignment]

    async def go() -> None:
        b.cdp_Runtime_executionContextCreated(
            {"context": {"id": 1, "auxData": {"isDefault": True}}}
        )
        b.cdp_Runtime_executionContextCreated(
            {"context": {"id": 2, "auxData": {"isDefault": False}}}
        )
        b.cdp_Runtime_executionContextDestroyed({"executionContextId": 2})
        await asyncio.sleep(0.05)
        assert not sock.closed
        b.cdp_Runtime_executionContextDestroyed({"executionContextId": 1})
        await asyncio.sleep(0.05)
        assert sock.closed

    asyncio.run(go())


def test_too_many_fragments_are_refused() -> None:
    async def go() -> None:
        reader = asyncio.StreamReader()
        reader.feed_data(
            ws.encode_frame(ws.OP_TEXT, b"a")[:0]
            + b"".join(
                bytes([(0x00 if i else 0x01) | 0, 1, ord("a")]) for i in range(ws.MAX_FRAGMENTS + 5)
            )
        )
        reader.feed_eof()

        class W:
            def write(self, data: bytes) -> None: ...
            async def drain(self) -> None: ...
            def close(self) -> None: ...
            async def wait_closed(self) -> None: ...

        sock = ws.WebSocket(reader, W())  # type: ignore[arg-type]
        with pytest.raises(ws.WebSocketError, match="limit"):
            await sock.recv()

    asyncio.run(go())
