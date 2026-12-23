"""PHPStan for the pack, without the editor: the report, the settings, finding the program and
one bounded run against a stand-in tool (a Python script that prints what PHPStan prints)."""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from pathlib import Path

import pytest

from php import phpstan

WINDOWS = sys.platform == "win32"


def _report(files: dict[str, list[dict]] | None = None, errors: list[str] | None = None) -> str:
    data = {
        "totals": {"errors": len(errors or []), "file_errors": 0},
        "files": {k: {"errors": len(v), "messages": v} for k, v in (files or {}).items()},
        "errors": errors or [],
    }
    return json.dumps(data)


# -- the report --------------------------------------------------------------------------------
def test_the_report_is_read_per_file() -> None:
    out = _report(
        {
            "/p/src/A.php": [
                {"message": "Bad.", "line": 12, "identifier": "x.y", "tip": "Do z."},
                {"message": "No line.", "line": None},
            ]
        },
        ["a problem of the run"],
    )
    report = phpstan.parse_report(out)
    (found,) = report.files.values()
    assert found[0] == phpstan.Finding("Bad.", 12, "x.y", "Do z.")
    assert found[0].text == "Bad.\nTip: Do z."
    assert found[1].line is None and found[1].text == "No line."
    assert report.errors == ("a problem of the run",) and report.count == 2


def test_text_around_the_report_is_skipped_and_other_json_ignored() -> None:
    out = 'Deprecated: something {"not": "it"}\n' + _report({"/p/A.php": [{"message": "m"}]}) + "\n"
    assert phpstan.parse_report(out).count == 1


@pytest.mark.parametrize("out", ["", "PHP Fatal error: boom", "{not json", '{"other": 1}'])
def test_no_report_is_an_error(out: str) -> None:
    with pytest.raises(phpstan.ReportError):
        phpstan.parse_report(out)


def test_a_trait_context_belongs_to_the_trait_file() -> None:
    key = "/p/T.php (in context of class App\\X)"
    report = phpstan.parse_report(_report({key: [{"message": "m", "line": 3}]}))
    assert list(report.files) == ["/p/T.php"]
    assert phpstan.file_of("/p/(odd).php") == "/p/(odd).php"


def test_bad_items_are_dropped_and_lines_checked() -> None:
    items = [{"message": 5}, "x", {"message": "ok", "line": True}, {"message": "ok", "line": -2}]
    report = phpstan.parse_report(_report({"/p/A.php": items}))
    assert [f.line for f in report.files["/p/A.php"]] == [None, None]


