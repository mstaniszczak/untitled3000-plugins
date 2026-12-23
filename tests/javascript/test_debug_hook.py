"""The adapter start hook (javascript/debug.py): the program, the Node lookup and its messages,
the checks of the configuration keys."""

from __future__ import annotations

import os
import shutil
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest
from untitled3000 import api

from javascript import debug
from javascript.debug import adapter_start, find_node, node_not_found, node_too_old

IS_WINDOWS = sys.platform == "win32"
OS: api.OsName = "windows" if IS_WINDOWS else "linux"
PLUGIN_DIR = Path(__file__).resolve().parents[2] / "javascript"


def _node(folder: Path, name: str = "node") -> str:
    folder.mkdir(parents=True, exist_ok=True)
    p = folder / (name + (".exe" if IS_WINDOWS else ""))
    p.write_bytes(b"")
    p.chmod(0o755)
    return str(p)


def _start(
    arguments: Mapping[str, Any],
    *,
    request: str = "launch",
    root: Path | None = None,
    settings: Mapping[str, Any] | None = None,
    trusted: bool = True,
    stop_on_entry: bool = False,
) -> api.AdapterStart:
    return api.AdapterStart(
        type="node",
        label="Node.js",
        plugin="javascript",
        request=request,  # type: ignore[arg-type]
        arguments={"name": "x", "type": "node", "request": request, **arguments},
        command=("python", "node_bridge.py"),
        transport="stdio",
        port=None,
        root=root,
        trusted=trusted,
        stop_on_entry=stop_on_entry,
        pack_settings=dict(settings or {}),
        plugin_dir=PLUGIN_DIR,
        os=OS,
        file=None,
    )


def _args(start: api.AdapterStart) -> dict[str, Any]:
    launch = adapter_start(start)
    assert launch is not None
    return dict(launch.arguments)


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "projekt żółty"
    (root / "src").mkdir(parents=True)
    (root / "src" / "run.js").write_text("1\n", encoding="utf-8")
    return root


