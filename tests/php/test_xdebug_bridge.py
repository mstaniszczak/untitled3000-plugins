"""The Xdebug adapter (php/xdebug/) against a fake Xdebug: it is started as the editor starts it
(``python -I xdebug_bridge.py``) and speaks DAP; a fake PHP connects to it and answers DBGp.
No PHP needed, no fixed ports (the adapter is asked for port 0), every wait is bounded."""

from __future__ import annotations

import os
import re
import socket
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from php.xdebug import paths

from .dap_client import DapClient, DapError
from .fake_dbgp import Command, FakeXdebug, init_packet, packet, prop

WINDOWS = sys.platform == "win32"


class Session:
    """One adapter in listen mode, with the project it debugs."""

    def __init__(self, root: Path, env: dict[str, str] | None = None, **launch: Any) -> None:
        self.root = root
        self.client = DapClient(env)
        self.client.request("initialize", adapterID="php")
        arguments: dict[str, Any] = {
            "request": "launch",
            "port": 0,
            "projectRoot": str(root),
            "cwd": str(root),
            **launch,
        }
        self.client.request("launch", **arguments)
        self.client.event("initialized")
        self.script = root / "src" / "demo.php"
        self.port = self.listening_port()

    def listening_port(self) -> int:
        match = re.search(r"on [\d.:]+:(\d+)\. Start PHP", self.client.output())
        return int(match.group(1)) if match else 0

    def configure(self, *lines: int, **bp: object) -> None:
        self.client.request(
            "setBreakpoints",
            source={"path": str(self.script)},
            breakpoints=[{"line": n, **bp} for n in lines],
        )
        self.client.request("configurationDone")

    def uri(self, path: Path | None = None) -> str:
        return paths.path_to_uri(paths.clean(str(path or self.script)))

    def connect(self, **kw: object) -> FakeXdebug:
        peer = FakeXdebug(self.port, self.uri(), **kw)  # type: ignore[arg-type]
        return peer

    def close(self) -> None:
        self.client.close()


@pytest.fixture
def root(tmp_path: Path) -> Path:
    folder = tmp_path / "projekt żółty"
    (folder / "src").mkdir(parents=True)
    (folder / "src" / "demo.php").write_text("<?php\n", encoding="utf-8")
    return folder


@pytest.fixture
def session(root: Path) -> Iterator[Session]:
    sessions: list[Session] = []

    def make(env: dict[str, str] | None = None, **launch: Any) -> Session:
        s = Session(root, env, **launch)
        sessions.append(s)
        return s

    yield make  # type: ignore[misc]
    for s in sessions:
        s.close()


def _run_to_break(s: Session, peer: FakeXdebug, line: int = 3) -> tuple[Command, int]:
    """The adapter has set the breakpoints and sent ``run``: stop the script at ``line``."""
    cmd = peer.next_command("run")
    peer.stop_at(cmd, s.uri(), line)
    stopped = s.client.event("stopped")
    return cmd, stopped["threadId"]


def _frames(peer: FakeXdebug, s: Session, *levels: tuple[str, int, str | None]) -> None:
    def stack(_: Command) -> str:
        return "".join(
            f'<stack level="{i}" type="file" filename="{uri or s.uri()}" lineno="{line}" '
            f'where="{where}"/>'
            for i, (where, line, uri) in enumerate(levels)
        )

    peer.handlers["stack_get"] = stack


