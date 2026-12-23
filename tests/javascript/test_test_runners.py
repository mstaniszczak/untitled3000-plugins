"""Jest and Vitest under the pack's Node debugger: the configurations the pack offers, and (with
``JS_TEST_TOOLS``) a breakpoint in a test and in the code it tests stopping for real.

``JS_TEST_TOOLS`` is a folder with ``node_modules`` that holds ``jest`` and ``vitest`` (made with
``npm install jest vitest`` in it); nothing there is changed, it is copied into the test's
project. Without it, or without Node.js 18+, the real-tool tests are skipped.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from untitled3000.core.jsonc import loads

from .dap_client import DapClient
from .node_env import NODE

FOLDER = Path(__file__).resolve().parents[2] / "javascript"
TOOLS = os.environ.get("JS_TEST_TOOLS", "")
MODULES = Path(TOOLS) / "node_modules" if TOOLS else None
real = pytest.mark.skipif(
    not NODE or not (MODULES and (MODULES / "jest").is_dir() and (MODULES / "vitest").is_dir()),
    reason="no Node.js 18+ or no JS_TEST_TOOLS folder with jest and vitest",
)

CODE = "function add(a, b) {\n  const s = a + b;\n  return s;\n}\nmodule.exports = { add };\n"
JEST_TEST = (
    'const { add } = require("./math");\n'
    'test("adds", () => {\n  const r = add(1, 2);\n  expect(r).toBe(3);\n});\n'
)
VITEST_TEST = (
    'import { test, expect } from "vitest";\nimport { createRequire } from "node:module";\n'
    'const { add } = createRequire(import.meta.url)("./math.js");\n'
    'test("adds", () => {\n  const r = add(1, 2);\n  expect(r).toBe(3);\n});\n'
)


def _manifest_templates() -> list[dict[str, Any]]:
    data = json.loads((FOLDER / "plugin.json").read_text(encoding="utf-8"))
    return data["contributes"]["debuggers"][0]["launch_templates"]


def _starter() -> list[dict[str, Any]]:
    return loads("[" + (FOLDER / "starter.jsonc").read_text(encoding="utf-8") + "]")


def _by_name(configs: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {c["name"]: c for c in configs}


def test_the_jest_launch_configuration() -> None:
    jest = _by_name(_manifest_templates())["Jest: Current File"]
    assert jest.get("request", "launch") == "launch"
    assert jest["program"] == "${workspaceFolder}/node_modules/jest/bin/jest.js"
    # one process (the debugger follows no workers); the path is a path, not a regex pattern
    assert jest["args"] == ["--runInBand", "--testTimeout=3600000", "--runTestsByPath", "${file}"]
    assert jest["cwd"] == "${workspaceFolder}"


def test_the_vitest_configuration_attaches_to_the_workers_inspector() -> None:
    vitest = _by_name(_manifest_templates())["Vitest: Attach to Test Worker"]
    assert vitest["request"] == "attach" and vitest["port"] == 9229


def test_the_starter_file_offers_the_same_configurations() -> None:
    starter = _by_name(_starter())
    for name, template in _by_name(_manifest_templates()).items():
        assert name in starter, name
        for key, value in template.items():
            assert starter[name][key] == value, (name, key)
        assert starter[name]["type"] == "node"
    assert list(starter) == list(_by_name(_manifest_templates()))


def test_the_readme_no_longer_says_the_runners_are_unsupported() -> None:
    text = (FOLDER / "README.md").read_text(encoding="utf-8")
    assert "Not supported: Jest" not in text
    assert "Jest: Current File" in text and "Vitest: Attach to Test Worker" in text


# -- real tools ----------------------------------------------------------------------------------
@pytest.fixture
def project(tmp_path: Path) -> Path:
    assert MODULES is not None
    root = tmp_path / "shop app"
    (root / "src").mkdir(parents=True)
    shutil.copytree(MODULES, root / "node_modules", symlinks=True)
    (root / "package.json").write_text('{"name": "shop"}', encoding="utf-8")
    (root / "src" / "math.js").write_text(CODE, encoding="utf-8")
    (root / "src" / "math.test.js").write_text(JEST_TEST, encoding="utf-8")
    (root / "src" / "vmath.test.mjs").write_text(VITEST_TEST, encoding="utf-8")
    return root


@pytest.fixture
def dap() -> Iterator[DapClient]:
    client = DapClient()
    yield client
    client.close()


def _stops(dap: DapClient, count: int) -> list[tuple[str, int]]:
    """The (file name, line) of the next ``count`` stops; each is resumed."""
    seen: list[tuple[str, int]] = []
    for _ in range(count):
        dap.event("stopped", timeout=60)
        top = dap.request("stackTrace", threadId=1)["stackFrames"][0]
        seen.append((Path(top["source"]["path"]).name, top["line"]))
        dap.request("continue", threadId=1)
    return seen


def _breakpoints(dap: DapClient, where: dict[Path, int]) -> None:
    for path, line in where.items():
        got = dap.request(
            "setBreakpoints", source={"path": str(path)}, breakpoints=[{"line": line}]
        )
        assert got["breakpoints"][0]["verified"], got


@real
def test_real_jest_stops_in_the_test_and_in_the_code(dap: DapClient, project: Path) -> None:
    config = _by_name(_manifest_templates())["Jest: Current File"]
    test_file = project / "src" / "math.test.js"
    values = {"${workspaceFolder}": str(project), "${file}": str(test_file)}

    def fill(text: str) -> str:
        for key, value in values.items():
            text = text.replace(key, value)
        return text

    dap.request("initialize", adapterID="node")
    dap.request(
        "launch",
        program=fill(config["program"]),
        args=[fill(a) for a in config["args"]],
        cwd=fill(config["cwd"]),
        runtimeExecutable=NODE,
    )
    dap.event("initialized")
    _breakpoints(dap, {test_file: 3, project / "src" / "math.js": 2})
    dap.request("configurationDone")
    assert _stops(dap, 2) == [("math.test.js", 3), ("math.js", 2)]
    dap.event("terminated", timeout=60)
    assert "1 passed" in dap.output()


@real
def test_real_jest_async_test_held_at_a_breakpoint_still_passes(
    dap: DapClient, project: Path
) -> None:
    """Held longer than Jest's default 5 s test timeout, an async test passes after continue."""
    config = _by_name(_manifest_templates())["Jest: Current File"]
    slow = project / "src" / "slow.test.js"
    slow.write_text(
        'test("slow", async () => {\n  await new Promise((r) => setTimeout(r, 10));\n'
        "  const x = 1;\n  await new Promise((r) => setTimeout(r, 10));\n"
        "  expect(x).toBe(1);\n});\n",
        encoding="utf-8",
    )
    args = [a.replace("${file}", str(slow)) for a in config["args"]]
    dap.request("initialize", adapterID="node")
    dap.request("launch", program=str(project / "node_modules/jest/bin/jest.js"), args=args,
                cwd=str(project), runtimeExecutable=NODE)  # fmt: skip
    dap.event("initialized")
    _breakpoints(dap, {slow: 4})
    dap.request("configurationDone")
    dap.event("stopped", timeout=60)
    time.sleep(6)
    dap.request("continue", threadId=1)
    dap.event("terminated", timeout=60)
    assert "1 passed" in dap.output(), dap.output()