def test_findings_are_capped(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(phpstan, "MAX_FINDINGS", 3)
    many = {f"/p/{i}.php": [{"message": "m"}, {"message": "n"}] for i in range(4)}
    report = phpstan.parse_report(_report(many))
    assert report.count == 3 and report.truncated


# -- the settings ------------------------------------------------------------------------------
def _settings(**values: object) -> phpstan.Settings:
    return phpstan.Settings.from_lookup(lambda key, default: values.get(key, default))


def test_settings_defaults_and_wrong_values() -> None:
    s = _settings()
    assert (s.on_save, s.timeout_s, s.severity, s.extra_args, s.tool_path) == (
        True,
        60.0,
        "warning",
        (),
        (),
    )
    bad = _settings(
        **{
            "phpstan.on_save": "yes",
            "phpstan.timeout_s": True,
            "phpstan.severity": "loud",
            "phpstan.extra_args": [1],
            "phpstan.tool_path": 5,
        }
    )
    assert bad == s


def test_settings_values() -> None:
    s = _settings(
        **{
            "phpstan.on_save": False,
            "phpstan.timeout_s": 5,
            "phpstan.severity": "hint",
            "phpstan.extra_args": "--memory-limit=1G -c 'a b.neon'",
            "phpstan.tool_path": ["php", "phpstan.phar"],
        }
    )
    assert (s.on_save, s.timeout_s, s.severity) == (False, 5.0, "hint")
    assert s.extra_args == ("--memory-limit=1G", "-c", "a b.neon")
    assert s.tool_path == ("php", "phpstan.phar")
    assert _settings(**{"phpstan.extra_args": ["-l", "6"]}).extra_args == ("-l", "6")
    assert _settings(**{"phpstan.extra_args": "a 'b"}).extra_args == ()  # unbalanced quote


def test_the_command_line() -> None:
    args = phpstan.build_args(("--level=6",), [Path("/p/A.php")])
    assert args[:4] == ["analyse", "--error-format=json", "--no-progress", "--no-interaction"]
    assert args[4:] == ["--level=6", str(Path("/p/A.php"))]
    assert phpstan.build_args((), [])[-1] == "--no-interaction"


# -- finding the program -----------------------------------------------------------------------
def _program(folder: Path, name: str = "phpstan") -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / (name + (".bat" if WINDOWS else ""))
    path.write_text("@echo off\r\n" if WINDOWS else "#!/bin/sh\n", encoding="ascii")
    path.chmod(0o755)
    return path


def test_the_project_copy_is_used_only_in_a_trusted_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "shop"
    local = _program(root / "vendor" / "bin")
    elsewhere = _program(tmp_path / "global")
    monkeypatch.setenv("PATH", str(elsewhere.parent))
    assert phpstan.resolve(root, _settings(), trusted=True) == (str(local),)
    assert phpstan.resolve(root, _settings(), trusted=False) == (str(elsewhere),)


@pytest.mark.skipif(not WINDOWS, reason="Composer's extension-less script")
def test_the_extensionless_composer_script_is_not_a_program_on_windows(tmp_path: Path) -> None:
    (tmp_path / "phpstan").write_text("#!/usr/bin/env php\n", encoding="ascii")
    assert phpstan.find_program("phpstan", [str(tmp_path)]) is None


def test_no_phpstan_is_an_error_that_says_what_to_do(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    with pytest.raises(phpstan.ToolNotFound, match="composer require --dev phpstan/phpstan"):
        phpstan.resolve(tmp_path, _settings(), trusted=True)


def test_the_current_folder_and_relative_path_entries_are_never_searched(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _program(tmp_path)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PATH", os.pathsep.join(["", ".", "bin"]))
    with pytest.raises(phpstan.ToolNotFound):
        phpstan.resolve(tmp_path, _settings(), trusted=False)


def test_tool_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    phar = tmp_path / "tools" / "phpstan.phar"
    phar.parent.mkdir()
    phar.write_text("x", encoding="ascii")
    s = _settings(**{"phpstan.tool_path": [sys.executable, "tools/phpstan.phar"]})
    assert phpstan.resolve(tmp_path, s, trusted=True) == (sys.executable, "tools/phpstan.phar")
    rel = _settings(**{"phpstan.tool_path": "tools/phpstan.phar"})
    if WINDOWS:  # a phar is not a program there: said up front, not as "cannot start"
        with pytest.raises(phpstan.ConfigError, match="not a program Windows can run"):
            phpstan.resolve(tmp_path, rel, trusted=True)
    else:
        assert phpstan.resolve(tmp_path, rel, trusted=True) == (str(phar),)
        # a path relative to the project is the project's word: not in an untrusted folder
        with pytest.raises(phpstan.ConfigError):
            phpstan.resolve(tmp_path, rel, trusted=False)
    with pytest.raises(phpstan.ConfigError):
        phpstan.resolve(tmp_path, _settings(**{"phpstan.tool_path": "nope-phpstan"}), trusted=True)


# -- one run, against a stand-in tool ----------------------------------------------------------
TOOL = """\
import json, os, sys, time
mode = sys.argv[1]
args = sys.argv[2:]
if mode == "report":
    files = [a for a in args if a.endswith(".php")]
    msgs = {f: {"errors": 1, "messages": [{"message": "Bad thing.", "line": 3,
                                            "identifier": "fake.bad"}]} for f in files}
    print(json.dumps({"totals": {"errors": 0, "file_errors": len(files)}, "files": msgs,
                      "errors": []}))
    sys.exit(1 if files else 0)
if mode == "args":
    print(json.dumps({"totals": {}, "files": {}, "errors": [" ".join(args), os.getcwd()]}))
elif mode == "garbage":
    print("PHP Fatal error: Out of memory", file=sys.stderr)
    sys.exit(255)
elif mode == "config":
    print(json.dumps({"totals": {}, "files": {}, "errors": ["Invalid configuration"]}))
    sys.exit(1)
elif mode == "nofiles":
    print(" Note: Using configuration file /p/phpstan.neon.")
    print()
    print(" [ERROR] No files found to analyse.")
    sys.exit(1)
elif mode == "noisy":
    sys.stderr.write("w" * 500000)
    sys.stderr.flush()
    files = {args[-1]: {"errors": 1, "messages": [{"message": "m", "line": 1}]}}
    print(json.dumps({"totals": {}, "errors": [], "files": files}))
    sys.exit(1)
elif mode == "hang":
    open(args[0], "w").write(str(os.getpid()))
    time.sleep(60)
elif mode == "flood":
    chunk = "x" * 65536
    while True:
        sys.stdout.write(chunk)
        sys.stdout.flush()
"""


@pytest.fixture
def tool(tmp_path: Path) -> Path:
    path = tmp_path / "fake_phpstan.py"
    path.write_text(TOOL, encoding="utf-8")
    return path


def _run(
    tool: Path,
    mode: str,
    *more: str,
    root: Path,
    files: list[Path] | None = None,
    timeout: float = 20.0,
    settings: dict[str, object] | None = None,
) -> phpstan.Result:
    s = _settings(
        **{
            "phpstan.tool_path": [sys.executable, str(tool), mode, *more],
            "phpstan.timeout_s": timeout,
            **(settings or {}),
        }
    )
    return asyncio.run(phpstan.analyse(root, files or [], s, trusted=True))


def test_a_run_reports_findings_of_the_given_files(tool: Path, tmp_path: Path) -> None:
    a, b = tmp_path / "A.php", tmp_path / "B.php"
    result = _run(tool, "report", root=tmp_path, files=[a, b])
    assert result.report is not None and result.report.count == 2
    assert set(result.report.files) == {str(a), str(b)}
    clean = _run(tool, "report", root=tmp_path)
    assert clean.report is not None and clean.report.count == 0


def test_the_run_is_made_in_the_project_with_the_options(tool: Path, tmp_path: Path) -> None:
    result = _run(tool, "args", root=tmp_path, settings={"phpstan.extra_args": ["--level=7"]})
    assert result.report is not None
    cmd, cwd = result.report.errors
    assert cmd == "analyse --error-format=json --no-progress --no-interaction --level=7"
    assert Path(cwd).resolve() == tmp_path.resolve()


def test_a_failed_run_says_why(tool: Path, tmp_path: Path) -> None:
    garbage = _run(tool, "garbage", root=tmp_path)
    assert garbage.report is None and "exit 255" in garbage.message
    assert "Out of memory" in garbage.message and not garbage.missing
    config = _run(tool, "config", root=tmp_path)
    assert config.report is None or config.report.errors == ("Invalid configuration",)


def test_an_unstartable_program_is_a_message_not_an_exception(tmp_path: Path) -> None:
    bad = tmp_path / "phpstan.exe"
    bad.write_text("not a program", encoding="ascii")
    bad.chmod(0o644 if not WINDOWS else 0o755)
    s = _settings(**{"phpstan.tool_path": str(bad)})
    result = asyncio.run(phpstan.analyse(tmp_path, [], s, trusted=True))
    assert result.report is None and result.message


def test_a_missing_phpstan_is_flagged_as_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    result = asyncio.run(phpstan.analyse(tmp_path, [], _settings(), trusted=True))
    assert result.report is None and result.missing and "composer require" in result.message


def _alive(pid: int) -> bool:
    if WINDOWS:
        import subprocess

        out = subprocess.run(
            ["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True
        ).stdout
        return str(pid) in out
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def test_a_time_out_ends_the_process(tool: Path, tmp_path: Path) -> None:
    pidfile = tmp_path / "pid"
    started = time.monotonic()
    result = _run(tool, "hang", str(pidfile), root=tmp_path, timeout=1.5)
    assert time.monotonic() - started < 15
    assert result.report is None and "stopped after 1.5 s" in result.message
    assert "php.phpstan.timeout_s" in result.message
    pid = int(pidfile.read_text())
    deadline = time.monotonic() + 5
    while _alive(pid) and time.monotonic() < deadline:
        time.sleep(0.1)
    assert not _alive(pid)


def test_too_much_output_ends_the_process(
    tool: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(phpstan, "MAX_OUTPUT", 300_000)
    started = time.monotonic()
    result = _run(tool, "flood", root=tmp_path)
    assert time.monotonic() - started < 15
    assert result.report is None and "more than" in result.message


def test_a_run_that_is_cancelled_ends_the_process(tool: Path, tmp_path: Path) -> None:
    pidfile = tmp_path / "pid"

    async def go() -> None:
        s = _settings(**{"phpstan.tool_path": [sys.executable, str(tool), "hang", str(pidfile)]})
        task = asyncio.ensure_future(phpstan.analyse(tmp_path, [], s, trusted=True))
        for _ in range(100):
            await asyncio.sleep(0.1)
            if pidfile.exists() and pidfile.read_text():
                break
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(go())
    pid = int(pidfile.read_text())
    deadline = time.monotonic() + 5
    while _alive(pid) and time.monotonic() < deadline:
        time.sleep(0.1)
    assert not _alive(pid)


@pytest.mark.skipif(not WINDOWS, reason="cmd.exe")
def test_a_batch_program_is_not_given_a_name_cmd_would_run(tmp_path: Path) -> None:
    bat = _program(tmp_path / "bin")
    s = _settings(**{"phpstan.tool_path": str(bat)})
    risky = tmp_path / "a&calc&.php"
    result = asyncio.run(phpstan.analyse(tmp_path, [risky], s, trusted=True))
    assert result.report is None and "cmd.exe" in result.message


# -- trust, messages, limits -------------------------------------------------------------------
def test_an_untrusted_folder_runs_nothing_whatever_the_program(tool: Path, tmp_path: Path) -> None:
    pidfile = tmp_path / "pid"
    s = _settings(**{"phpstan.tool_path": [sys.executable, str(tool), "hang", str(pidfile)]})
    result = asyncio.run(phpstan.analyse(tmp_path, [], s, trusted=False))
    assert result.report is None and "not trusted" in result.message
    assert not pidfile.exists()  # nothing was started


@pytest.mark.skipif(not WINDOWS, reason="cmd.exe")
def test_a_batch_program_with_a_special_character_in_its_own_path_is_refused(
    tmp_path: Path,
) -> None:
    bat = _program(tmp_path / "x&cd&y")  # no space: list2cmdline would not quote it
    s = _settings(**{"phpstan.tool_path": str(bat)})
    result = asyncio.run(phpstan.analyse(tmp_path, [], s, trusted=True))
    assert result.report is None and "cmd.exe" in result.message


def test_a_file_the_configuration_excludes_is_not_a_failure(tool: Path, tmp_path: Path) -> None:
    result = _run(tool, "nofiles", root=tmp_path, files=[tmp_path / "A.php"])
    assert result.report is not None and result.excluded and result.report.count == 0
    project = _run(tool, "nofiles", root=tmp_path)  # a project run with nothing is a failure
    assert project.report is None and "No files found" in project.message


def test_the_failure_message_skips_the_note_about_the_configuration() -> None:
    out = "Note: Using configuration file /p/phpstan.neon.\n\n [ERROR] Bad thing happened.\n"
    assert phpstan._message("", out) == "[ERROR] Bad thing happened."
    assert phpstan._message("Note: Using configuration file /p.\n", "Boom\n") == "Boom"
    assert phpstan._message("Note: only\n") == "no message" and phpstan._message("") == "no message"


@pytest.mark.parametrize("value", [0, 0.5, -1, 3601, float("nan"), float("inf"), "5", True])
def test_the_timeout_is_one_second_to_an_hour(value: object) -> None:
    assert _settings(**{"phpstan.timeout_s": value}).timeout_s == 60.0
    assert _settings(**{"phpstan.timeout_s": 3600}).timeout_s == 3600.0


def test_extra_args_as_a_string_on_windows_keep_backslashes_and_lose_quotes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(phpstan, "WINDOWS", True)
    s = _settings(**{"phpstan.extra_args": '-c "C:\\a b\\p.neon" --level=5'})
    assert s.extra_args == ("-c", "C:\\a b\\p.neon", "--level=5")


def test_a_deeply_nested_or_endless_output_is_a_report_error_not_a_crash() -> None:
    with pytest.raises(phpstan.ReportError):
        phpstan.parse_report("{" * 100000)
    with pytest.raises(phpstan.ReportError):
        phpstan.parse_report("{x} " * 100000 + '{"files": {}}')  # beyond MAX_STARTS tries


def test_a_noisy_stderr_does_not_end_the_run(
    tool: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(phpstan, "MAX_STDERR", 1000)
    result = _run(tool, "noisy", root=tmp_path, files=[tmp_path / "A.php"])
    assert result.report is not None and result.report.count == 1