# == breakpoints and stops =====================================================================
def test_a_breakpoint_stops_and_the_frames_and_values_are_shown(session, root: Path) -> None:
    s = session()
    s.configure(3)
    peer = s.connect()
    sets = [peer.next_command("breakpoint_set")]
    assert sets[0].args["t"] == "line" and sets[0].args["n"] == "3"
    assert sets[0].args["f"] == s.uri() and "%20" in sets[0].args["f"]  # a space, non-ASCII
    assert "%C5%BC" in sets[0].args["f"]  # ż, percent encoded UTF-8
    assert s.client.event("thread", reason="started")
    peer.handlers["context_names"] = lambda c: (
        '<context name="Locals" id="0"/><context name="Superglobals" id="1"/>'
    )
    nested = prop(
        "$o", "object", classname="App\\User", children="1", numchildren="2", pagesize="100"
    )
    peer.handlers["context_get"] = lambda c: (
        prop("$name", "string", "zażółć")
        + prop("$n", "int", "42")
        + nested[: -len("</property>")]
        + prop("name", "string", "Ala")
        + prop("tags", "array", children="1", numchildren="2")
        + "</property>"
    )
    peer.handlers["property_get"] = lambda c: (
        '<property name="$o" fullname="$o" type="object" classname="App\\User" children="1" '
        'numchildren="2" pagesize="100">'
        + prop("name", "string", "Ala")
        + prop("age", "int", "7")
        + "</property>"
    )
    _frames(peer, s, ("add", 3, None), ("{main}", 9, None))
    _, thread = _run_to_break(s, peer)
    assert s.client.request("threads")["threads"][0]["id"] == thread
    frames = s.client.request("stackTrace", threadId=thread)
    assert frames["totalFrames"] == 2
    top = frames["stackFrames"][0]
    assert (top["name"], top["line"]) == ("add", 3)
    assert top["source"] == {"name": "demo.php", "path": paths.native(paths.clean(str(s.script)))}
    scopes = s.client.request("scopes", frameId=top["id"])["scopes"]
    assert [x["name"] for x in scopes] == ["Locals", "Superglobals"]
    assert scopes[0]["presentationHint"] == "locals" and scopes[1]["expensive"]
    values = s.client.request("variables", variablesReference=scopes[0]["variablesReference"])
    by_name = {v["name"]: v for v in values["variables"]}
    assert by_name["$name"]["value"] == '"zażółć"' and by_name["$n"]["value"] == "42"
    assert by_name["$o"]["value"] == "App\\User" and by_name["$o"]["variablesReference"]
    inner = s.client.request("variables", variablesReference=by_name["$o"]["variablesReference"])
    assert [v["name"] for v in inner["variables"]] == ["name", "tags"]  # what came with it
    s.client.request("continue", threadId=thread)
    peer.end(peer.next_command("run"))
    s.client.event("thread", reason="exited")


def test_steps_map_to_the_dbgp_commands(session) -> None:
    s = session()
    s.configure()
    peer = s.connect()
    _frames(peer, s, ("{main}", 1, None))
    _, thread = _run_to_break(s, peer, 1)
    for request, command in (
        ("next", "step_over"),
        ("stepIn", "step_into"),
        ("stepOut", "step_out"),
    ):
        s.client.request(request, threadId=thread)
        peer.stop_at(peer.next_command(command), s.uri(), 2)
        assert s.client.event("stopped")["reason"] == "step"
    s.client.request("next", threadId=thread)  # the script runs now: another step is refused
    with pytest.raises(DapError, match="running"):
        s.client.request("next", threadId=thread)


def test_conditions_hit_counts_and_logpoints(session) -> None:
    s = session()
    s.configure(3)
    s.client.request(
        "setBreakpoints",
        source={"path": str(s.script)},
        breakpoints=[
            {"line": 3, "condition": "$i == 2"},
            {"line": 4, "hitCondition": ">= 3"},
            {"line": 5, "logMessage": "i is {$i}"},
        ],
    )
    peer = s.connect()
    commands = []
    while len([c for c in commands if c.name == "breakpoint_set"]) < 3:
        commands.append(peer.next_command())
        if commands[-1].name == "run":
            break
    sets = [c for c in peer.seen if c.name == "breakpoint_set"][-3:]
    assert (sets[0].args["t"], sets[0].data) == ("conditional", "$i == 2")
    assert (sets[1].args["h"], sets[1].args["o"]) == ("3", ">=")
    assert (sets[2].args["t"], sets[2].data) == ("line", "")
    # a stop at the logpoint prints and goes on; no "stopped" event for it
    peer.handlers["property_get"] = lambda c: prop("$i", "int", "7")
    run = peer.next_command("run") if commands[-1].name != "run" else commands[-1]
    peer.stop_at(run, s.uri(), 5)
    peer.stop_at(peer.next_command("run"), s.uri(), 3)  # the next, real stop
    assert s.client.event("stopped")["reason"] == "breakpoint"
    assert "i is 7\n" in s.client.output()


def test_a_bad_hit_count_is_refused(session) -> None:
    s = session()
    with pytest.raises(DapError, match="hit count"):
        s.client.request(
            "setBreakpoints",
            source={"path": str(s.script)},
            breakpoints=[{"line": 2, "hitCondition": "often"}],
        )


def test_an_exception_stops_with_its_class_and_message(session) -> None:
    s = session()
    s.client.request("setExceptionBreakpoints", filters=["Error", "Exception"])
    s.configure()
    peer = s.connect()
    kinds = [peer.next_command("breakpoint_set") for _ in range(2)]
    assert [c.args["x"] for c in kinds] == ["Error", "Exception"]
    run = peer.next_command("run")
    peer.respond(
        run,
        '<xdebug:message filename="' + s.uri() + '" lineno="4" exception="RuntimeException">'
        "boom</xdebug:message>",
        status="break",
        reason="ok",
    )
    stopped = s.client.event("stopped")
    assert stopped["reason"] == "exception" and "RuntimeException" in stopped["description"]
    info = s.client.request("exceptionInfo", threadId=stopped["threadId"])
    assert (info["exceptionId"], info["description"]) == ("RuntimeException", "boom")


