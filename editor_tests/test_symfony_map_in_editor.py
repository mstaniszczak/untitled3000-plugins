"""The ``symfony_map`` plugin inside the real editor (plugin API 1.9.0, editor 0.10.1) together
with the ``php`` pack: the Routes pane, Go to Route, the console command picker, F12 on a route
name (PHP and Twig), on a template, a translation key and a Stimulus controller - one target and
no second list - an untrusted folder (no PHP process, the static answer), the entity diagram.
Older editors skip it."""

from __future__ import annotations

import json
import shutil
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from conftest import pump
from untitled3000 import api

pytestmark = pytest.mark.skipif(
    not hasattr(api, "OutlineItem"), reason="needs plugin API 1.9.0 (editor 0.10.1)"
)

REPO = Path(__file__).resolve().parent.parent
FIXTURE = REPO / "tests" / "symfony_map" / "fixture_project"
MODULE = "u3k_plugins.symfony_map.main"
TIMEOUT = 60

CONSOLE = (
    "import sys, pathlib, json\n"
    "pathlib.Path('ran.txt').write_text(' '.join(sys.argv[1:]))\n"
    "if sys.argv[1] == 'list':\n"
    "    print(json.dumps({'commands': [{'name': 'app:import', 'description': 'Import'}]}))\n"
    "else:\n"
    "    print(json.dumps({'live_only': {'path': '/live', 'method': 'GET', 'defaults': {}}}))\n"
)


def make_home(tmp_path: Path, packs: tuple[str, ...] = ("symfony_map", "php")) -> Path:
    home = tmp_path / "home"
    plugins = home / "data" / "plugins"
    plugins.mkdir(parents=True)
    for name in packs:
        shutil.copytree(
            REPO / name, plugins / name, ignore=shutil.ignore_patterns("__pycache__", "tests")
        )
    (home / "data" / "plugins.json").write_text(
        json.dumps({name: {"enabled": True} for name in packs})
    )
    (home / "config").mkdir(exist_ok=True)
    (home / "config" / "settings.jsonc").write_text(
        json.dumps({"symfony_map": {"php": [sys.executable]}})
    )
    return home


def make_project(tmp_path: Path) -> Path:
    root = tmp_path / "shop żółty"
    shutil.copytree(FIXTURE, root)
    (root / "bin" / "console").write_text(CONSOLE, encoding="utf-8")
    (root / "translations").mkdir(exist_ok=True)
    (root / "translations" / "messages.en.yaml").write_text(
        "blog:\n    title: Blog\n", encoding="utf-8"
    )
    (root / "assets" / "controllers").mkdir(parents=True, exist_ok=True)
    (root / "assets" / "controllers" / "hello_controller.js").write_text(
        "export default class {}\n", encoding="utf-8"
    )
    return root


def plugin() -> Any:
    return sys.modules[MODULE]._plugin


@pytest.fixture
def sf_home(tmp_path: Path) -> Path:
    """The plugins installed into the editor's U3K_HOME (before the editor starts)."""
    return make_home(tmp_path)


@pytest.fixture
def frame(sf_home: Path, tmp_path: Path, u3k: Any) -> Iterator[tuple[Any, Path]]:
    project = make_project(tmp_path)
    host = u3k.app.plugins
    host.start(defer=False)
    assert host.records["symfony_map"].state in ("inactive", "active"), host.records[
        "symfony_map"
    ].error
    u3k.open_folder(project)
    assert pump(lambda: u3k.project_root == project.resolve(), timeout=TIMEOUT)
    from tests.ui.conftest import wait_project

    wait_project(u3k, timeout=20)
    yield u3k, project
    host.shutdown()
    for mod in [m for m in sys.modules if m.startswith("u3k_plugins")]:
        del sys.modules[mod]


def open_file(frame: Any, path: Path, text: str | None = None) -> Any:
    if text is not None:
        path.write_text(text, encoding="utf-8")
    frame.open_file(path)
    assert pump(lambda: frame.find_view(path.resolve()) is not None, timeout=TIMEOUT)
    view = frame.find_view(path.resolve())
    frame.focus_view(view)
    return view


def f12(frame: Any, view: Any, needle: str, at: int = 2) -> None:
    text = view.GetText()
    view.GotoPos(len(text[: text.index(needle) + at].encode("utf-8")))
    frame.focus_view(view)
    assert frame.run_command("lsp.goto_definition")


def arrived(frame: Any, target: Path) -> bool:
    v = frame.active_view()
    return v is not None and v.buffer.path == target.resolve()


