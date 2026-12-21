"""The console runs only from a command of the user; a failing command still shows its output;
one console per project at a time; a cancelled reading kills the process; a reading that began
before a save is not stored."""

from __future__ import annotations

import asyncio
import sys
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from untitled3000 import api

from symfony_map import console, scan
from symfony_map import main as plugin

from .fakes_sf import FakeView, SfContext, SfWindow

ANSWER = (
    "import sys, pathlib, json\n"
    "pathlib.Path('ran.txt').write_text(pathlib.Path('ran.txt').read_text() + ' '.join(sys.argv[1:2]) + '\\n'"
    " if pathlib.Path('ran.txt').exists() else ' '.join(sys.argv[1:2]) + '\\n')\n"
    "if sys.argv[1] == 'list':\n"
    "    print(json.dumps({'commands': [{'name': 'app:x', 'description': ''}]}))\n"
    "else:\n"
    "    print(json.dumps({'live_only': {'path': '/l', 'method': 'GET', 'defaults': {}}}))\n"
)


def start(project: Path, script: str = ANSWER) -> tuple[SfContext, plugin.SymfonyMap]:
    (project / "bin" / "console").write_text(script, encoding="utf-8")
    ctx = SfContext(SfWindow(project), {"php": [sys.executable]})
    sf = plugin.SymfonyMap(ctx)
    sf.activate()
    return ctx, sf


def runs(project: Path) -> list[str]:
    path = project / "ran.txt"
    return path.read_text().split() if path.exists() else []


def children(ctx: SfContext) -> list[Any]:
    return ctx.resolve(ctx.trees["routes"].provider.children(None))


def test_the_pane_loaded_by_the_editor_never_starts_the_console(project: Path) -> None:
    ctx, _sf = start(project)
    names = {i.label for i in children(ctx)}  # a restored pane: the editor asks for the items
    assert "blog_show" in names and runs(project) == []


def test_saves_settings_and_trust_keep_the_last_list_and_start_nothing(project: Path) -> None:
    ctx, sf = start(project)
    ctx.invoke("symfony_map.toggle_routes_pane")  # the user opens the pane: one console call
    assert runs(project) == ["debug:router"]
    assert {i.label for i in children(ctx)} == {"live_only"}
    ctx.events.emit(api.Event("file_saved", view=None, path=project / "src/Controller/X.php"))
    ctx.events.emit(api.Event("settings_changed", keys=frozenset({"symfony_map.timeout"})))
    ctx.events.emit(api.Event("trust_changed"))
    items = children(ctx)
    assert runs(project) == ["debug:router"]  # nothing new
    assert items[0].label.startswith("May be out of date")  # the last list, marked
    assert "live_only" in {i.label for i in items}
    ctx.invoke("symfony_map.refresh")  # the user asks again
    assert runs(project) == ["debug:router", "debug:router"]
    assert not children(ctx)[0].label.startswith("May be out of date")
    assert sf.projects


def test_hover_after_a_save_uses_the_source_not_a_stale_list(project: Path) -> None:
    ctx, _sf = start(project)
    ctx.invoke("symfony_map.toggle_routes_pane")
    ctx.events.emit(api.Event("file_saved", view=None, path=project / "src/Controller/X.php"))
    twig = FakeView(
        "{{ path('blog_show') }}", path=project / "templates/x.html.twig", syntax="twig"
    )
    hover = ctx.resolve(ctx.hovers[0](twig, 12))
    assert "blog_show" in hover.markdown and "not found" not in hover.markdown
    assert runs(project) == ["debug:router"]


def test_framework_routes_come_last(project: Path) -> None:
    ctx, _sf = start(project)
    ctx.invoke("symfony_map.toggle_routes_pane")
    labels = [i.label for i in children(ctx)]
    assert labels == sorted(labels, key=lambda n: (n.startswith("_"), n))


def test_a_failing_command_still_opens_its_output(project: Path) -> None:
    script = (
        "import sys\nprint('partial output')\nsys.stderr.write('boom happened\\n')\nsys.exit(3)\n"
    )
    ctx, _sf = start(project, script)
    ctx.invoke("symfony_map.run_console_command", command="app:fail")
    (text, title, _syntax) = ctx._window.new_files[-1]  # type: ignore[union-attr]
    assert title == "bin/console app:fail"
    assert "partial output" in text and "boom happened" in text and "exit code 3" in text