def test_evaluate_a_variable_by_name_and_an_expression_by_eval(session) -> None:
    s = session()
    s.configure()
    peer = s.connect()
    _frames(peer, s, ("f", 3, None), ("{main}", 8, None))
    peer.handlers["property_get"] = lambda c: prop(c.args["n"], "int", "5")
    peer.handlers["eval"] = lambda c: prop("", "string", "ż:" + c.data)
    _, thread = _run_to_break(s, peer)
    frame = s.client.request("stackTrace", threadId=thread)["stackFrames"][1]
    got = s.client.request("evaluate", expression="$x", frameId=frame["id"], context="hover")
    assert got["result"] == "5"
    assert peer.seen[-1].name == "property_get" and peer.seen[-1].args["d"] == "1"
    got = s.client.request("evaluate", expression="strlen($x);", frameId=frame["id"])
    assert got["result"] == '"ż:strlen($x)"'
    with pytest.raises(DapError, match="not a variable"):  # a hover never runs code
        s.client.request("evaluate", expression="f()", frameId=frame["id"], context="hover")
    with pytest.raises(DapError, match="cannot pause"):
        s.client.request("pause", threadId=thread)


def test_two_requests_are_two_threads(session) -> None:
    s = session()
    s.configure()
    a, b = s.connect(), s.connect()
    _frames(a, s, ("one", 3, None))
    _frames(b, s, ("two", 4, None))
    a.stop_at(a.next_command("run"), s.uri(), 3)
    b.stop_at(b.next_command("run"), s.uri(), 4)
    first, second = s.client.event("stopped"), s.client.event("stopped")
    assert first["threadId"] != second["threadId"]
    threads = s.client.request("threads")["threads"]
    assert len(threads) == 2 and {t["id"] for t in threads} == {
        first["threadId"],
        second["threadId"],
    }
    by_name = {
        s.client.request("stackTrace", threadId=t["threadId"])["stackFrames"][0]["name"]: t
        for t in (first, second)
    }
    assert set(by_name) == {"one", "two"}
    s.client.request("continue", threadId=by_name["one"]["threadId"])
    a.end(a.next_command("run"))
    s.client.event("thread", reason="exited", threadId=by_name["one"]["threadId"])
    remaining = s.client.request("threads")["threads"]
    assert [t["id"] for t in remaining] == [by_name["two"]["threadId"]]  # the other goes on


# == a hostile or broken peer ===================================================================
def test_an_oversized_packet_drops_that_connection_only(session) -> None:
    s = session()
    s.configure()
    bad = s.connect()
    bad.next_command("run")
    bad.send_raw(b"99999999999\0")  # a length no packet has
    assert bad.closed.wait(15)
    assert "dropped" in _wait_output(s, "dropped")
    again = s.connect()  # the adapter is alive and listening
    _frames(again, s, ("{main}", 1, None))
    _, thread = _run_to_break(s, again, 1)
    assert thread


def test_a_declared_length_over_the_limit_is_refused_before_the_data_comes(session) -> None:
    s = session()
    s.configure()
    bad = s.connect()
    bad.next_command("run")
    bad.send_raw(b"4194305\0<response")
    assert bad.closed.wait(15)
    assert "4194305" in _wait_output(s, "4194305")


@pytest.mark.parametrize(
    "junk",
    [
        b"hello\0",  # not a length
        packet("<response/>")[:-1] + b"X",  # not as long as it says
        packet('<!DOCTYPE r [<!ENTITY a "aaaa">]><response>&a;</response>'),  # a DTD
        packet("<not xml"),
    ],
)
def test_garbage_after_the_init_ends_the_connection(session, junk: bytes) -> None:
    s = session()
    s.configure()
    peer = s.connect()
    peer.next_command("run")
    peer.send_raw(junk)
    assert peer.closed.wait(15)
    assert "dropped" in _wait_output(s, "dropped")


def test_a_connection_that_does_not_start_with_init_is_dropped(session) -> None:
    s = session()
    s.configure()
    peer = s.connect(init=False)
    peer.send_raw(packet('<response transaction_id="1"/>'))
    assert peer.closed.wait(15)
    assert "init" in _wait_output(s, "init")


