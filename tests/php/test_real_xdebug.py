"""The Xdebug adapter against a real PHP with Xdebug 3. Skipped unless these are set:

* ``PHP_XDEBUG_PHP``: the ``php`` executable (with the Xdebug extension configured);
* ``PHP_XDEBUG_INI_DIR`` (optional): a folder with a ``php.ini`` loading Xdebug (``PHPRC``);
* ``PHP_XDEBUG_DEMO`` (optional): a Symfony project (``bin/console``, ``public/index.php``,
  ``vendor``) for the console and web request cases.

Nothing is installed or changed there; PHP processes started here end with their test."""

from __future__ import annotations

import os
import re
import socket
import subprocess
import sys
import time
import urllib.request
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from .dap_client import DapClient

PHP = os.environ.get("PHP_XDEBUG_PHP", "")
INI_DIR = os.environ.get("PHP_XDEBUG_INI_DIR", "")
DEMO = os.environ.get("PHP_XDEBUG_DEMO", "")
pytestmark = pytest.mark.skipif(not PHP or not Path(PHP).is_file(), reason="no PHP with Xdebug")
needs_demo = pytest.mark.skipif(
    not DEMO or not (Path(DEMO) / "vendor").is_dir(), reason="no Symfony demo project"
)

SCRIPT = """<?php
function add(int $a, int $b): int {
    $sum = $a + $b;
    return $sum;
}
class User {
    public string $name = "Zażółć";
    public array $tags = ['a', 'b'];
    public ?User $friend = null;
}
$u = new User();
$u->friend = new User();
$total = 0;
for ($i = 0; $i < 5; $i++) {
    $total = add($total, $i);
}
echo "total=$total\\n";
throw new RuntimeException("boom ż");
"""


INI_OVERRIDE: list[str] = []  # a PHPRC for one test (see ``start_with_request_yes``)


def _env(**extra: str) -> dict[str, str]:
    env = dict(os.environ)
    if INI_DIR:
        env["PHPRC"] = INI_DIR
    if INI_OVERRIDE:
        env["PHPRC"] = INI_OVERRIDE[-1]
    env.update(extra)
    return env


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "projekty żółte" / "demo sklep"
    root.mkdir(parents=True)
    (root / "run.php").write_text(SCRIPT, encoding="utf-8")
    (root / "loop.php").write_text("<?php\nwhile (true) { usleep(1000); }\n", encoding="utf-8")
    return root


class Real:
    def __init__(self, root: Path, program: str | None = "run.php", **launch: Any) -> None:
        self.root = root
        self.script = str(root / "run.php")
        self.client = DapClient(_env())
        self.client.request("initialize")
        arguments: dict[str, Any] = {
            "request": "launch",
            "cwd": str(root),
            "projectRoot": str(root),
            "runtimeExecutable": PHP,
            **launch,
        }
        if program:
            arguments["program"] = str(root / program)
        else:
            arguments["port"] = 0
        self.client.request("launch", **arguments)
        self.client.event("initialized")

    def breakpoints(self, path: str | None = None, *lines: Any) -> list[dict[str, Any]]:
        spec = [x if isinstance(x, dict) else {"line": x} for x in lines]
        return self.client.request(
            "setBreakpoints", source={"path": path or self.script}, breakpoints=spec
        )["breakpoints"]

    def start(self) -> None:
        self.client.request("configurationDone")

    def stop(self) -> dict[str, Any]:
        return self.client.event("stopped", timeout=30)

    def top(self, thread: int) -> dict[str, Any]:
        return self.client.request("stackTrace", threadId=thread)["stackFrames"][0]

    def variables(self, thread: int, scope: int = 0) -> dict[str, dict[str, Any]]:
        frame = self.top(thread)
        scopes = self.client.request("scopes", frameId=frame["id"])["scopes"]
        got = self.client.request(
            "variables", variablesReference=scopes[scope]["variablesReference"]
        )
        return {v["name"]: v for v in got["variables"]}


@pytest.fixture
def real(project: Path) -> Iterator[Any]:
    made: list[Real] = []

    def make(program: str | None = "run.php", **launch: Any) -> Real:
        r = Real(project, program, **launch)
        made.append(r)
        return r

    yield make
    for r in made:
        r.client.close()


def test_a_breakpoint_stops_and_shows_variables_with_non_ascii_values(real) -> None:
    r = real()
    r.breakpoints(None, 3)
    r.start()
    stopped = r.stop()
    top = r.top(stopped["threadId"])
    assert (top["name"], top["line"]) == ("add", 3)
    assert top["source"]["path"].lower() == str(Path(r.script)).lower()
    values = r.variables(stopped["threadId"])
    assert values["$a"]["value"] == "0" and values["$b"]["value"] == "0"
    r.client.request("continue", threadId=stopped["threadId"])
    stopped = r.stop()
    assert r.variables(stopped["threadId"])["$a"]["value"] == "0"  # total after the first add
    assert r.variables(stopped["threadId"])["$b"]["value"] == "1"
    r.client.request("setBreakpoints", source={"path": r.script}, breakpoints=[])
    r.client.request("continue", threadId=stopped["threadId"])
    r.client.event("terminated", timeout=30)
    assert "total=10" in r.client.output()