def _free_port() -> int:
    with contextlib.closing(socket.socket()) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _kill_tree(proc: subprocess.Popen[bytes]) -> None:
    """End ``proc`` and everything it started (the forked worker holds the inspector port)."""
    if proc.poll() is None or sys.platform == "win32":
        if sys.platform == "win32":
            taskkill = (
                Path(os.environ.get("SYSTEMROOT", r"C:\Windows")) / "System32" / "taskkill.exe"
            )
            subprocess.run(
                [str(taskkill), "/F", "/T", "/PID", str(proc.pid)],
                capture_output=True,
                check=False,
                timeout=30,
            )
        else:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(proc.pid, signal.SIGKILL)
    proc.wait(timeout=30)


@contextlib.contextmanager
def _vitest_waiting_for_a_debugger(project: Path, test_file: Path) -> Iterator[int]:
    """Vitest started the way the README says (``--inspectBrk``, no timeouts); yields the port
    once its inspector listens. The whole process tree ends with the block."""
    port = _free_port()
    log = project / "vitest.log"
    with log.open("wb") as out:
        vitest = subprocess.Popen(
            [
                NODE,
                str(project / "node_modules" / "vitest" / "vitest.mjs"),
                "run",
                f"--inspectBrk=127.0.0.1:{port}",
                "--no-file-parallelism",
                "--testTimeout=0",
                "--hookTimeout=0",
                str(test_file),
            ],
            cwd=project,
            stdout=out,
            stderr=subprocess.STDOUT,
            creationflags=0x08000000 if sys.platform == "win32" else 0,
            start_new_session=sys.platform != "win32",
        )
    try:
        deadline = time.monotonic() + 60
        while "Debugger listening" not in log.read_text(errors="replace"):
            assert vitest.poll() is None and time.monotonic() < deadline, log.read_text()
            time.sleep(0.2)
        yield port
        assert vitest.wait(timeout=60) == 0, re.sub(r"\s+", " ", log.read_text(errors="replace"))
    finally:
        _kill_tree(vitest)


@real
def test_real_vitest_stops_in_the_test_and_in_the_code_when_attached(
    dap: DapClient, project: Path
) -> None:
    test_file = project / "src" / "vmath.test.mjs"
    with _vitest_waiting_for_a_debugger(project, test_file) as port:
        dap.request("initialize", adapterID="node")
        dap.request("attach", port=port, cwd=str(project))
        dap.event("initialized")
        _breakpoints(dap, {test_file: 5, project / "src" / "math.js": 2})
        dap.request("configurationDone")
        # the first stop is Vitest's own --inspectBrk, on the worker's first line
        stops = _stops(dap, 3)
        assert stops[1:] == [("vmath.test.mjs", 5), ("math.js", 2)], stops


@real
def test_real_vitest_hook_held_at_a_breakpoint_for_longer_than_its_timeout_passes(
    dap: DapClient, project: Path
) -> None:
    """Vitest's hook timeout is 10 s: held longer in a beforeEach, the test still passes."""
    test_file = project / "src" / "hook.test.mjs"
    test_file.write_text(
        'import { test, expect, beforeEach } from "vitest";\n'
        "let n = 0;\n"
        "beforeEach(async () => {\n"
        "  n += 1;\n"
        "  await new Promise((r) => setTimeout(r, 50));\n"
        "});\n"
        'test("hooked", () => {\n  expect(n).toBe(1);\n});\n',
        encoding="utf-8",
    )
    with _vitest_waiting_for_a_debugger(project, test_file) as port:
        dap.request("initialize", adapterID="node")
        dap.request("attach", port=port, cwd=str(project))
        dap.event("initialized")
        _breakpoints(dap, {test_file: 4})
        dap.request("configurationDone")
        dap.event("stopped", timeout=60)  # Vitest's own --inspectBrk
        dap.request("continue", threadId=1)
        dap.event("stopped", timeout=60)  # the breakpoint in the beforeEach
        time.sleep(12)
        dap.request("continue", threadId=1)