def test_packets_split_into_single_bytes_are_put_together(session) -> None:
    s = session()
    s.configure()
    peer = FakeXdebug(s.port, s.uri(), init=False)
    for byte in init_packet(s.uri()):
        peer.send_raw(bytes([byte]))
    _frames(peer, s, ("{main}", 1, None))
    cmd = peer.next_command("run")
    data = packet(
        '<response xmlns="urn:debugger_protocol_v1" xmlns:xdebug="https://xdebug.org/dbgp/xdebug"'
        f' command="run" transaction_id="{cmd.tid}" status="break" reason="ok">'
        f'<xdebug:message filename="{s.uri()}" lineno="1"/></response>'
    )
    for i in range(0, len(data), 3):
        peer.send_raw(data[i : i + 3])
    assert s.client.event("stopped")["reason"] == "breakpoint"


def test_a_file_the_peer_names_is_opened_only_inside_the_project(session, root, tmp_path) -> None:
    s = session()
    s.configure()
    peer = s.connect()
    outside = tmp_path / "elsewhere" / "secret.php"
    sneaky = paths.path_to_uri(paths.clean(str(root)) + "/src/../../elsewhere/secret.php")
    _frames(
        peer,
        s,
        ("a", 1, s.uri()),
        ("b", 2, s.uri(outside)),
        ("c", 3, sneaky),
        ("d", 4, "dbgp://1"),
        ("e", 5, "file:///etc/passwd"),
        ("f", 6, s.uri(root / "src" / "other.php")),
    )
    _, thread = _run_to_break(s, peer)
    frames = s.client.request("stackTrace", threadId=thread)["stackFrames"]
    opened = [f["source"].get("path") for f in frames]
    assert opened[0] and opened[5] and opened[1:5] == [None] * 4
    assert all(f["source"].get("presentationHint") == "deemphasize" for f in frames[1:5])
    assert frames[3]["source"]["name"] == "dbgp://1"


def test_path_mappings_translate_both_ways(session, root) -> None:
    local = str(root)
    s = session(pathMappings={"/var/www/html": local})
    s.configure(3)
    peer = FakeXdebug(s.port, "file:///var/www/html/src/demo.php")
    assert peer.next_command("breakpoint_set").args["f"] == "file:///var/www/html/src/demo.php"
    _frames(
        peer,
        s,
        ("a", 3, "file:///var/www/html/src/demo.php"),
        ("b", 4, "file:///var/www/html/vendor/x/../../src/demo.php"),
        ("c", 5, "file:///etc/passwd"),
        ("d", 6, "file:///var/www/html/../../etc/passwd"),
    )
    cmd = peer.next_command("run")
    peer.stop_at(cmd, "file:///var/www/html/src/demo.php", 3)
    thread = s.client.event("stopped")["threadId"]
    frames = s.client.request("stackTrace", threadId=thread)["stackFrames"]
    expected = paths.native(paths.clean(str(s.script)))
    assert frames[0]["source"]["path"] == expected and frames[1]["source"]["path"] == expected
    assert "path" not in frames[2]["source"] and "path" not in frames[3]["source"]


# == the session's end ==========================================================================
def _wait_output(s: Session, text: str, seconds: float = 15.0) -> str:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        out = s.client.output()
        if text in out:
            return out
        s.client.pump(0.2)
    return s.client.output()


@pytest.mark.parametrize("state", ["no peer", "starting", "running", "break", "ended"])
def test_disconnect_in_every_state_ends_the_adapter_and_lets_the_script_go(session, state) -> None:
    s: Session = session()
    s.configure(3)
    peer: FakeXdebug | None = None
    if state != "no peer":
        peer = s.connect()
        _frames(peer, s, ("{main}", 3, None))
        if state == "starting":
            peer.handlers.pop("feature_set")  # never answered: the adapter waits for it
            peer.next_command("feature_set")
        elif state == "running":
            peer.next_command("run")
        elif state == "break":
            _run_to_break(s, peer)
        elif state == "ended":
            peer.end(peer.next_command("run"))
            s.client.event("thread", reason="exited")
    s.client.request("disconnect")
    assert s.client.proc.wait(timeout=20) == 0
    if peer is not None and state in ("running", "break"):
        assert "detach" in [c.name for c in peer.seen] or peer.closed.wait(10)
    if peer is not None:
        assert peer.closed.wait(10)  # the adapter let go of the script's connection


def test_the_stop_request_ends_the_session_with_terminated(session) -> None:
    s = session()
    s.configure()
    s.client.request("terminate")
    s.client.event("terminated")


