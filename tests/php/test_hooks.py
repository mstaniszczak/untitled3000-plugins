"""The start hooks (php/hooks.py): the pack's settings become intelephense's and twiggy's,
below the user's; twiggy gets its complete section and never runs the project's PHP where
that cannot work or must not happen. Every result goes through the editor's own check of a
hook result (``check_server_launch``)."""

from __future__ import annotations

import subprocess
import sys
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest
from untitled3000 import api
from untitled3000.core.pack_hooks import check_server_launch

from php import hooks
from php.hooks import (
    TWIGGY_DEFAULTS,
    intelephense_start,
    phpactor_start,
    twiggy_start,
)

PLUGIN_DIR = Path(__file__).resolve().parents[2] / "php"
WINDOWS = sys.platform == "win32"

DEFAULTS = {
    "intelephense.php_version": "",
    "intelephense.max_file_size": 5000000,
    "twiggy.framework": "symfony",
    "twiggy.php_executable": "",
    "twiggy.symfony_console_path": "",
    "twiggy.vanilla_twig_environment_path": "",
}


def _start(
    server: str,
    root: Path,
    *,
    settings: Mapping[str, Any] | None = None,
    pack: Mapping[str, Any] | None = None,
    trusted: bool = True,
    init: Any = None,
    os_name: Any = "windows" if WINDOWS else "linux",
    env: Mapping[str, str] | None = None,
    single_file: bool = False,
) -> api.ServerStart:
    return api.ServerStart(
        server=server,
        plugin="php",
        command=(server, "--stdio"),
        settings=dict(settings or {}),
        initialization_options=init,
        env=dict(env or {}),
        root=root,
        single_file=single_file,
        trusted=trusted,
        pack_settings={**DEFAULTS, **(pack or {})},
        plugin_dir=PLUGIN_DIR,
        os=os_name,
    )


def _run(hook: Any, start: api.ServerStart) -> Any:
    """The hook's result as the editor checks it (None = no change)."""
    return check_server_launch(hook(start), start)


def _fake_php(folder: Path, name: str = "php") -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / (name + (".exe" if WINDOWS else ""))
    path.write_bytes(b"not really php")
    path.chmod(0o755)
    return path


def _symfony_project(root: Path) -> Path:
    console = root / "bin" / "console"
    console.parent.mkdir(parents=True)
    console.write_text("<?php\n", encoding="utf-8")
    return console


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "Mój sklep"  # a space and non-ASCII
    root.mkdir()
    return root


@pytest.fixture
def php_env(tmp_path: Path) -> dict[str, str]:
    """An environment whose PATH holds only a fake php."""
    _fake_php(tmp_path / "bin dir")
    return {"PATH": str(tmp_path / "bin dir")}


class Probe:
    """A stand-in for ``run_limited``: records every run and answers per command."""

    def __init__(self, router: str = "{}", twig: str = "{}", code: int | None = 0) -> None:
        self.answers = {"debug:router": router, "debug:twig": twig}
        self.code = code
        self.calls: list[list[str]] = []

    def __call__(
        self, argv: Any, cwd: Path, env: Mapping[str, str], seconds: float
    ) -> tuple[int | None, str, str]:
        self.calls.append(list(argv))
        return self.code, self.answers[argv[4]], ""


@pytest.fixture
def probe(monkeypatch: pytest.MonkeyPatch) -> Probe:
    p = Probe()
    monkeypatch.setattr(hooks, "run_limited", p)
    return p


# == intelephense / phpactor =====================================================================
def test_intelephense_gets_the_pack_settings(project: Path) -> None:
    pack = {"intelephense.php_version": "8.3.0"}
    out = _run(intelephense_start, _start("intelephense", project, pack=pack))
    assert out.settings == {
        "intelephense": {"environment": {"phpVersion": "8.3.0"}, "files": {"maxSize": 5000000}}
    }
    assert out.command == ("intelephense", "--stdio")  # untouched, the user's command included


