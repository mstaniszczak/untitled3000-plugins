"""The adapter start hook of the debugger (php/debug.py): the program, the PHP lookup and its
messages, the checks of the configuration keys."""

from __future__ import annotations

import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest
from untitled3000 import api

from php.debug import adapter_start, php_not_found

IS_WINDOWS = sys.platform == "win32"
OS: api.OsName = "windows" if IS_WINDOWS else "linux"
PLUGIN_DIR = Path(__file__).resolve().parents[2] / "php"


def _php(folder: Path, name: str = "php") -> str:
    folder.mkdir(parents=True, exist_ok=True)
    p = folder / (name + (".exe" if IS_WINDOWS else ""))
    p.write_bytes(b"")
    p.chmod(0o755)
    return str(p)


def _start(
    arguments: Mapping[str, Any],
    *,
    root: Path | None = None,
    settings: Mapping[str, Any] | None = None,
    file: str | None = None,
    stop_on_entry: bool = False,
) -> api.AdapterStart:
    return api.AdapterStart(
        type="php",
        label="PHP (Xdebug)",
        plugin="php",
        request="launch",
        arguments={"name": "x", "type": "php", "request": "launch", **arguments},
        command=("python", "xdebug_bridge.py"),
        transport="stdio",
        port=None,
        root=root,
        trusted=True,
        stop_on_entry=stop_on_entry,
        pack_settings=dict(settings or {}),
        plugin_dir=PLUGIN_DIR,
        os=OS,
        file=file,
    )


def _args(start: api.AdapterStart) -> dict[str, Any]:
    launch = adapter_start(start)
    assert launch is not None
    return dict(launch.arguments)


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "projekt żółty"
    (root / "src").mkdir(parents=True)
    (root / "src" / "run.php").write_text("<?php\n", encoding="utf-8")
    return root


def test_a_program_is_made_absolute_and_php_is_found_by_the_launch_key(project, tmp_path) -> None:
    php = _php(tmp_path / "my php")
    a = _args(_start({"program": "src/run.php", "runtimeExecutable": php}, root=project))
    assert a["program"] == str(project / "src" / "run.php")
    assert a["runtimeExecutable"] == php and a["cwd"] == str(project)
    assert a["projectRoot"] == str(project) and a["args"] == [] and a["stopOnEntry"] is False


def test_the_setting_is_used_when_the_key_is_missing_and_the_key_wins(project, tmp_path) -> None:
    one, two = _php(tmp_path / "one"), _php(tmp_path / "two")
    base = {"program": str(project / "src" / "run.php")}
    a = _args(_start(base, root=project, settings={"debug.php_executable": one}))
    assert a["runtimeExecutable"] == one
    a = _args(
        _start(
            {**base, "runtimeExecutable": two}, root=project, settings={"debug.php_executable": one}
        )
    )
    assert a["runtimeExecutable"] == two


def test_php_is_looked_up_on_path_last(project, tmp_path, monkeypatch) -> None:
    php = _php(tmp_path / "bin")
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))
    a = _args(_start({"program": str(project / "src" / "run.php")}, root=project))
    assert a["runtimeExecutable"].lower() == php.lower()


def test_no_php_is_a_one_line_error_saying_what_to_do(project, tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    program = str(project / "src" / "run.php")
    with pytest.raises(api.HookError) as e:
        adapter_start(_start({"program": program}, root=project))
    assert "\n" not in str(e.value) and "php.debug.php_executable" in str(e.value)
    with pytest.raises(api.HookError, match=r"PHP not found: .*nowhere") as e:
        adapter_start(
            _start(
                {"program": program, "runtimeExecutable": str(tmp_path / "nowhere")}, root=project
            )
        )
    assert "runtimeExecutable" in str(e.value)
    assert "windows.php.net" in php_not_found(None, "", "windows")
    assert "windows.php.net" not in php_not_found(None, "", "linux")


def test_a_missing_program_and_a_relative_one_without_a_project(project, tmp_path) -> None:
    php = _php(tmp_path / "bin")
    with pytest.raises(api.HookError, match="program not found"):
        adapter_start(_start({"program": "src/none.php", "runtimeExecutable": php}, root=project))
    with pytest.raises(api.HookError, match="relative and there is no project"):
        adapter_start(_start({"program": "run.php", "runtimeExecutable": php}))


def test_without_a_project_the_active_file_decides(project, tmp_path) -> None:
    php = _php(tmp_path / "bin")
    script = str(project / "src" / "run.php")
    a = _args(_start({"program": script, "runtimeExecutable": php}, file=script))
    assert a["cwd"] == str(project / "src") and "projectRoot" not in a


def test_listening_needs_no_php_and_takes_no_script_arguments(
    project, tmp_path, monkeypatch
) -> None:
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    a = _args(
        _start({"port": 9003, "hostname": "0.0.0.0", "pathMappings": {"/app": "src"}}, root=project)
    )
    assert "runtimeExecutable" not in a and a["hostname"] == "0.0.0.0"
    assert a["pathMappings"] == {"/app": str(project / "src")}
    with pytest.raises(api.HookError, match="listens for Xdebug"):
        adapter_start(_start({"args": ["x"]}, root=project))


@pytest.mark.parametrize(
    ("key", "value", "message"),
    [
        ("port", "9003", "port"),
        ("port", 70000, "port"),
        ("port", True, "port"),
        ("stopOnEntry", "yes", "stopOnEntry"),
        ("env", {"A": 1}, "env"),
        ("xdebugSettings", [], "xdebugSettings"),
        ("pathMappings", "x", "pathMappings"),
        ("runtimeArgs", "-d x", "runtimeArgs"),
        ("hostname", 5, "hostname"),
    ],
)
def test_wrong_keys_are_named(project, key: str, value: Any, message: str) -> None:
    with pytest.raises(api.HookError, match=message):
        adapter_start(_start({key: value}, root=project))


def test_stop_on_entry_follows_the_user_setting_unless_set(project, tmp_path) -> None:
    php = _php(tmp_path / "bin")
    base = {"program": str(project / "src" / "run.php"), "runtimeExecutable": php}
    assert _args(_start(base, root=project, stop_on_entry=True))["stopOnEntry"] is True
    assert (
        _args(_start({**base, "stopOnEntry": False}, root=project, stop_on_entry=True))[
            "stopOnEntry"
        ]
        is False
    )