def test_a_busy_port_is_explained(root, tmp_path) -> None:
    taken = socket.socket()
    taken.bind(("127.0.0.1", 0))
    taken.listen()
    port = taken.getsockname()[1]
    client = DapClient()
    try:
        client.request("initialize")
        failed = client.request("launch", ok=False, port=port)
        assert "cannot listen for Xdebug on 127.0.0.1" in failed["message"]
        assert str(port) in failed["message"] and "another" in failed["message"]
    finally:
        client.close()
        taken.close()


def test_it_listens_on_loopback_unless_told_otherwise(session) -> None:
    s = session()
    s.configure()
    assert "127.0.0.1" in s.client.output()
    probe = socket.create_connection(("127.0.0.1", s.port), timeout=5)
    probe.close()


def test_a_script_that_never_connects_ends_with_a_hint(session, root, tmp_path) -> None:
    fake = tmp_path / "fake_php.py"
    fake.write_text("import sys\nprint('plain run', *sys.argv[1:])\n", encoding="utf-8")
    s = session(noDebug=True, program=str(fake), runtimeExecutable=sys.executable)
    s.client.request("setBreakpoints", source={"path": str(s.script)}, breakpoints=[])
    s.client.request("configurationDone")
    s.client.event("terminated")
    assert "plain run" in s.client.output()
    assert "did not connect" not in s.client.output()  # "Run Without Debugging": no Xdebug asked


def test_unknown_requests_are_answered_not_ignored(session) -> None:
    s = session()
    got = s.client.request("gotoTargets", ok=False)
    assert got["success"] is False and "not supported" in got["message"]


# == the script the adapter starts ==============================================================
FAKE_PHP = Path(__file__).with_name("fake_php.py")


def _alive(pid: int) -> bool:
    if WINDOWS:
        import ctypes

        handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)  # QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        code = ctypes.c_ulong()
        ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
        ctypes.windll.kernel32.CloseHandle(handle)
        return code.value == 259  # STILL_ACTIVE
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def _gone(pid: int, seconds: float = 15.0) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if not _alive(pid):
            return True
        time.sleep(0.1)
    return False


class Launched:
    def __init__(self, root: Path, tmp_path: Path, **env: str) -> None:
        self.report = tmp_path / "report.json"
        self.root = root
        self.script = root / "src" / "demo.php"
        hostname = env.pop("_hostname", None)
        self.client = DapClient()
        self.client.request("initialize")
        self.client.request(
            "launch",
            request="launch",
            program=str(self.script),
            args=["--flag", "with space"],
            cwd=str(root),
            projectRoot=str(root),
            runtimeExecutable=sys.executable,
            runtimeArgs=[str(FAKE_PHP)],
            env={"FAKE_REPORT": str(self.report), "KEPT": "1", "GONE": None, **env},
            hostname=hostname,
        )
        self.client.event("initialized")

    def start(self) -> None:
        self.client.request("setBreakpoints", source={"path": str(self.script)}, breakpoints=[])
        self.client.request("configurationDone")

    def report_data(self) -> dict:
        import json

        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            if self.report.is_file() and self.report.stat().st_size:
                return json.loads(self.report.read_text(encoding="utf-8"))
            time.sleep(0.05)
        raise AssertionError("the fake PHP wrote no report")


@pytest.fixture
def launched(root: Path, tmp_path: Path) -> Iterator:
    made: list[Launched] = []

    def make(**env: str) -> Launched:
        item = Launched(root, tmp_path, **env)
        made.append(item)
        return item

    yield make
    for item in made:
        item.client.close()


def test_a_launched_script_is_started_with_xdebug_switched_on(launched) -> None:
    run = launched(FAKE_MODE="stop")
    run.start()
    stopped = run.client.event("stopped")
    process = run.client.event("process")
    assert process["name"] == str(run.script) and process["systemProcessId"] > 0
    data = run.report_data()
    flags = [a for a in data["argv"] if a.startswith("-d")]
    assert "-dxdebug.mode=debug" in flags and "-dxdebug.start_with_request=yes" in flags
    port = next(a for a in flags if "client_port" in a).split("=")[1]
    assert int(port) > 0 and "-dxdebug.client_host=127.0.0.1" in flags
    assert data["argv"][-3:] == [str(run.script), "--flag", "with space"]
    assert data["cwd"].lower() == str(run.root).lower()
    assert data["env"]["XDEBUG_MODE"] == "debug" and data["env"]["KEPT"] == "1"
    assert data["env"]["GONE"] is None  # "env": {"GONE": null} removes a variable
    assert f"client_port={port}" in data["env"]["XDEBUG_CONFIG"]
    run.client.request("continue", threadId=stopped["threadId"])
    run.client.event("exited", exitCode=0)
    run.client.event("terminated")
    assert "script output ż\n" in run.client.output()