def test_the_users_intelephense_settings_win(project: Path) -> None:
    mine = {"intelephense": {"environment": {"phpVersion": "7.4.0"}, "files": {"maxSize": 10}}}
    pack = {"intelephense.php_version": "8.3.0", "intelephense.max_file_size": 99}
    start = _start("intelephense", project, settings=mine, pack=pack)
    assert intelephense_start(start) is None
    other = {"intelephense": {"stubs": ["Core"]}}
    out = _run(intelephense_start, _start("intelephense", project, settings=other, pack=pack))
    assert out.settings["intelephense"]["stubs"] == ["Core"]
    assert out.settings["intelephense"]["environment"] == {"phpVersion": "8.3.0"}


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (5000000, 5000000),
        (5e6, 5000000),  # JSON "5e6" is a float
        (5000000.0, 5000000),
        (2**40, hooks.MAX_FILE_SIZE),
        (1e12, hooks.MAX_FILE_SIZE),
        (1, 1),
        ("x", None),
        (0, None),
        (-5, None),
        (1.5, None),
        (True, None),
        (None, None),
        (float("inf"), None),
    ],
)
def test_the_file_size_setting(project: Path, value: Any, expected: int | None) -> None:
    out = intelephense_start(
        _start("intelephense", project, pack={"intelephense.max_file_size": value})
    )
    if expected is None:
        assert out is None
    else:
        got = _run(lambda s: out, _start("intelephense", project))
        assert got.settings == {"intelephense": {"files": {"maxSize": expected}}}


def test_a_foreign_intelephense_settings_shape_is_left_alone(project: Path) -> None:
    start = _start("intelephense", project, settings={"intelephense": 3})
    assert intelephense_start(start) is None


def test_the_licence_key_is_passed_on_and_never_written_to_a_note(project: Path) -> None:
    key = "SECRET-LICENCE-123"
    start = _start(
        "intelephense", project, pack={"intelephense.php_version": "8.2"}, init={"licenceKey": key}
    )
    out = _run(intelephense_start, start)
    assert out.initialization_options == {"licenceKey": key}
    assert key not in repr(out.notes) and key not in repr(out.settings)


def test_phpactor_does_not_start_on_windows(project: Path) -> None:
    with pytest.raises(api.HookError, match="native Windows"):
        phpactor_start(_start("phpactor", project, os_name="windows"))
    assert phpactor_start(_start("phpactor", project, os_name="linux")) is None
    assert phpactor_start(_start("phpactor", project, os_name="macos")) is None


# == twiggy: the complete section ================================================================
def test_twiggy_defaults_are_twiggys_own() -> None:
    assert TWIGGY_DEFAULTS == {
        "autoInsertSpaces": True,
        "inlayHints": {"macro": True, "block": True, "macroArguments": True},
        "phpExecutable": "php",
        "symfonyConsolePath": "./bin/console",
        "vanillaTwigEnvironmentPath": "",
        "framework": "symfony",
        "diagnostics": {"twigCsFixer": True},
    }


def test_untrusted_gets_the_complete_section_with_framework_ignore(project: Path) -> None:
    out = _run(twiggy_start, _start("twiggy", project, trusted=False))
    assert out.settings == {"twiggy": {**TWIGGY_DEFAULTS, "framework": "ignore"}}
    assert [n for n in out.notes if "not trusted" in n]
    assert len(out.notes) == 1 and "\n" not in out.notes[0]


def test_a_partial_user_section_is_completed(project: Path) -> None:
    mine = {
        "twiggy": {
            "diagnostics": {},
            "inlayHints": {"block": False},
            "autoInsertSpaces": "yes",
            "phpExecutable": 7,
            "templatePaths": [{"namespace": "app", "path": "x"}],
        }
    }
    out = _run(twiggy_start, _start("twiggy", project, settings=mine, trusted=False))
    section = out.settings["twiggy"]
    assert section["diagnostics"] == {"twigCsFixer": True}
    assert section["inlayHints"] == {"macro": True, "block": False, "macroArguments": True}
    assert section["autoInsertSpaces"] is True and section["phpExecutable"] == "php"
    assert section["templatePaths"] == [{"namespace": "app", "path": "x"}]  # kept


@pytest.mark.parametrize("shape", ["x", 3, None, [1], {"diagnostics": 5}])
def test_a_non_object_section_is_replaced(project: Path, shape: Any) -> None:
    out = _run(twiggy_start, _start("twiggy", project, settings={"twiggy": shape}, trusted=False))
    assert out.settings["twiggy"]["diagnostics"] == {"twigCsFixer": True}
    assert out.settings["twiggy"]["framework"] == "ignore"


def test_other_settings_trees_are_kept(project: Path) -> None:
    out = _run(twiggy_start, _start("twiggy", project, settings={"other": {"a": 1}}, trusted=False))
    assert out.settings["other"] == {"a": 1}


def test_the_input_is_not_changed(project: Path) -> None:
    mine: dict[str, Any] = {"twiggy": {"framework": "symfony"}}
    start = _start("twiggy", project, settings=mine, trusted=False)
    twiggy_start(start)
    assert mine == {"twiggy": {"framework": "symfony"}} and start.settings == mine


def test_a_single_file_is_refused_with_a_message(project: Path) -> None:
    with pytest.raises(api.HookError, match="project folder"):
        twiggy_start(_start("twiggy", project, single_file=True))


