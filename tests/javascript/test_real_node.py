"""The adapter against a real Node.js. Skipped unless ``JS_DEBUG_NODE`` names the ``node``
executable (Node.js 18 or newer). Nothing is installed or changed there; processes started here
end with their test."""

from __future__ import annotations

import os
import re
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from .dap_client import DapClient, DapError

NODE = os.environ.get("JS_DEBUG_NODE", "")
pytestmark = pytest.mark.skipif(not NODE or not Path(NODE).is_file(), reason="no JS_DEBUG_NODE")

SCRIPT = """\
function scale(v, k) {
  const r = v * k;
  return r;
}
const name = "Zażółć";
let total = 0;
for (const i of [1, 2, 3]) {
  total += scale(i, 10);
}
console.log("sum " + total);
"""


@pytest.fixture
def program(tmp_path: Path) -> Path:
    folder = tmp_path / "projekt żółty"
    folder.mkdir()
    path = folder / "app (1).js"
    path.write_text(SCRIPT, encoding="utf-8")
    return path


@pytest.fixture
def dap() -> Iterator[DapClient]:
    client = DapClient()
    yield client
    client.close()


def start(dap: DapClient, program: Path, lines: list[Any], **launch: Any) -> None:
    dap.request("initialize", adapterID="node")
    dap.request(
        "launch",
        program=str(program),
        cwd=str(program.parent),
        runtimeExecutable=NODE,
        **launch,
    )
    dap.event("initialized")
    breakpoints = [{"line": n} if isinstance(n, int) else n for n in lines]
    got = dap.request("setBreakpoints", source={"path": str(program)}, breakpoints=breakpoints)
    assert all(b["verified"] for b in got["breakpoints"]), got
    dap.request("configurationDone")


def frame_line(dap: DapClient) -> int:
    return dap.request("stackTrace", threadId=1)["stackFrames"][0]["line"]


def test_breakpoint_variables_evaluate_and_a_path_with_spaces_and_accents(
    dap: DapClient, program: Path
) -> None:
    start(dap, program, [2])
    stop = dap.event("stopped")
    assert stop["reason"] == "breakpoint" and stop["hitBreakpointIds"] == [1]
    top = dap.request("stackTrace", threadId=1)["stackFrames"][0]
    assert top["name"] == "scale" and top["line"] == 2
    assert Path(top["source"]["path"]) == program
    scopes = dap.request("scopes", frameId=top["id"])["scopes"]
    assert scopes[0]["name"].startswith("Local")
    variables = dap.request("variables", variablesReference=scopes[0]["variablesReference"])
    values = {v["name"]: v["value"] for v in variables["variables"]}
    assert values["v"] == "1" and values["k"] == "10"
    assert dap.request("evaluate", expression="v * k + 1", frameId=top["id"])["result"] == "11"
    hover = dap.request("evaluate", expression="v", frameId=top["id"], context="hover")
    assert hover["result"] == "1"
    # a hover never runs code that changes something
    dap.request("evaluate", expression="v = 99", frameId=top["id"], context="hover", ok=False)
    assert dap.request("evaluate", expression="v", frameId=top["id"])["result"] == "1"
    dap.request("setBreakpoints", source={"path": str(program)}, breakpoints=[])
    dap.request("continue", threadId=1)
    dap.event("terminated")
    assert "sum 60" in dap.output()


def test_condition_hit_count_and_logpoint(dap: DapClient, program: Path) -> None:
    start(
        dap,
        program,
        [
            {"line": 2, "condition": "v === 2"},
            {"line": 3, "hitCondition": "== 3"},
            {"line": 8, "logMessage": "adding {i} to {total}"},
        ],
    )
    first = dap.event("stopped")
    assert first["hitBreakpointIds"] == [1]
    assert dap.request("evaluate", expression="v", frameId=1)["result"] == "2"
    dap.request("continue", threadId=1)
    second = dap.event("stopped")
    assert second["hitBreakpointIds"] == [2]  # the third time line 3 ran
    assert dap.request("evaluate", expression="v", frameId=1)["result"] == "3"
    dap.request("continue", threadId=1)
    dap.event("terminated")
    out = dap.output()
    assert "adding 1 to 0" in out and "adding 3 to 30" in out  # logged, never stopped


def test_a_wrong_hit_condition_is_reported(dap: DapClient, program: Path) -> None:
    dap.request("initialize", adapterID="node")
    dap.request("launch", program=str(program), runtimeExecutable=NODE)
    dap.event("initialized")
    got = dap.request(
        "setBreakpoints",
        source={"path": str(program)},
        breakpoints=[{"line": 2, "hitCondition": "often"}],
    )
    assert got["breakpoints"][0]["verified"] is False
    assert "hit count" in got["breakpoints"][0]["message"]


