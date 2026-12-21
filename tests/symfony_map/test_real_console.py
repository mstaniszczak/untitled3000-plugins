"""The real ``bin/console`` of a Symfony project against the static reading. Switched on by
environment variables only: ``PHP_XDEBUG_PHP`` (a php executable) and ``PHP_XDEBUG_DEMO`` (a
Symfony project, e.g. the Symfony demo). The project is copied into a folder with a space
and non-ASCII letters; the original is never touched."""

from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest

from symfony_map import console, scan

from .fakes_sf import listing

PHP = os.environ.get("PHP_XDEBUG_PHP", "")
DEMO = Path(os.environ.get("PHP_XDEBUG_DEMO", "."))

pytestmark = pytest.mark.skipif(
    not PHP or not (DEMO / "bin" / "console").is_file(),
    reason="set PHP_XDEBUG_PHP and PHP_XDEBUG_DEMO",
)


@pytest.fixture(scope="module")
def demo(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("żółty sklep") / "demo copy"
    skip = shutil.ignore_patterns("var", ".git", "node_modules")
    shutil.copytree(DEMO, root, ignore=skip)
    return root


def test_routes_from_the_console_match_the_static_reading(demo: Path) -> None:
    psr4 = scan.Psr4.read(demo)
    text = console.run(
        [PHP], "bin/console", ["debug:router", "--format=json"], cwd=demo, timeout=120
    )
    live = {r.name: r for r in console.parse_routes(text, psr4, demo)}
    static = {r.name: r for r in scan.read_routes(demo, psr4, listing(demo))}
    assert static, "the static reading found no routes"
    # Differences, all explained: the demo imports its controllers with a `/{_locale}` prefix
    # (config/routes/attributes.yaml: a resource import, which only the console resolves) and
    # the console lists the methods an attribute does not name (HEAD with GET).
    for name, route in static.items():
        assert name in live, f"static route {name} unknown to the console"
        assert route.path in (live[name].path, live[name].path.removeprefix("/{_locale}")), name
        assert set(route.methods) <= set(live[name].methods), name
    extra = sorted(set(live) - set(static))
    # what only the console knows: routes of bundles (profiler, wdt, ...), all with a name
    # that starts with "_" or a controller that is not in the project's own files
    assert all(n.startswith("_") or not live[n].file for n in extra), extra


def test_console_commands_are_listed(demo: Path) -> None:
    text = console.run([PHP], "bin/console", ["list", "--format=json"], cwd=demo, timeout=120)
    names = {c.name for c in console.parse_commands(text)}
    assert {"cache:clear", "debug:router"} <= names
    static = {c.name for c in scan.read_commands(demo, scan.Psr4.read(demo), listing(demo))}
    assert static <= names


def test_a_failing_console_says_so(demo: Path) -> None:
    with pytest.raises(console.ConsoleError, match=r"failed|not found|Command"):
        console.run([PHP], "bin/console", ["no:such-command"], cwd=demo, timeout=120)


def test_missing_php(demo: Path) -> None:
    with pytest.raises(console.ConsoleError, match="not found"):
        console.run([str(demo / "nope" / "php.exe")], "bin/console", ["list"], cwd=demo, timeout=5)


def test_a_php_path_with_a_space(demo: Path, tmp_path: Path) -> None:
    folder = tmp_path / "php z odstępem"
    shutil.copytree(Path(PHP).parent, folder)
    out = console.run(
        [str(folder / Path(PHP).name)],
        "bin/console",
        ["list", "--format=json"],
        cwd=demo,
        timeout=120,
    )
    assert console.parse_commands(out)
