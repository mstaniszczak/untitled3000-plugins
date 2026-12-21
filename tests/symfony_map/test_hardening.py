"""Limits and containment: the console is started only on request, ends on time and with its
children, is bounded; nothing outside the project is read; hostile text costs time in
proportion to its size."""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import Any

import pytest

from symfony_map import console, index, lookup, php, scan, translations
from symfony_map import main as plugin

from .fakes_sf import FakeView, SfContext, SfWindow, listing

ROUTES = {"fresh": {"path": "/f", "method": "GET", "defaults": {"_controller": "App\\X::y"}}}
SCRIPT = (
    "import sys, pathlib, json\n"
    "pathlib.Path('ran.txt').write_text(' '.join(sys.argv[1:]))\n"
    f"print(json.dumps({ROUTES!r}))\n"
)


def python_console(project: Path, body: str = SCRIPT) -> None:
    (project / "bin" / "console").write_text(body, encoding="utf-8")


def start(project: Path, **settings: Any) -> tuple[SfContext, plugin.SymfonyMap]:
    ctx = SfContext(SfWindow(project), {"php": [sys.executable], **settings})
    sf = plugin.SymfonyMap(ctx)
    sf.activate()
    return ctx, sf


def test_hover_completion_and_definition_never_start_the_console(project: Path) -> None:
    python_console(project)
    ctx, _sf = start(project)
    text = "{{ path('fresh') }}"
    view = FakeView(text, path=project / "templates/x.html.twig", syntax="twig")
    ctx.resolve(ctx.hovers[0](view, 10))
    ctx.resolve(ctx.completions[0](view, 10))
    ctx.resolve(ctx.definitions[0](view, 10))
    ctx.resolve(ctx.fallbacks[0](view, 10))
    assert not (project / "ran.txt").exists()
    ctx.invoke("symfony_map.go_to_route")  # asked for: now it runs
    assert (project / "ran.txt").read_text().startswith("debug:router")


def test_an_untrusted_folder_runs_nothing(project: Path) -> None:
    python_console(project)
    ctx = SfContext(SfWindow(project), {"php": [sys.executable]}, trusted=False)
    plugin.SymfonyMap(ctx).activate()
    ctx.invoke("symfony_map.go_to_route")
    ctx.invoke("symfony_map.run_console_command", command="list")
    assert not (project / "ran.txt").exists()


def test_console_time_limit_and_output_bound(project: Path) -> None:
    python_console(project, "import time\ntime.sleep(30)\n")
    start_at = time.monotonic()
    with pytest.raises(console.ConsoleError, match="took longer"):
        console.run([sys.executable], "bin/console", ["list"], cwd=project, timeout=0.5)
    assert time.monotonic() - start_at < 10
    python_console(project, "import sys\nsys.stdout.write('x' * 5_000_000)\n")
    out = console.run(
        [sys.executable], "bin/console", ["list"], cwd=project, timeout=20, max_output=1000
    )
    assert len(out) == 1000


def test_console_script_must_be_inside_the_project(project: Path, tmp_path: Path) -> None:
    (tmp_path / "evil").write_text("print(1)\n")
    with pytest.raises(console.ConsoleError, match="not a file of the project"):
        console.run([sys.executable], "../evil", ["list"], cwd=project, timeout=5)
    with pytest.raises(console.ConsoleError, match="not found"):
        console.run(["no-such-program-here"], "bin/console", ["list"], cwd=project, timeout=5)


def test_a_bare_program_name_is_never_taken_from_the_project(project: Path) -> None:
    (project / "php.exe").write_text("x")
    (project / "php").write_text("x")
    assert console.find_program("php", project, {"PATH": ""}) is None
    assert console.find_program("php", project, {"PATH": "relative"}) is None