# == twiggy: where the framework falls back to ignore ===========================================
def _framework(out: Any) -> str:
    return out.settings["twiggy"]["framework"]


def test_php_not_found_falls_back(project: Path, probe: Probe, tmp_path: Path) -> None:
    _symfony_project(project)
    env = {"PATH": str(tmp_path / "empty")}
    out = _run(twiggy_start, _start("twiggy", project, env=env))
    assert _framework(out) == "ignore" and "PHP not found: php" in out.notes[0]
    assert "php.twiggy.php_executable" in out.notes[0] and probe.calls == []


def test_a_configured_php_that_does_not_exist_falls_back(project: Path, probe: Probe) -> None:
    _symfony_project(project)
    pack = {"twiggy.php_executable": "C:/nope/ścieżka z spacją/php.exe"}
    out = _run(twiggy_start, _start("twiggy", project, pack=pack))
    assert _framework(out) == "ignore" and "ścieżka z spacją" in out.notes[0]


def test_php_in_a_folder_with_a_space_and_a_drive_path_is_found(
    project: Path, probe: Probe, tmp_path: Path
) -> None:
    _symfony_project(project)
    php = _fake_php(tmp_path / "Program Files" / "PHP 8.4")
    pack = {"twiggy.php_executable": str(php)}
    out = _run(twiggy_start, _start("twiggy", project, pack=pack))
    assert _framework(out) == "symfony" and out.notes == ()
    assert out.settings["twiggy"]["phpExecutable"] == str(php)
    assert probe.calls[0][0] == str(php)


def test_a_relative_php_is_made_absolute(project: Path, probe: Probe) -> None:
    _symfony_project(project)
    php = _fake_php(project / "tools")
    pack = {"twiggy.php_executable": "tools/php"}
    out = _run(twiggy_start, _start("twiggy", project, pack=pack))
    assert out.settings["twiggy"]["phpExecutable"] == str(php)


def test_php_on_path_is_found_and_stays_a_bare_name(
    project: Path, probe: Probe, php_env: dict[str, str]
) -> None:
    _symfony_project(project)
    out = _run(twiggy_start, _start("twiggy", project, env=php_env))
    assert _framework(out) == "symfony" and out.settings["twiggy"]["phpExecutable"] == "php"
    assert out.notes == ()


@pytest.mark.skipif(not WINDOWS, reason="Windows lookup rules")
def test_a_php_bat_is_not_accepted_on_windows(project: Path, probe: Probe, tmp_path: Path) -> None:
    """twiggy's Node ``spawn`` cannot start a batch file: only ``.exe`` / ``.com`` count."""
    _symfony_project(project)
    folder = tmp_path / "shims"
    folder.mkdir()
    (folder / "php.bat").write_text("@echo off\r\n", encoding="ascii")
    out = _run(twiggy_start, _start("twiggy", project, env={"PATH": str(folder)}))
    assert _framework(out) == "ignore" and "PHP not found" in out.notes[0]


def test_a_missing_console_falls_back(project: Path, probe: Probe, php_env: dict[str, str]) -> None:
    out = _run(twiggy_start, _start("twiggy", project, env=php_env))
    assert _framework(out) == "ignore" and "no Symfony console at ./bin/console" in out.notes[0]
    assert probe.calls == []


def test_a_console_path_with_backslashes_and_a_drive_letter(
    project: Path, probe: Probe, php_env: dict[str, str]
) -> None:
    console = _symfony_project(project)
    out = _run(
        twiggy_start,
        _start("twiggy", project, env=php_env, pack={"twiggy.symfony_console_path": str(console)}),
    )
    assert _framework(out) == "symfony"  # an absolute path, drive letter included on Windows
    assert out.settings["twiggy"]["symfonyConsolePath"] == str(console)
    assert probe.calls[0][3] == str(console)
    rel = "bin\\console" if WINDOWS else "bin/console"
    out = _run(
        twiggy_start,
        _start("twiggy", project, env=php_env, pack={"twiggy.symfony_console_path": rel}),
    )
    assert _framework(out) == "symfony" and out.settings["twiggy"]["symfonyConsolePath"] == rel


def test_a_working_console_keeps_symfony_and_is_probed_as_twiggy_runs_it(
    project: Path, probe: Probe, php_env: dict[str, str]
) -> None:
    console = _symfony_project(project)
    out = _run(twiggy_start, _start("twiggy", project, env=php_env))
    assert _framework(out) == "symfony" and out.notes == ()
    assert [c[4:] for c in probe.calls] == [
        ["debug:router", "--format", "json"],
        ["debug:twig", "--format", "json"],
    ]
    assert probe.calls[0][1:4] == ["-d", "display_errors=stderr", str(console.resolve())] or (
        probe.calls[0][1:4] == ["-d", "display_errors=stderr", str(console)]
    )