def test_a_script_without_a_stop_runs_to_its_end(launched) -> None:
    run = launched(FAKE_MODE="run")
    run.start()
    run.client.event("exited", exitCode=0)
    run.client.event("terminated")


def test_stop_on_entry_steps_into_the_script_first(session) -> None:
    s = session(stopOnEntry=True)
    s.configure()
    peer = s.connect()
    _frames(peer, s, ("{main}", 1, None))
    peer.stop_at(peer.next_command("step_into"), s.uri(), 1)
    assert s.client.event("stopped")["reason"] == "entry"


def test_no_xdebug_is_one_clear_error_not_a_silent_run(launched) -> None:
    run = launched(FAKE_XDEBUG="none")
    run.client.request("setBreakpoints", source={"path": str(run.script)}, breakpoints=[])
    failed = run.client.request("configurationDone", ok=False)
    assert "has no Xdebug" in failed["message"] and "php_xdebug" in failed["message"]
    assert "\n" not in failed["message"]
    assert not run.report.exists()  # the script was never started


def test_xdebug_2_is_refused(launched) -> None:
    run = launched(FAKE_XDEBUG="2.9.8")
    run.client.request("setBreakpoints", source={"path": str(run.script)}, breakpoints=[])
    failed = run.client.request("configurationDone", ok=False)
    assert "Xdebug 2.9.8" in failed["message"] and "Xdebug 3" in failed["message"]


def test_a_script_that_does_not_connect_says_so(launched) -> None:
    run = launched(FAKE_MODE="noconnect")
    run.start()
    run.client.event("exited", exitCode=3)
    run.client.event("terminated")
    assert "Xdebug did not connect" in run.client.output()


def test_disconnect_ends_the_script_and_what_it_started(launched) -> None:
    run = launched(FAKE_MODE="child")
    run.start()
    run.client.event("stopped")
    data = run.report_data()
    assert _alive(data["pid"]) and _alive(data["child"])
    run.client.request("disconnect")
    assert run.client.proc.wait(timeout=20) == 0
    assert _gone(data["pid"]) and _gone(data["child"])


@pytest.mark.skipif(
    not WINDOWS, reason="a Windows job object ends the children of a killed adapter"
)
def test_killing_the_adapter_takes_php_and_its_children_with_it(launched) -> None:
    run = launched(FAKE_MODE="child")
    run.start()
    run.client.event("stopped")
    data = run.report_data()
    run.client.proc.kill()  # the editor ends the adapter without letting it clean up
    assert _gone(data["pid"]) and _gone(data["child"])


# == review round: environment, limits, deadlines, defensive parsing ==========================
def test_the_probe_runs_quiet_whatever_the_sessions_environment_says(launched) -> None:
    """XDEBUG_MODE / XDEBUG_CONFIG / XDEBUG_SESSION of the environment (and php.ini's
    start_with_request) would make the probe connect to the adapter as a ghost request."""
    run = launched(
        FAKE_MODE="stop", XDEBUG_MODE="debug", XDEBUG_SESSION="1", XDEBUG_CONFIG="client_port=1"
    )
    run.start()
    stopped = run.client.event("stopped")
    assert not Path(str(run.report) + ".probe").exists()  # the probe saw a quiet environment
    run.client.request("continue", threadId=stopped["threadId"])
    run.client.event("terminated")


def test_a_bare_php_name_is_refused(launched) -> None:
    run = launched()
    run.client.request("setBreakpoints", source={"path": str(run.script)}, breakpoints=[])
    # a launch whose runtimeExecutable is not a full path: the pack's hook always makes it one
    other = DapClient()
    try:
        other.request("initialize")
        other.request("launch", program=str(run.script), runtimeExecutable="php", port=0)
        failed = other.request("configurationDone", ok=False)
        assert "full path" in failed["message"]
    finally:
        other.close()