def test_f12_on_a_route_name_in_php_and_twig(frame: tuple[Any, Path]) -> None:
    editor, root = frame
    controller = root / "src/Controller/BlogController.php"
    view = open_file(editor, controller)
    f12(editor, view, "'blog_index'")

    def on_index() -> bool:  # the target is in the same tab: wait for the caret, not the tab
        v = editor.active_view()
        return arrived(editor, controller) and v.LineFromPosition(v.GetCurrentPos()) == 13

    assert pump(on_index, timeout=TIMEOUT)  # public function index
    twig = open_file(editor, root / "templates/blog/index.html.twig")
    f12(editor, twig, "blog_show")
    assert pump(lambda: arrived(editor, controller) and editor.active_view() is not twig, TIMEOUT)


def test_f12_on_a_template_a_key_and_a_controller_gives_one_target(
    frame: tuple[Any, Path],
) -> None:
    editor, root = frame
    view = open_file(editor, root / "templates/blog/index.html.twig")
    f12(editor, view, "blog/_card")
    assert pump(lambda: arrived(editor, root / "templates/blog/_card.html.twig"), TIMEOUT)
    page = root / "templates/page.html.twig"
    view = open_file(
        editor, page, "<div data-controller=\"hello\">{{ 'blog.title'|trans }}</div>\n"
    )
    f12(editor, view, "hello")
    assert pump(lambda: arrived(editor, root / "assets/controllers/hello_controller.js"), TIMEOUT)
    view = open_file(editor, page)
    f12(editor, view, "blog.title")
    assert pump(lambda: arrived(editor, root / "translations/messages.en.yaml"), TIMEOUT)


def test_the_routes_pane_go_to_route_and_commands_use_the_console(
    frame: tuple[Any, Path],
) -> None:
    editor, root = frame
    open_file(editor, root / "src/Controller/BlogController.php")
    offered: list[Any] = []
    picks: list[Any] = []
    window_type = type(plugin().ctx.window)
    real_panel = window_type.quick_panel
    window_type.quick_panel = lambda self, items, pick, **kw: (
        offered.extend(items),
        picks.append(pick),
    )
    try:
        assert editor.run_command("symfony_map.toggle_routes_pane")
        assert pump(lambda: (p := plugin().projects.get(root.resolve())) and p.routes, TIMEOUT)
        assert (root / "ran.txt").read_text().startswith("debug:router")
        assert editor.run_command("symfony_map.go_to_route")
        assert pump(lambda: bool(offered), timeout=TIMEOUT)
        assert {i.payload for i in offered} == {"live_only"}  # the console's list, not the source
        assert editor.run_command("symfony_map.run_console_command")
        assert pump(lambda: len(offered) > 1, timeout=TIMEOUT)
        assert offered[-1].payload == "app:import"
    finally:
        window_type.quick_panel = real_panel


def test_an_untrusted_folder_starts_no_php_and_answers_from_the_source(
    frame: tuple[Any, Path],
) -> None:
    editor, root = frame
    controller = root / "src/Controller/BlogController.php"
    twig = open_file(editor, root / "templates/blog/index.html.twig")
    assert pump(lambda: MODULE in sys.modules, timeout=TIMEOUT)  # activated by the syntax
    editor.app.trust.store.untrust(root.parent)
    assert not editor.app.trust.is_trusted(root)
    plugin().forget_all()
    f12(editor, twig, "blog_show")
    assert pump(lambda: arrived(editor, controller), timeout=TIMEOUT)  # the static reading
    assert editor.run_command("symfony_map.toggle_routes_pane")
    assert pump(lambda: (p := plugin().projects.get(root.resolve())) and p.routes, TIMEOUT)
    assert {r.name for r in plugin().projects[root.resolve()].routes} >= {"blog_index", "blog_show"}
    assert editor.run_command("symfony_map.run_console_command", {"command": "list"})
    pump(lambda: False, timeout=1.0)
    assert not (root / "ran.txt").exists()


def test_the_entity_diagram(frame: tuple[Any, Path]) -> None:
    editor, root = frame
    open_file(editor, root / "src/Controller/BlogController.php")
    assert editor.run_command("symfony_map.show_entity_diagram")
    assert pump(
        lambda: (v := editor.active_view()) is not None and "erDiagram" in v.GetText(), TIMEOUT
    )
    assert "Post" in editor.active_view().GetText()


@pytest.fixture
def bare_home(tmp_path: Path) -> Path:
    return make_home(tmp_path, ("symfony_map",))