def test_composer_paths_outside_the_project_are_not_used(project: Path, tmp_path: Path) -> None:
    outside = tmp_path / "secret"
    outside.mkdir()
    (outside / "Leak.php").write_text("<?php class Leak {}")
    (project / "composer.json").write_text(
        json.dumps({"autoload": {"psr-4": {"Out\\\\": "../secret/", "App\\\\": "src/"}}})
    )
    psr4 = scan.Psr4.read(project)
    assert [prefix for prefix, _ in psr4.roots] == ["App"]
    assert psr4.file_of("Out\\Leak") is None


def test_files_outside_the_project_are_not_read(project: Path, tmp_path: Path) -> None:
    (tmp_path / "outside.txt").write_text("secret")
    files = index.index_for(str(project), listing(project))
    assert files.read(tmp_path / "outside.txt") is None
    assert files.read(project / "composer.json") is not None


def test_a_cancelled_search_stops(project: Path) -> None:
    budget = index.Budget()
    budget.cancel.set()
    files = index.index_for(str(project), listing(project), None, budget)
    with pytest.raises(index.Cancelled):
        files.files((".php",))
        files.read(project / "composer.json")


def _cost(make: Any, n: int) -> float:
    text = make(n)
    started = time.perf_counter()
    translations.xliff_keys(text)
    translations.nested_keys(text)
    translations.yaml_keys(text)
    php.attributes(text)
    return time.perf_counter() - started


@pytest.mark.parametrize(
    "make",
    [
        lambda n: "<trans-unit " * n,
        lambda n: "/* " * n,
        lambda n: "#[" * n,
        lambda n: "'a' => [" * n,
        lambda n: "a:\n  " * n,
    ],
)
def test_hostile_text_costs_in_proportion(make: Any) -> None:
    small, big = 4000, 16000
    _cost(make, 100)  # warm up
    t1, t4 = _cost(make, small), _cost(make, big)
    assert t4 < max(t1 * 12, 0.5), (t1, t4)


def test_hostile_markup_around_the_caret_is_bounded() -> None:
    from symfony_map import stimulus

    text = "<a " + 'b=">" ' * 200_000
    started = time.perf_counter()
    stimulus.attribute_at(text, len(text) // 2)
    assert time.perf_counter() - started < 1.0
    files = index.index_for(None)
    assert lookup.definitions(files, "html", "", text, len(text) // 2) == []


def test_the_static_reading_stops_when_cancelled_or_out_of_time(project: Path) -> None:
    psr4, paths = scan.Psr4.read(project), listing(project)
    for budget in (index.Budget(0.0), index.Budget()):
        if budget.deadline == 0.0:
            pass
        else:
            budget.cancel.set()
        for read in (scan.read_routes, scan.read_commands, scan.read_entities):
            with pytest.raises(index.Cancelled):
                read(project, psr4, paths, budget)
        with pytest.raises(index.Cancelled):
            scan.template_uses(project, "base.html.twig", psr4, paths, budget)
    assert scan.read_routes(project, psr4, paths, index.Budget(time.monotonic() + 60))


def test_what_is_kept_is_freed_by_one_reused_timer(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(index, "IDLE_SECONDS", 0.2)
    index.forget()
    index.index_for(str(project), listing(project))
    first = index._timer
    index.index_for(str(project), listing(project))
    assert first is not None and index._timer is first  # one timer, reused
    deadline = time.monotonic() + 5
    while index._stores and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not index._stores and index._timer is None
    index.forget()


def test_console_command_runs_the_whole_command(project: Path) -> None:
    script = project / "wrapper.py"
    script.write_text("import sys\nprint('wrapped', ' '.join(sys.argv[1:]))\n", encoding="utf-8")
    out = console.run(
        [],
        "ignored",
        ["list"],
        cwd=project,
        timeout=20,
        command_line=[sys.executable, str(script)],
    )
    assert out.strip() == "wrapped list --no-interaction --no-ansi"
    with pytest.raises(console.ConsoleError, match="console_command"):
        console.run([], "x", ["list"], cwd=project, timeout=5, command_line=["no-such-program-xyz"])