def test_stepping_and_stop_on_entry(dap: DapClient, program: Path) -> None:
    start(dap, program, [], stopOnEntry=True)
    assert dap.event("stopped")["reason"] == "entry"
    top = dap.request("stackTrace", threadId=1)["stackFrames"][0]
    assert Path(top["source"]["path"]) == program  # not the pack's preload file
    assert top["line"] == 5  # the first statement (the function above is only declared)
    for _ in range(6):  # the for loop's header is a stop of its own
        if frame_line(dap) == 8:
            break
        dap.request("next", threadId=1)
        assert dap.event("stopped")["reason"] == "step"
    assert frame_line(dap) == 8
    dap.request("stepIn", threadId=1)
    dap.event("stopped")
    assert frame_line(dap) == 2
    dap.request("stepOut", threadId=1)
    dap.event("stopped")
    top = dap.request("stackTrace", threadId=1)["stackFrames"][0]
    assert top["name"] != "scale" and top["line"] in (7, 8)  # back in the loop
    dap.request("continue", threadId=1)
    dap.event("terminated")


def test_pause_a_running_program(dap: DapClient, tmp_path: Path) -> None:
    spin = tmp_path / "spin.js"
    spin.write_text("let n = 0;\nsetInterval(() => { n++; }, 10);\nwhile (n < 0) {}\n")
    spin.write_text("let n = 0;\nwhile (true) { n++; }\n")
    start(dap, spin, [])
    time.sleep(0.5)
    dap.request("pause", threadId=1)
    assert dap.event("stopped")["reason"] == "pause"
    assert dap.request("evaluate", expression="n > 0", frameId=1)["result"] == "true"


def test_exception_breakpoints_and_exception_info(dap: DapClient, tmp_path: Path) -> None:
    boom = tmp_path / "boom.js"
    boom.write_text(
        "function f() { try { throw new Error('caught one'); } catch (e) {} }\n"
        "f();\nthrow new TypeError('bad value');\n"
    )
    dap.request("initialize", adapterID="node")
    dap.request("launch", program=str(boom), runtimeExecutable=NODE)
    dap.event("initialized")
    dap.request("setExceptionBreakpoints", filters=["all"])
    dap.request("configurationDone")
    caught = dap.event("stopped")
    assert caught["reason"] == "exception" and "caught one" in caught["description"]
    info = dap.request("exceptionInfo", threadId=1)
    assert info["breakMode"] == "always" and "caught one" in info["description"]
    dap.request("continue", threadId=1)
    uncaught = dap.event("stopped")
    assert "bad value" in uncaught["description"]
    dap.request("continue", threadId=1)
    dap.event("terminated")


def test_an_uncaught_exception_only(dap: DapClient, tmp_path: Path) -> None:
    boom = tmp_path / "boom2.js"
    boom.write_text("try { null.x } catch (e) {}\nthrow new RangeError('only this');\n")
    dap.request("initialize", adapterID="node")
    dap.request("launch", program=str(boom), runtimeExecutable=NODE)
    dap.event("initialized")
    dap.request("setExceptionBreakpoints", filters=["uncaught"])
    dap.request("configurationDone")
    assert "only this" in dap.event("stopped")["description"]


def test_stop_ends_the_whole_process_tree(dap: DapClient, tmp_path: Path) -> None:
    parent = tmp_path / "parent.js"
    parent.write_text(
        "const cp = require('child_process');\n"
        "const c = cp.spawn(process.execPath, ['-e', 'setInterval(()=>{},1000)'], "
        "{stdio: 'ignore'});\n"
        "console.log('CHILD ' + c.pid);\nsetInterval(() => {}, 1000);\n"
    )
    start(dap, parent, [])
    deadline = time.monotonic() + 15
    pid = 0
    while time.monotonic() < deadline and not pid:
        dap.pump(0.2)
        m = re.search(r"CHILD (\d+)", dap.output())
        pid = int(m.group(1)) if m else 0
    assert pid and alive(pid)
    dap.close()
    for _ in range(50):
        if not alive(pid):
            break
        time.sleep(0.1)
    assert not alive(pid), "the program's child process survived the session"


def alive(pid: int) -> bool:
    if sys.platform == "win32":
        tasklist = os.path.join(os.environ["SYSTEMROOT"], "System32", "tasklist.exe")
        out = subprocess.run(
            [tasklist, "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"], capture_output=True
        ).stdout
        return f'"{pid}"'.encode() in out
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def test_a_forked_child_runs_instead_of_waiting_for_a_debugger(
    dap: DapClient, tmp_path: Path
) -> None:
    fork = tmp_path / "fork.js"
    fork.write_text(
        "const cp = require('child_process');\n"
        "if (process.argv[2] === 'child') { console.log('child ran'); return; }\n"
        "cp.fork(__filename, ['child']).on('exit', (c) => console.log('child exit ' + c));\n"
    )
    start(dap, fork, [])
    dap.event("terminated")
    assert "child ran" in dap.output() and "child exit 0" in dap.output()


def test_run_without_debugging(dap: DapClient, program: Path) -> None:
    dap.request("initialize", adapterID="node")
    dap.request("launch", program=str(program), runtimeExecutable=NODE, noDebug=True)
    dap.event("initialized")
    got = dap.request("setBreakpoints", source={"path": str(program)}, breakpoints=[{"line": 2}])
    assert got["breakpoints"][0]["verified"] is False
    dap.request("configurationDone")
    dap.event("terminated")
    assert "sum 60" in dap.output()