def test_step_over_into_and_out(real) -> None:
    r = real()
    r.breakpoints(None, 15)
    r.start()
    thread = r.stop()["threadId"]
    r.client.request("stepIn", threadId=thread)
    assert r.stop()["reason"] == "step" and r.top(thread)["name"] == "add"
    r.client.request("next", threadId=thread)
    r.stop()
    assert r.top(thread)["line"] == 4
    r.client.request("stepOut", threadId=thread)
    r.stop()
    top = r.top(thread)
    assert top["name"] == "{main}" and top["line"] in (14, 15, 16)


def test_objects_arrays_and_evaluate(real) -> None:
    r = real()
    r.breakpoints(None, 17)
    r.start()
    thread = r.stop()["threadId"]
    values = r.variables(thread)
    user = values["$u"]
    assert user["value"] == "User" and user["variablesReference"]
    members = {
        v["name"]: v
        for v in r.client.request("variables", variablesReference=user["variablesReference"])[
            "variables"
        ]
    }
    assert members["name"]["value"] == '"Zażółć"'
    assert members["tags"]["value"] == "array(2)" and members["tags"]["variablesReference"]
    tags = r.client.request("variables", variablesReference=members["tags"]["variablesReference"])
    assert [v["value"] for v in tags["variables"]] == ['"a"', '"b"']
    frame = r.top(thread)["id"]
    assert r.client.request("evaluate", expression="$total * 2", frameId=frame)["result"] == "20"
    assert (
        r.client.request("evaluate", expression="$u->name", frameId=frame)["result"] == '"Zażółć"'
    )
    hover = r.client.request("evaluate", expression="$u->friend", frameId=frame, context="hover")
    assert hover["result"] == "User" and hover["variablesReference"]


def test_conditional_breakpoint_hit_count_and_logpoint(real) -> None:
    r = real()
    r.breakpoints(None, {"line": 15, "condition": "$i == 3"})
    r.start()
    thread = r.stop()["threadId"]
    assert r.variables(thread)["$i"]["value"] == "3"
    r.client.request("disconnect")

    again = real()
    again.breakpoints(None, {"line": 15, "logMessage": "i={$i} total={$total}"})
    again.start()
    again.client.event("terminated", timeout=30)
    out = again.client.output()
    assert "i=0 total=0\n" in out and "i=4 total=6\n" in out and out.count("i=") == 5

    hits = real()
    hits.breakpoints(None, {"line": 15, "hitCondition": "3"})
    hits.start()
    thread = hits.stop()["threadId"]
    assert hits.variables(thread)["$i"]["value"] == "2"  # the third time


def test_an_uncaught_exception_stops_with_its_message(real) -> None:
    r = real()
    r.client.request("setExceptionBreakpoints", filters=["Error", "Exception"])
    r.start()
    stopped = r.stop()
    assert stopped["reason"] == "exception" and "RuntimeException" in stopped["description"]
    assert "boom ż" in stopped["description"]
    info = r.client.request("exceptionInfo", threadId=stopped["threadId"])
    assert info["exceptionId"] == "RuntimeException"


def test_stopping_during_a_run_ends_php(real) -> None:
    r = real("loop.php")
    r.start()
    pid = r.client.event("process")["systemProcessId"]
    time.sleep(1)  # the loop is running: Xdebug cannot be asked anything
    r.client.request("disconnect")
    assert r.client.proc.wait(timeout=20) == 0
    from .test_xdebug_bridge import _gone

    assert _gone(pid)


def test_run_without_debugging_runs_the_script_plainly(real) -> None:
    r = real(noDebug=True)
    r.start()
    r.client.event("terminated", timeout=30)
    assert "total=10" in r.client.output()


def test_a_listening_session_debugs_a_script_php_runs_itself(real, project) -> None:
    r = real(None)
    r.breakpoints(None, 3)
    r.start()
    port = int(re.search(r"127\.0\.0\.1:(\d+)", r.client.output()).group(1))  # type: ignore[union-attr]
    proc = subprocess.Popen(
        [PHP, "run.php"],
        cwd=project,
        env=_env(XDEBUG_MODE="debug", XDEBUG_SESSION="1", XDEBUG_CONFIG=f"client_port={port}"),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=0x08000000 if sys.platform == "win32" else 0,
    )
    try:
        thread = r.stop()["threadId"]
        assert r.top(thread)["name"] == "add"
        r.client.request("setBreakpoints", source={"path": r.script}, breakpoints=[])
        r.client.request("continue", threadId=thread)
        r.client.event("thread", reason="exited", timeout=30)
        assert proc.wait(timeout=30) in (0, 255)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=10)