@pytest.fixture(autouse=True)
def _version(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(debug, "node_version", lambda *_a: (22, 1, 0))


def test_a_program_is_made_absolute_and_node_is_found_by_the_launch_key(
    project: Path, tmp_path: Path
) -> None:
    node = _node(tmp_path / "tools" / "node js")
    got = _args(
        _start({"program": "src/run.js", "runtimeExecutable": node, "args": ["-v"]}, root=project)
    )
    assert got["program"] == str(project / "src" / "run.js")
    assert got["runtimeExecutable"] == node and got["args"] == ["-v"]
    assert got["cwd"] == str(project) and got["stopOnEntry"] is False


def test_the_setting_is_used_when_the_key_is_not_given(project: Path, tmp_path: Path) -> None:
    node = _node(tmp_path / "bin")
    got = _args(_start({"program": "src/run.js"}, root=project, settings={debug.SETTING: node}))
    assert got["runtimeExecutable"] == node


def test_node_is_looked_up_on_path_in_absolute_folders_only(
    project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    node = _node(tmp_path / "real")
    _node(project, "node")  # a node in the project folder must not be found by its bare name
    env = {"PATH": os.pathsep.join(["", ".", "bin", str(tmp_path / "real")])}
    assert find_node("node", project, env, OS, trusted=True) == node
    assert (
        find_node("node", project, {"PATH": os.pathsep.join(["", "."])}, OS, trusted=True) is None
    )
    assert find_node("node", project, {"PATH": ""}, OS, trusted=True) is None


def test_a_node_inside_the_project_needs_a_trusted_folder(project: Path) -> None:
    _node(project / "bin")
    assert find_node("bin/node", project, {}, OS, trusted=True)
    with pytest.raises(api.HookError, match="trusted"):
        find_node("bin/node", project, {}, OS, trusted=False)


def test_the_messages(project: Path) -> None:
    with pytest.raises(api.HookError, match=r"Node\.js not found.*nonexistent"):
        adapter_start(
            _start(
                {"program": "src/run.js", "runtimeExecutable": "/nonexistent/node"}, root=project
            )
        )
    assert "PATH" in node_not_found(None, "", "windows") and "node.exe" in node_not_found(
        None, "", "windows"
    )
    assert "too old" in node_too_old((16, 20, 0), "node") and "16.20.0" in node_too_old(
        (16, 20, 0), "node"
    )
    assert "does not report" in node_too_old(None, "x")


def test_an_old_node_is_one_message(
    project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    node = _node(tmp_path / "bin")
    monkeypatch.setattr(debug, "node_version", lambda *_a: (16, 20, 2))
    with pytest.raises(api.HookError, match=r"16\.20\.2 is too old"):
        adapter_start(_start({"program": "src/run.js", "runtimeExecutable": node}, root=project))
    monkeypatch.setattr(debug, "node_version", lambda *_a: None)
    with pytest.raises(api.HookError, match="does not report"):
        adapter_start(_start({"program": "src/run.js", "runtimeExecutable": node}, root=project))


@pytest.mark.parametrize(
    ("arguments", "text"),
    [
        ({}, 'needs a "program"'),
        ({"program": "src/missing.js"}, "program not found"),
        ({"program": "src/run.js", "args": "x"}, '"args" must be a list'),
        ({"program": "src/run.js", "runtimeArgs": [1]}, '"runtimeArgs" must be a list'),
        ({"program": "src/run.js", "runtimeArgs": ["--inspect-brk=9229"]}, "remove it"),
        ({"program": "src/run.js", "runtimeArgs": ["--inspect"]}, "remove it"),
        ({"program": "src/run.js", "env": {"A": 1}}, '"env" must be'),
        ({"program": "src/run.js", "stopOnEntry": "yes"}, '"stopOnEntry" must be'),
        ({"program": 5}, '"program" must be a string'),
    ],
)
def test_a_wrong_key_is_a_message_naming_it(
    arguments: dict[str, Any], text: str, project: Path, tmp_path: Path
) -> None:
    node = _node(tmp_path / "bin")
    with pytest.raises(api.HookError, match=text):
        adapter_start(_start({"runtimeExecutable": node, **arguments}, root=project))


def test_a_relative_program_without_a_project_is_refused() -> None:
    with pytest.raises(api.HookError, match="relative and there is no project"):
        adapter_start(_start({"program": "run.js"}))


def test_attach_takes_loopback_addresses_and_ports_only() -> None:
    assert _args(_start({"port": 9230}, request="attach"))["port"] == 9230
    assert _args(_start({"address": "localhost"}, request="attach"))
    for bad in ({"address": "192.168.0.7"}, {"address": "0.0.0.0"}, {"host": "example.com"}):
        with pytest.raises(api.HookError, match="loopback"):
            adapter_start(_start(bad, request="attach"))
    for port in (0, 70000, "9229", True):
        with pytest.raises(api.HookError, match="port number"):
            adapter_start(_start({"port": port}, request="attach"))
    with pytest.raises(api.HookError, match="websocketAddress"):
        adapter_start(_start({"websocketAddress": 5}, request="attach"))


def test_stop_on_entry_follows_the_editor_default_unless_set(project: Path, tmp_path: Path) -> None:
    node = _node(tmp_path / "bin")
    base = {"program": "src/run.js", "runtimeExecutable": node}
    assert _args(_start(base, root=project, stop_on_entry=True))["stopOnEntry"] is True
    assert (
        _args(_start({**base, "stopOnEntry": False}, root=project, stop_on_entry=True))[
            "stopOnEntry"
        ]
        is False
    )


@pytest.mark.skipif(shutil.which("node") is None, reason="no node on PATH")
def test_the_real_node_reports_its_version() -> None:
    version = debug.node_version(shutil.which("node") or "node", None, dict(os.environ))
    assert version is not None and version >= (18, 0, 0)