def test_a_syntax_error_ends_the_session_with_nodes_message(dap: DapClient, tmp_path: Path) -> None:
    bad = tmp_path / "bad.js"
    bad.write_text("function (\n")
    dap.request("initialize", adapterID="node")
    dap.request("launch", program=str(bad), runtimeExecutable=NODE)
    dap.event("initialized")
    dap.request("configurationDone")
    dap.event("terminated")
    assert "SyntaxError" in dap.output()


def test_a_node_that_cannot_be_started(dap: DapClient, program: Path) -> None:
    dap.request("initialize", adapterID="node")
    reply = dap.request(
        "launch", program=str(program), runtimeExecutable=str(program.parent / "nope"), ok=False
    )
    assert "cannot start" in reply["message"]


def test_a_busy_inspector_port_is_one_message_and_the_session_ends(
    dap: DapClient, program: Path
) -> None:
    holder = subprocess.Popen(
        [NODE, "--inspect=127.0.0.1:0", "-e", "setTimeout(()=>{},60000)"],
        stderr=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stdin=subprocess.DEVNULL,
        text=True,
    )
    try:
        assert holder.stderr is not None
        port = int(re.search(r"127\.0\.0\.1:(\d+)/", holder.stderr.readline()).group(1))  # type: ignore[union-attr]
        dap.request("initialize", adapterID="node")
        started = time.monotonic()
        reply = dap.request(
            "launch",
            program=str(program),
            runtimeExecutable=NODE,
            runtimeArgs=[f"--inspect-brk=127.0.0.1:{port}"],
            ok=False,
        )
        assert time.monotonic() - started < 8
        assert "inspector" in reply["message"] and "in use" in reply["message"]
    finally:
        holder.kill()
        holder.wait(timeout=10)


@pytest.fixture
def debuggee(tmp_path: Path) -> Iterator[tuple[subprocess.Popen[str], int]]:
    script = tmp_path / "server.js"
    script.write_text(
        "let hits = 0;\nfunction tick() {\n  hits++;\n  return hits;\n}\n"
        "setInterval(tick, 50);\nconsole.log('listening');\n"
    )
    proc = subprocess.Popen(
        [NODE, "--inspect=127.0.0.1:0", str(script)],
        stderr=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stdin=subprocess.DEVNULL,
        text=True,
    )
    assert proc.stderr is not None
    port = int(re.search(r"127\.0\.0\.1:(\d+)/", proc.stderr.readline()).group(1))  # type: ignore[union-attr]
    yield proc, port
    proc.kill()
    proc.wait(timeout=10)


def test_attach_stops_at_a_breakpoint_and_leaves_the_process_running(
    dap: DapClient, debuggee: tuple[subprocess.Popen[str], int], tmp_path: Path
) -> None:
    proc, port = debuggee
    dap.request("initialize", adapterID="node")
    dap.request("attach", port=port)
    dap.event("initialized")
    script = str(tmp_path / "server.js")
    got = dap.request("setBreakpoints", source={"path": script}, breakpoints=[{"line": 3}])
    assert got["breakpoints"][0]["verified"]
    dap.request("configurationDone")
    assert dap.event("stopped")["reason"] == "breakpoint"
    assert dap.request("stackTrace", threadId=1)["stackFrames"][0]["name"] == "tick"
    dap.request("setBreakpoints", source={"path": script}, breakpoints=[])
    dap.request("continue", threadId=1)
    dap.request("disconnect")
    time.sleep(0.5)
    assert proc.poll() is None  # the attached program runs on


def test_attach_to_nothing_is_one_message(dap: DapClient) -> None:
    import socket

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        free = s.getsockname()[1]
    dap.request("initialize", adapterID="node")
    reply = dap.request("attach", port=free, ok=False)
    assert "no Node inspector" in reply["message"] and f"--inspect={free}" in reply["message"]


def test_attach_refuses_an_address_that_is_not_loopback(dap: DapClient) -> None:
    dap.request("initialize", adapterID="node")
    reply = dap.request("attach", address="192.168.1.20", port=9229, ok=False)
    assert "loopback" in reply["message"]
    reply = dap.request("attach", websocketAddress="ws://example.com:9229/abcdefgh12", ok=False)
    assert "websocketAddress" in reply["message"]


def test_attach_to_something_that_is_not_an_inspector(dap: DapClient) -> None:
    import socket
    import threading

    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    port = server.getsockname()[1]

    def answer() -> None:
        conn, _ = server.accept()
        conn.recv(4096)
        conn.sendall(b"HTTP/1.1 200 OK\r\nConnection: close\r\n\r\n<html>not json</html>")
        conn.close()

    threading.Thread(target=answer, daemon=True).start()
    try:
        dap.request("initialize", adapterID="node")
        reply = dap.request("attach", port=port, ok=False)
        assert "no Node inspector" in reply["message"]
    finally:
        server.close()


def test_the_bridge_refuses_what_it_does_not_support(dap: DapClient) -> None:
    with pytest.raises(DapError):
        dap.request("setVariable", variablesReference=1, name="a", value="1")