@needs_demo
def test_bin_console_in_listen_mode(real, tmp_path) -> None:
    demo = Path(DEMO)
    r = real(None, cwd=str(demo), projectRoot=str(demo))
    console = str(demo / "bin" / "console")
    r.breakpoints(console, 15)
    r.start()
    port = int(re.search(r"127\.0\.0\.1:(\d+)", r.client.output()).group(1))  # type: ignore[union-attr]
    proc = subprocess.Popen(
        [PHP, "bin/console", "list", "--no-ansi"],
        cwd=demo,
        env=_env(XDEBUG_MODE="debug", XDEBUG_SESSION="1", XDEBUG_CONFIG=f"client_port={port}"),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=0x08000000 if sys.platform == "win32" else 0,
    )
    try:
        thread = r.stop()["threadId"]
        top = r.top(thread)
        assert top["line"] == 15 and top["source"]["path"].lower() == console.lower()
        r.client.request("setBreakpoints", source={"path": console}, breakpoints=[])
        r.client.request("continue", threadId=thread)
        assert proc.wait(timeout=120) == 0
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=10)


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@needs_demo
def test_a_web_request_through_the_built_in_server(real) -> None:
    demo = Path(DEMO)
    r = real(None, cwd=str(demo), projectRoot=str(demo))
    index = str(demo / "public" / "index.php")
    r.breakpoints(index, 8)
    r.start()
    port = int(re.search(r"127\.0\.0\.1:(\d+)", r.client.output()).group(1))  # type: ignore[union-attr]
    http = _free_port()
    server = subprocess.Popen(
        [PHP, "-S", f"127.0.0.1:{http}", "-t", "public"],
        cwd=demo,
        env=_env(XDEBUG_MODE="debug", XDEBUG_CONFIG=f"client_port={port}"),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=0x08000000 if sys.platform == "win32" else 0,
    )
    try:
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:  # the server is up when the port accepts
            try:
                socket.create_connection(("127.0.0.1", http), timeout=1).close()
                break
            except OSError:
                time.sleep(0.1)
        request = urllib.request.Request(
            f"http://127.0.0.1:{http}/", headers={"Cookie": "XDEBUG_SESSION=1"}
        )
        answers: list[object] = []

        import threading

        def fetch() -> None:
            try:
                answers.append(urllib.request.urlopen(request, timeout=60).status)
            except Exception as e:  # a 404 / 500 of the demo is fine: it was reached
                answers.append(getattr(e, "code", str(e)))

        t = threading.Thread(target=fetch, daemon=True)
        t.start()
        thread = r.stop()["threadId"]
        top = r.top(thread)
        assert top["line"] == 8 and top["source"]["path"].lower() == index.lower()
        r.client.request("setBreakpoints", source={"path": index}, breakpoints=[])
        r.client.request("continue", threadId=thread)
        t.join(60)
        assert answers
    finally:
        subprocess.run(
            ["taskkill", "/PID", str(server.pid), "/T", "/F"], capture_output=True, check=False
        ) if sys.platform == "win32" else server.kill()
        server.wait(timeout=10)


@pytest.fixture
def start_with_request_yes(tmp_path: Path) -> Iterator[None]:
    """php.ini says ``xdebug.start_with_request=yes``, as on many machines: every PHP run (also
    ``php -r`` and the adapter's probe) wants to connect to the IDE."""
    if not INI_DIR:
        pytest.skip("needs PHP_XDEBUG_INI_DIR (a php.ini to copy)")
    folder = tmp_path / "ini"
    folder.mkdir()
    text = (Path(INI_DIR) / "php.ini").read_text(encoding="utf-8", errors="replace")
    text = re.sub(r"xdebug\.start_with_request\s*=\s*\w+", "xdebug.start_with_request=yes", text)
    assert "start_with_request=yes" in text
    (folder / "php.ini").write_text(text, encoding="utf-8")
    INI_OVERRIDE.append(str(folder))
    yield
    INI_OVERRIDE.pop()


@pytest.mark.parametrize("entry", [False, True])
def test_f5_with_start_with_request_yes_in_php_ini(real, start_with_request_yes, entry) -> None:
    r = real(stopOnEntry=entry)
    r.breakpoints(None, 3)
    r.start()
    started = time.monotonic()
    stopped = r.stop()
    if entry:
        assert stopped["reason"] == "entry"
        r.client.request("continue", threadId=stopped["threadId"])
        stopped = r.stop()
    assert time.monotonic() - started < 15  # the probe did not run as a request and hang
    assert r.top(stopped["threadId"])["name"] == "add"
    assert len(r.client.request("threads")["threads"]) == 1  # one request, no ghost
    r.client.request("setBreakpoints", source={"path": r.script}, breakpoints=[])
    r.client.request("continue", threadId=stopped["threadId"])
    r.client.event("terminated", timeout=30)
    assert "has no Xdebug" not in r.client.output()