def test_without_the_php_pack_commands_and_html_still_work(
    bare_home: Path, tmp_path: Path, u3k: Any
) -> None:
    """No ``php`` pack: there is no PHP or Twig syntax, so those files do not activate the
    plugin, but its commands (a contributed command is always an activation) and the HTML
    files (Stimulus attributes) work."""
    root = make_project(tmp_path)
    host = u3k.app.plugins
    host.start(defer=False)
    try:
        u3k.open_folder(root)
        assert pump(lambda: u3k.project_root == root.resolve(), timeout=TIMEOUT)
        assert MODULE not in sys.modules  # nothing has activated it yet
        open_file(u3k, root / "config" / "routes.yaml")
        assert u3k.run_command("symfony_map.refresh")  # a command: activates it
        assert pump(lambda: MODULE in sys.modules, timeout=TIMEOUT)
        assert u3k.run_command("symfony_map.toggle_routes_pane")
        assert pump(lambda: (p := plugin().projects.get(root.resolve())) and p.routes, TIMEOUT)
        view = open_file(
            u3k, root / "templates" / "x.html", '<div data-controller="hello"></div>\n'
        )
        f12(u3k, view, "hello")
        assert pump(lambda: arrived(u3k, root / "assets/controllers/hello_controller.js"), TIMEOUT)
    finally:
        host.shutdown()
        for mod in [m for m in sys.modules if m.startswith("u3k_plugins")]:
            del sys.modules[mod]


def test_services_autowiring_and_env_variables(frame: tuple[Any, Path]) -> None:
    editor, root = frame
    (root / "config/services.yaml").write_text(
        "services:\n    _defaults:\n        autowire: true\n    App\\:\n"
        "        resource: '../src/'\n    app.clock:\n        class: App\\Clock\n"
        "        arguments: ['%env(ZONE)%']\n    app.other: '@app.clock'\n",
        encoding="utf-8",
    )
    (root / ".env").write_text("ZONE=UTC\n", encoding="utf-8")
    clock = root / "src/Clock.php"
    clock.write_text("<?php\nnamespace App;\n\nclass Clock\n{\n}\n", encoding="utf-8")
    user = root / "src/Watch.php"
    user.write_text(
        "<?php\nnamespace App;\n\nclass Watch\n{\n"
        "    public function __construct(private Clock $clock)\n    {\n    }\n}\n",
        encoding="utf-8",
    )
    editor.app.trust.store.untrust(root.parent)  # the source reading only
    yaml = open_file(editor, root / "config/services.yaml")
    assert pump(lambda: MODULE in sys.modules, timeout=TIMEOUT)  # YAML wakes the plugin
    f12(editor, yaml, "ZONE")
    assert pump(lambda: arrived(editor, root / ".env"), timeout=TIMEOUT)
    f12(editor, yaml, "App\\Clock", at=6)
    assert pump(lambda: arrived(editor, clock), timeout=TIMEOUT)
    offered: list[Any] = []
    window_type = type(plugin().ctx.window)
    real_panel = window_type.quick_panel
    window_type.quick_panel = lambda self, items, pick, **kw: offered.append((items, pick))
    try:
        open_file(editor, user)
        assert editor.run_command("symfony_map.show_autowiring")
        assert pump(lambda: bool(offered), timeout=TIMEOUT)
        ((row,), pick) = offered[0]
        assert row.text == "$clock  →  App\\Clock"
        pick(row)
        assert pump(lambda: arrived(editor, clock), timeout=TIMEOUT)
    finally:
        window_type.quick_panel = real_panel


def test_a_parameter_in_twig_and_php(frame: tuple[Any, Path]) -> None:
    editor, root = frame
    defaults = root / "config/modules_defaults.yaml"  # loaded by the project's own Kernel.php
    defaults.write_text("parameters:\n    app_popup: 1800\n", encoding="utf-8")
    page = root / "templates/popup.html.twig"
    page.write_text(
        "<script>\n    {% set popup = parameter('app_popup') %}\n</script>\n", encoding="utf-8"
    )
    user = root / "src/Popup.php"
    user.write_text(
        "<?php\nnamespace App;\n\nclass Popup\n{\n    public function time(): int\n    {\n"
        "        return $this->container->getParameter('app_popup');\n    }\n}\n",
        encoding="utf-8",
    )
    editor.app.trust.store.untrust(root.parent)  # the source reading only
    for path in (page, user):
        view = open_file(editor, path)
        assert pump(lambda: MODULE in sys.modules, timeout=TIMEOUT)
        f12(editor, view, "'app_popup'")
        assert pump(lambda: arrived(editor, defaults), timeout=TIMEOUT)