@pytest.mark.skipif(not WINDOWS, reason="taskkill is Windows only")
def test_taskkill_is_started_by_its_full_system_path(tmp_path, monkeypatch) -> None:
    import asyncio

    from php.xdebug import procs

    monkeypatch.delenv("NoDefaultCurrentDirectoryInExePath", raising=False)
    (tmp_path / "taskkill.exe").write_bytes(b"not a program")  # planted in the "project"
    monkeypatch.chdir(tmp_path)
    started: list[str] = []
    real = asyncio.create_subprocess_exec

    async def record(*argv: str, **kw: Any) -> Any:
        started.append(argv[0])
        return await real(*argv, **kw)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", record)

    async def go() -> None:
        proc = await procs.spawn(
            [sys.executable, "-c", "import time; time.sleep(60)"], None, os.environ
        )
        await procs.kill_tree(proc)

    asyncio.run(go())
    taskkill = [a for a in started if "taskkill" in a.lower()]
    assert taskkill and all(os.path.isabs(a) for a in taskkill)
    assert taskkill[0].lower().endswith("system32\\taskkill.exe")


@pytest.mark.skipif(not WINDOWS, reason="taskkill is Windows only")
def test_the_hooks_kill_tree_uses_the_full_path_too(tmp_path, monkeypatch) -> None:
    import subprocess

    from php import hooks

    monkeypatch.delenv("NoDefaultCurrentDirectoryInExePath", raising=False)
    monkeypatch.chdir(tmp_path)
    seen: list[list[str]] = []
    real = subprocess.run
    monkeypatch.setattr(subprocess, "run", lambda argv, **kw: seen.append(argv) or real(argv, **kw))
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    hooks._kill_tree(proc)
    proc.wait(timeout=10)
    assert os.path.isabs(seen[0][0]) and seen[0][0].lower().endswith("taskkill.exe")


def test_a_request_before_configuration_done_waits_for_the_breakpoints(session) -> None:
    s = session()
    peer = s.connect()  # the script is faster than the editor
    time.sleep(0.3)
    assert peer.seen == []  # held: not even the features are set yet
    s.configure(3)
    names = []
    while not names or names[-1] != "run":
        names.append(peer.next_command().name)
    assert "breakpoint_set" in names  # the breakpoints are set before the script goes on


def test_the_first_packet_has_one_overall_deadline(session) -> None:
    s = session(env=dict(os.environ, PHP_XDEBUG_INIT_SECONDS="1"))
    s.configure()
    peer = FakeXdebug(s.port, s.uri(), init=False)
    data = init_packet(s.uri())
    started = time.monotonic()
    for byte in data:  # a byte every 0.3 s: each read is in time, the whole is not
        if peer.closed.is_set():
            break
        try:
            peer.send_raw(bytes([byte]))
        except OSError:
            break
        time.sleep(0.3)
    assert peer.closed.wait(10) and time.monotonic() - started < 8
    assert "no <init> in time" in _wait_output(s, "no <init> in time")


def test_a_setup_that_is_never_answered_ends_the_connection(session) -> None:
    s = session(env=dict(os.environ, PHP_XDEBUG_SETUP_SECONDS="1"))
    s.configure()
    peer = s.connect()
    peer.handlers.pop("feature_set")
    assert peer.closed.wait(10)


def test_a_long_script_name_is_cut_in_the_thread_name(session) -> None:
    s = session()
    s.configure()
    peer = FakeXdebug(s.port, "file:///srv/" + "n" * 5000 + ".php")
    peer.next_command("run")
    name = s.client.request("threads")["threads"][0]["name"]
    assert len(name) < 100


def test_malformed_peer_data_drops_the_connection_or_the_frame_only(session) -> None:
    s = session()
    s.configure()
    peer = s.connect()
    peer.handlers["stack_get"] = lambda c: (
        '<stack level="x" filename="file:///a.php" lineno="1" where="bad"/>'
        '<stack level="1" filename="file:///a.php" lineno="y" where="bad"/>'
        f'<stack level="2" filename="file://[::1" lineno="4" where="odd"/>'
        f'<stack level="3" filename="{s.uri()}" lineno="5" where="good"/>'
    )
    _, thread = _run_to_break(s, peer)
    frames = s.client.request("stackTrace", threadId=thread)["stackFrames"]
    assert [f["name"] for f in frames] == ["odd", "good"]  # a bad frame is skipped
    assert "path" not in frames[0]["source"]
    again = s.connect()
    again.next_command("run")
    again.send_raw(packet('<response command="run" transaction_id="²"/>'))
    assert again.closed.wait(15)
    assert "dropped" in _wait_output(s, "dropped")
    assert not [t for t in s.client.request("threads")["threads"] if t["name"].startswith("?")]


