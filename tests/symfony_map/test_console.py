"""The live reading: parsing ``bin/console``'s JSON, and running the fixture's stand-in
console with a real PHP (skipped without one)."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from symfony_map import console, scan

needs_php = pytest.mark.skipif(shutil.which("php") is None, reason="php missing")


def test_argv() -> None:
    php = ["docker", "exec", "app", "php"]
    assert console.argv(php, "bin/console", ["list", "--format=json"]) == [
        "docker", "exec", "app", "php", "bin/console", "list", "--format=json",
        "--no-interaction", "--no-ansi",
    ]  # fmt: skip


def test_parse_routes(project: Path) -> None:
    text = """Deprecated: noise before the JSON
{"blog_show": {"path": "/blog/{slug}", "method": "GET|HEAD",
               "defaults": {"_controller": "App\\\\Controller\\\\BlogController::show"}},
 "api": {"path": "/api", "method": "ANY", "defaults": {}},
 "bad": 3}"""
    api, show = console.parse_routes(text, scan.Psr4.read(project))
    assert (api.name, api.path, api.methods, api.controller, api.file) == (
        "api",
        "/api",
        (),
        "",
        "",
    )
    assert (show.methods, show.line) == (("GET", "HEAD"), 24)
    assert Path(show.file) == project / "src/Controller/BlogController.php"
    for bad in ("", "[1]", "{broken"):
        with pytest.raises(console.ConsoleError):
            console.parse_routes(bad, scan.Psr4.read(project))


def test_parse_commands() -> None:
    text = (
        '{"commands": [{"name": "b:x", "description": "B"}, {"name": "a", "hidden": true},'
        ' {"name": "a:y"}]}'
    )
    assert [(c.name, c.description) for c in console.parse_commands(text)] == [
        ("a:y", ""),
        ("b:x", "B"),
    ]
    with pytest.raises(console.ConsoleError, match="no commands"):
        console.parse_commands("{}")


@needs_php
def test_run_the_console(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    out = console.run(["php"], "bin/console", ["cache:clear"], cwd=project, timeout=30)
    assert out == "ran cache:clear --no-interaction --no-ansi in shop\n"
    routes = console.parse_routes(
        console.run(
            ["php"], "bin/console", ["debug:router", "--format=json"], cwd=project, timeout=30
        ),
        scan.Psr4.read(project),
    )
    assert [r.name for r in routes] == ["_profiler", "app_home", "blog_show"]
    assert routes[1].line == 11  # App\Controller\HomeController: its __invoke
    monkeypatch.setenv("FAKE_CONSOLE_FAIL", "1")
    with pytest.raises(console.ConsoleError, match=r"exit 1\): The kernel could not boot"):
        console.run(["php"], "bin/console", ["list"], cwd=project, timeout=30)


def test_run_failures(project: Path) -> None:
    with pytest.raises(
        console.ConsoleError, match=r"no-such-php not found \(setting symfony_map.php\)"
    ):
        console.run(["no-such-php"], "bin/console", ["list"], cwd=project, timeout=5)