def test_a_timed_out_command_shows_what_it_printed(project: Path) -> None:
    script = "import sys, time\nprint('so far', flush=True)\ntime.sleep(60)\n"
    ctx = SfContext(SfWindow(project), {"php": [sys.executable], "command_timeout": 1})
    (project / "bin" / "console").write_text(script, encoding="utf-8")
    plugin.SymfonyMap(ctx).activate()
    started = time.monotonic()
    ctx.invoke("symfony_map.run_console_command", command="app:slow")
    assert time.monotonic() - started < 20
    text = ctx._window.new_files[-1][0]  # type: ignore[union-attr]
    assert "so far" in text and "time limit" in text


@pytest.mark.parametrize("name", ["--help", "-v", "a b", "a;b", "", "x\ny", "a|b"])
def test_command_names_are_checked(project: Path, name: str) -> None:
    ctx, _sf = start(project)
    ctx.invoke("symfony_map.run_console_command", command=name or "?")
    assert runs(project) == [] and not ctx._window.new_files  # type: ignore[union-attr]
    assert not scan.valid_command(name)
    assert [
        c.name for c in console.parse_commands('{"commands": [{"name": "--x"}, {"name": "a:b"}]}')
    ] == ["a:b"]


def test_one_console_per_project_at_a_time(project: Path) -> None:
    script = (
        "import pathlib, time\n"
        "lock = pathlib.Path('lock.txt')\n"
        "assert not lock.exists(), 'two consoles at once'\n"
        "lock.write_text('1')\ntime.sleep(0.4)\nlock.unlink()\n"
        'print(\'{"commands": [], "x": {}}\')\n'
    )
    ctx, sf = start(project, script)
    p = sf.project()
    assert p is not None

    async def both() -> None:
        cfg = sf.config()
        await asyncio.gather(sf.asked_routes(p, cfg), sf.asked_commands(p, cfg))

    asyncio.run(both())
    assert p.mode == "live"  # neither console failed with "two consoles at once"


def test_cancel_kills_the_console(project: Path) -> None:
    (project / "bin" / "console").write_text("import time\ntime.sleep(60)\n", encoding="utf-8")
    cancel = threading.Event()
    threading.Timer(0.5, cancel.set).start()
    started = time.monotonic()
    with pytest.raises(console.ConsoleError, match="cancelled"):
        console.run(
            [sys.executable], "bin/console", ["list"], cwd=project, timeout=60, cancel=cancel
        )
    assert time.monotonic() - started < 10


def test_a_reading_that_began_before_a_save_is_not_stored(project: Path) -> None:
    script = "import time, json\ntime.sleep(0.6)\nprint(json.dumps({'old': {'path': '/o', 'defaults': {}}}))\n"
    ctx, sf = start(project, script)
    p = sf.project()
    assert p is not None

    async def scenario() -> list[scan.Route]:
        task = asyncio.ensure_future(sf.asked_routes(p, sf.config()))
        await asyncio.sleep(0.2)
        p.forget()  # a save arrives while the console runs
        return await task

    routes = asyncio.run(scenario())
    assert [r.name for r in routes] == ["old"]
    assert p.routes is None  # not stored: it is older than the save


def test_forget_and_project_read_no_file_on_the_gui_thread(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx, sf = start(project)
    p = sf.project()
    assert p is not None
    main_thread = threading.current_thread()
    real = scan.read_json

    def guard(*a: Any, **k: Any) -> Any:
        assert threading.current_thread() is not main_thread, "composer.json read on the GUI thread"
        return real(*a, **k)

    monkeypatch.setattr(scan, "read_json", guard)
    p.forget()
    plain = project.parent / "plain"
    plain.mkdir()
    (plain / "composer.json").write_text('{"require": {"symfony/framework-bundle": "^7"}}')
    ctx2 = SfContext(SfWindow(plain), {})
    sf2 = plugin.SymfonyMap(ctx2)
    sf2.activate()
    assert sf2.project() is None  # asked once, in a thread
    ctx2.run_all()
    assert sf2.project() is not None