def test_a_hover_never_runs_code_but_watch_and_console_may(session) -> None:
    s = session()
    s.configure()
    peer = s.connect()
    _frames(peer, s, ("f", 3, None))
    peer.handlers["property_get"] = lambda c: '<error code="300"><message>no such</message></error>'
    peer.handlers["eval"] = lambda c: prop("", "int", "1")
    _, thread = _run_to_break(s, peer)
    frame = s.client.request("stackTrace", threadId=thread)["stackFrames"][0]["id"]
    with pytest.raises(DapError):
        s.client.request("evaluate", expression="$o->magic", frameId=frame, context="hover")
    assert "eval" not in [c.name for c in peer.seen]
    got = s.client.request("evaluate", expression="$o->magic", frameId=frame, context="watch")
    assert got["result"] == "1" and "eval" in [c.name for c in peer.seen]


def test_a_frame_handle_is_not_a_variables_reference(session) -> None:
    s = session()
    s.configure()
    peer = s.connect()
    _frames(peer, s, ("f", 3, None))
    _, thread = _run_to_break(s, peer)
    frame = s.client.request("stackTrace", threadId=thread)["stackFrames"][0]["id"]
    with pytest.raises(DapError, match="members"):
        s.client.request("variables", variablesReference=frame)


def test_breakpoint_changes_for_a_script_that_just_ended_are_not_errors(session) -> None:
    s = session()
    s.configure(3)
    peer = s.connect()
    _frames(peer, s, ("f", 3, None))
    _run_to_break(s, peer)
    peer.close()
    for _ in range(5):
        s.client.request(
            "setBreakpoints", source={"path": str(s.script)}, breakpoints=[{"line": 4}]
        )
    s.client.request("disconnect")
    s.client.proc.wait(timeout=20)
    time.sleep(0.2)
    assert b"Traceback" not in s.client.stderr


def test_at_most_64_connections_are_held(session) -> None:
    s = session()
    s.configure()
    held = [FakeXdebug(s.port, s.uri(), init=False) for _ in range(64)]
    time.sleep(0.5)
    extra = FakeXdebug(s.port, s.uri(), init=False)
    assert extra.closed.wait(15)
    assert "refused" in _wait_output(s, "refused")
    assert not any(h.closed.is_set() for h in held)
    for h in held:
        h.close()


def test_listening_on_every_interface_still_tells_php_to_use_loopback(session) -> None:
    s = session(hostname="0.0.0.0")
    s.configure()
    assert "0.0.0.0" in s.client.output() and "client_host=127.0.0.1" in s.client.output()
    socket.create_connection(("127.0.0.1", s.port), timeout=5).close()


def test_localhost_is_one_address_and_php_gets_exactly_that_one(launched) -> None:
    run = launched(FAKE_MODE="stop", _hostname="localhost")
    run.start()
    run.client.event("stopped")
    flags = run.report_data()["argv"]
    assert "-dxdebug.client_host=127.0.0.1" in flags  # IPv4 first, never "localhost"


@pytest.mark.skipif(not WINDOWS, reason="SO_EXCLUSIVEADDRUSE is Windows only")
def test_nobody_can_share_the_port_on_windows(session) -> None:
    s = session()
    s.configure()
    other = socket.socket()
    other.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)  # lets a program steal a port
    try:
        with pytest.raises(OSError):
            other.bind(("127.0.0.1", s.port))
    finally:
        other.close()


def test_configuration_done_does_not_hold_up_disconnect(launched) -> None:
    run = launched(FAKE_PROBE_SLEEP="30")
    run.client.request("setBreakpoints", source={"path": str(run.script)}, breakpoints=[])
    run.client.send("configurationDone")  # the probe takes 30 s
    time.sleep(1)
    started = time.monotonic()
    run.client.send("disconnect")
    assert run.client.proc.wait(timeout=20) == 0
    assert time.monotonic() - started < 15
    assert not run.report.exists()  # PHP was never started


# == limits of DBGp packets ====================================================================
def test_packets_and_what_they_hold_are_bounded() -> None:
    from php.xdebug import dbgp

    assert dbgp.MAX_PACKET_BYTES <= 16 * 1024 * 1024
    many = "<r>" + "<a/>" * (dbgp.MAX_ELEMENTS + 1) + "</r>"
    with pytest.raises(dbgp.PacketTooLarge, match="elements"):
        dbgp.PacketParser().feed(packet(many))
    budget = dbgp.Budget(limit=100)
    one, two = dbgp.PacketParser(budget), dbgp.PacketParser(budget)
    assert one.feed(b"500\0" + b"x" * 60) == []  # a packet that is still arriving
    with pytest.raises(dbgp.PacketTooLarge, match="at once"):
        two.feed(b"500\0" + b"x" * 60)
    assert budget.used == 64
    one.release()
    assert budget.used == 0
    assert two.feed(b"500\0" + b"x" * 60) == []  # room again