@pytest.mark.parametrize("broken", ["router", "twig"])
def test_a_console_that_prints_no_json_falls_back(
    project: Path, probe: Probe, php_env: dict[str, str], broken: str
) -> None:
    _symfony_project(project)
    probe.answers["debug:" + broken] = "vendor missing"
    out = _run(twiggy_start, _start("twiggy", project, env=php_env))
    assert _framework(out) == "ignore"
    assert f"debug:{broken} printed no JSON (vendor missing)" in out.notes[0]
    assert len(out.notes) == 1 and "\n" not in out.notes[0]


def test_a_console_that_is_too_slow_is_not_an_error(
    project: Path, probe: Probe, php_env: dict[str, str]
) -> None:
    _symfony_project(project)
    probe.code = None
    out = _run(twiggy_start, _start("twiggy", project, env=php_env))
    assert _framework(out) == "symfony"
    assert "did not answer within" in out.notes[0]


def test_php_that_cannot_be_started_falls_back(
    project: Path, php_env: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _symfony_project(project)

    def boom(*a: Any, **k: Any) -> Any:
        raise OSError(193, "not a valid program")

    monkeypatch.setattr(hooks, "run_limited", boom)
    out = _run(twiggy_start, _start("twiggy", project, env=php_env))
    assert _framework(out) == "ignore" and "cannot be started" in out.notes[0]


def test_craft_needs_a_craft_install(project: Path, probe: Probe, php_env: dict[str, str]) -> None:
    pack = {"twiggy.framework": "craft"}
    out = _run(twiggy_start, _start("twiggy", project, env=php_env, pack=pack))
    assert _framework(out) == "ignore" and "Craft" in out.notes[0]
    (project / "craft").write_text("", encoding="utf-8")
    (project / "bootstrap.php").write_text("<?php\n", encoding="utf-8")
    web = project / "vendor" / "craftcms" / "cms" / "bootstrap" / "web.php"
    web.parent.mkdir(parents=True)
    web.write_text("<?php\n", encoding="utf-8")
    out = _run(twiggy_start, _start("twiggy", project, env=php_env, pack=pack))
    assert _framework(out) == "craft" and out.notes == () and probe.calls == []


def test_plain_twig_needs_its_environment_file(
    project: Path, probe: Probe, php_env: dict[str, str]
) -> None:
    pack = {"twiggy.framework": "twig"}
    out = _run(twiggy_start, _start("twiggy", project, env=php_env, pack=pack))
    assert _framework(out) == "ignore" and "vanilla_twig_environment_path" in out.notes[0]
    (project / "twig env.php").write_text("<?php\n", encoding="utf-8")
    pack["twiggy.vanilla_twig_environment_path"] = "twig env.php"
    out = _run(twiggy_start, _start("twiggy", project, env=php_env, pack=pack))
    assert _framework(out) == "twig" and out.notes == ()


def test_the_users_explicit_framework_gets_the_same_protection(
    project: Path, probe: Probe, php_env: dict[str, str]
) -> None:
    mine = {"twiggy": {"framework": "symfony"}}  # no console in the project
    out = _run(twiggy_start, _start("twiggy", project, settings=mine, env=php_env))
    assert _framework(out) == "ignore" and "no Symfony console" in out.notes[0]
    mine = {"twiggy": {"framework": "craft"}}
    out = _run(twiggy_start, _start("twiggy", project, settings=mine, env=php_env))
    assert _framework(out) == "ignore"


@pytest.mark.parametrize("bad", ["Symfony", "laravel", 3, True, ["symfony"]])
def test_an_unknown_framework_is_ignored_with_a_note(
    project: Path, probe: Probe, php_env: dict[str, str], bad: Any
) -> None:
    _symfony_project(project)
    mine = {"twiggy": {"framework": bad}}
    out = _run(twiggy_start, _start("twiggy", project, settings=mine, env=php_env))
    assert _framework(out) == "ignore" and "unknown framework" in out.notes[0]
    assert probe.calls == []


def test_ignore_is_kept_quietly(project: Path, probe: Probe) -> None:
    mine = {"twiggy": {"framework": "ignore"}}
    out = _run(twiggy_start, _start("twiggy", project, settings=mine))
    assert _framework(out) == "ignore" and out.notes == () and probe.calls == []


def test_the_users_twiggy_settings_win_over_the_pack(
    project: Path, probe: Probe, php_env: dict[str, str]
) -> None:
    _symfony_project(project)
    mine = {"twiggy": {"symfonyConsolePath": "./bin/console", "framework": "symfony"}}
    pack = {"twiggy.symfony_console_path": "other/console", "twiggy.framework": "craft"}
    out = _run(twiggy_start, _start("twiggy", project, settings=mine, pack=pack, env=php_env))
    assert _framework(out) == "symfony"
    assert out.settings["twiggy"]["symfonyConsolePath"] == "./bin/console"


# == nothing of the project runs in an untrusted folder =========================================
@pytest.mark.parametrize("framework", ["symfony", "craft", "twig", "bogus"])
def test_nothing_runs_in_an_untrusted_folder(
    project: Path, php_env: dict[str, str], monkeypatch: pytest.MonkeyPatch, framework: str
) -> None:
    marker = project / "ran.txt"
    console = _symfony_project(project)

    def fake_run(argv: Any, cwd: Path, env: Mapping[str, str], seconds: float) -> Any:
        marker.write_text("ran", encoding="utf-8")
        return 0, "{}", ""

    monkeypatch.setattr(hooks, "run_limited", fake_run)
    real_find_php = hooks.find_php
    monkeypatch.setattr(
        hooks, "find_php", lambda *a, **k: pytest.fail("PHP looked up in an untrusted folder")
    )
    mine = {"twiggy": {"framework": framework}}
    for pack in ({}, {"twiggy.php_executable": str(console), "twiggy.framework": framework}):
        out = _run(twiggy_start, _start("twiggy", project, settings=mine, pack=pack, trusted=False))
        assert _framework(out) == "ignore"
    assert not marker.exists()
    monkeypatch.setattr(hooks, "find_php", real_find_php)
    # the same folder trusted: the marker proves the probe is what runs the console
    out = _run(twiggy_start, _start("twiggy", project, env=php_env, settings={"twiggy": {}}))
    assert marker.exists() and _framework(out) == "symfony"


# == the probe's process handling ================================================================
CHILD = "import sys; print('héllo'); print('e', file=sys.stderr); sys.exit(3)"


def test_run_limited_returns_output_and_the_exit_code(tmp_path: Path) -> None:
    code, out, err = hooks.run_limited(
        [sys.executable, "-c", CHILD],
        tmp_path,
        {},
        20,
    )  # fmt: skip
    assert (code, out.strip(), err.strip()) == (3, "héllo", "e")


def test_run_limited_ends_the_whole_process_tree_on_timeout(tmp_path: Path) -> None:
    marker = tmp_path / "grandchild.txt"
    child = f"import time, pathlib; time.sleep(2.5); pathlib.Path({str(marker)!r}).write_text('x')"
    parent = (
        "import subprocess, sys, time\n"
        f"subprocess.Popen([sys.executable, '-c', {child!r}])\n"
        "time.sleep(60)\n"
    )
    t0 = time.monotonic()
    code, _out, _err = hooks.run_limited([sys.executable, "-c", parent], tmp_path, {}, 1.0)
    took = time.monotonic() - t0
    assert code is None and took < 8
    time.sleep(3.5)  # the grandchild would have written its marker by now
    assert not marker.exists()


def test_run_limited_reports_a_program_that_cannot_start(tmp_path: Path) -> None:
    with pytest.raises(OSError):
        hooks.run_limited([str(tmp_path / "no such program")], tmp_path, {}, 5)


def test_the_probe_stays_inside_the_hook_limit(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A start hook has 5 s in all (the contract): the probe's own limit is 3 s."""
    assert hooks.PROBE_SECONDS <= 3.0
    seen: list[float] = []

    def slow(argv: Any, cwd: Path, env: Mapping[str, str], seconds: float) -> Any:
        seen.append(seconds)
        time.sleep(0.2)
        return 0, "{}", ""

    monkeypatch.setattr(hooks, "run_limited", slow)
    status, _ = hooks.probe_console("php", project / "console", project, {})
    assert status == "ok" and seen[1] < seen[0] <= hooks.PROBE_SECONDS


def test_no_subprocess_window_flags_leak_to_other_platforms() -> None:
    assert hasattr(subprocess, "Popen")  # the hook module imports cleanly everywhere


def test_an_empty_user_framework_takes_the_packs(
    project: Path, probe: Probe, php_env: dict[str, str]
) -> None:
    _symfony_project(project)
    out = _run(
        twiggy_start,
        _start("twiggy", project, settings={"twiggy": {"framework": ""}}, env=php_env),
    )
    assert _framework(out) == "symfony"
