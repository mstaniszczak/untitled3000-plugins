"""The editor side against API fakes: go to definition, hover and completion for route and
template names, the routes tree, commands, the live reading (a real PHP runs the fixture's
stand-in console) and its fallbacks, refreshing."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

import pytest
from untitled3000 import api

from symfony_map import main as plugin

from .fakes_sf import FakeView, SfContext, SfWindow

needs_php = pytest.mark.skipif(shutil.which("php") is None, reason="php missing")
STATIC = {"live": False}


def start(
    project: Path, settings: dict[str, Any] | None = STATIC, *, trusted: bool = True
) -> tuple[SfContext, SfWindow, plugin.SymfonyMap]:
    window = SfWindow(project)
    ctx = SfContext(window, settings, trusted=trusted)
    sf = plugin.SymfonyMap(ctx)
    sf.activate()
    return ctx, window, sf


def at(text: str, needle: str, offset: int = 1) -> int:
    return text.index(needle) + offset


def view_of(project: Path, rel: str) -> FakeView:
    path = project / rel
    syntax = "twig" if rel.endswith(".twig") else "php"
    return FakeView(path.read_text(encoding="utf-8"), path=path, syntax=syntax)


def test_providers_are_for_php_and_twig(project: Path) -> None:
    ctx, _window, _sf = start(project)
    assert ctx.syntaxes["definition"] == [["php", "twig"], ["yaml", "php", "twig", "dotenv"]]
    assert ctx.syntaxes["hover"] == [["php", "twig"], ["yaml", "php", "twig", "dotenv"]]
    assert ctx.syntaxes["completion"] == [["php", "twig"], ["yaml", "php", "twig"]]
    assert ctx.provider_args["fallback"] == {
        "syntaxes": ["php", "twig", "html"],
        "timeout": plugin.PROVIDER_TIMEOUT,
        "fallback": True,
    }
    assert set(ctx.commands.registered) == {
        "symfony_map.go_to_route",
        "symfony_map.go_to_service",
        "symfony_map.show_autowiring",
        "symfony_map.uses_of_env_variable",
        "symfony_map.toggle_routes_pane",
        "symfony_map.uses_of_template",
        "symfony_map.show_entity_diagram",
        "symfony_map.run_console_command",
        "symfony_map.refresh",
    }


def test_go_to_the_action_of_a_route_and_to_a_template(project: Path) -> None:
    ctx, _window, _sf = start(project)
    twig = view_of(project, "templates/blog/index.html.twig")
    (loc,) = ctx.resolve(ctx.definitions[0](twig, at(twig.text(), "blog_show")))
    assert (loc.path, loc.line) == (project / "src/Controller/BlogController.php", 24)
    assert loc.title == "blog_show → BlogController::show"
    (loc,) = ctx.resolve(ctx.fallbacks[0](twig, at(twig.text(), "blog/_card")))
    assert (loc.path, loc.line) == (project / "templates/blog/_card.html.twig", 0)
    php = view_of(project, "src/Controller/BlogController.php")
    (loc,) = ctx.resolve(ctx.definitions[0](php, at(php.text(), "'blog_index'", 3)))
    assert loc.line == 13
    assert ctx.definitions[0](php, at(php.text(), "AbstractController")) is None
    assert ctx.fallbacks[0](php, at(php.text(), "AbstractController")) is None
    assert ctx.resolve(ctx.fallbacks[0](php, at(php.text(), "blog/index"))) != []


def test_hovers(project: Path) -> None:
    ctx, _window, _sf = start(project)
    twig = view_of(project, "templates/base.html.twig")
    text = twig.text()
    hover = ctx.resolve(ctx.hovers[0](twig, at(text, "app_home")))
    assert hover.markdown == "Route **app_home**\n\n`ANY /` → `App\\Controller\\HomeController`"
    assert text[hover.region.begin : hover.region.end] == "app_home"
    php = FakeView(
        "<?php $this->redirectToRoute('nope'); $this->render('x/y.html.twig');", syntax="php"
    )
    # the source does not see every route (bundles, imports with a prefix): no "not found"
    assert "not known to the source reading" in ctx.resolve(ctx.hovers[0](php, 31)).markdown
    assert "**not found**" in ctx.resolve(ctx.hovers[0](php, 55)).markdown  # a template
    home = view_of(project, "templates/home.html.twig")
    hover = ctx.resolve(ctx.hovers[0](home, at(home.text(), "base")))
    assert hover.markdown == "Template `base.html.twig`\n\n`templates/base.html.twig`"


def test_completion_of_route_and_template_names(project: Path) -> None:
    ctx, _window, _sf = start(project)
    view = FakeView("<?php\nreturn $this->redirectToRoute('blo');\n", syntax="php")
    pos = at(view.text(), "blo'", 3)
    items = ctx.resolve(ctx.completions[0](view, pos))
    assert "blog_show" in [i.label for i in items]
    show = next(i for i in items if i.label == "blog_show")
    assert (show.kind, show.detail) == ("value", "GET|HEAD /blog/{slug}")
    assert view.text()[show.replace.begin : show.replace.end] == "blo"
    twig = FakeView("{% extends '' %}", syntax="twig")
    items = ctx.resolve(ctx.completions[0](twig, 12))
    assert [i.label for i in items][:2] == ["base.html.twig", "blog/_card.html.twig"]
    assert items[0].kind == "file" and items[0].detail == "templates/base.html.twig"
    assert ctx.completions[0](FakeView("<?php $x = 'a", syntax="php"), 13) is None


def test_routes_tree_and_go_to_route(project: Path) -> None:
    ctx, window, _sf = start(project)
    tree = ctx.trees["routes"]
    items = ctx.resolve(tree.provider.children(None))
    assert [i.label for i in items][:3] == [
        "app_admin_dashboard_index",
        "app_home",
        "blog_app_blog_edit",
    ]
    show = next(i for i in items if i.id == "blog_show")
    assert (show.description, show.tooltip) == (
        "GET|HEAD  /blog/{slug}",
        "App\\Controller\\BlogController::show",
    )
    assert tree.provider.children(show) == []
    tree.provider.on_activate(show)
    assert window.opened == [(project / "src/Controller/BlogController.php", 24)]

    ctx.invoke("symfony_map.go_to_route")
    rows, _, placeholder = window.panels[-1]
    assert placeholder == "Route name or path"
    assert ("blog_index  /blog", "GET · BlogController::index") in [(r.text, r.hint) for r in rows]
    window.pick("legacy_feed")
    assert window.opened[-1] == (project / "src/Controller/BlogController.php", 39)
    ctx.invoke("symfony_map.toggle_routes_pane")
    assert ctx.executed[-1] == ("plugins.toggle_pane", {"pane": "symfony_map.routes"})


def test_uses_of_a_template(project: Path) -> None:
    ctx, window, _sf = start(project)
    card = window.add(view_of(project, "templates/blog/_card.html.twig"))
    ctx.invoke("symfony_map.uses_of_template", card)
    rows, _, placeholder = window.panels[-1]
    assert placeholder == "Uses of blog/_card.html.twig"
    assert sorted((r.text, r.hint) for r in rows) == [
        ("blog/index.html.twig", "templates/blog/index.html.twig:4"),
        ("blog/show.html.twig", "templates/blog/show.html.twig:2"),
    ]
    window.pick("blog/index")
    assert window.opened[-1] == (project / "templates/blog/index.html.twig", 3)
    # the template name at the caret wins over the tab's own file; one use opens at once
    php = view_of(project, "src/Controller/HomeController.php")
    caret = at(php.text(), "home.html")
    php.set_selections([api.Region(caret, caret)])
    ctx.invoke("symfony_map.uses_of_template", php)
    assert window.opened[-1] == (project / "src/Controller/HomeController.php", 13)
    php.set_selections([api.Region(0, 0)])
    ctx.invoke("symfony_map.uses_of_template", php)
    assert window.statuses[-1] == "Symfony: no template here (a .twig tab, or a template name)"


def test_entity_diagram_opens_as_markdown_with_its_preview(project: Path) -> None:
    ctx, window, _sf = start(project)
    ctx.invoke("symfony_map.show_entity_diagram")
    text, title, syntax = window.new_files[-1]
    assert (title, syntax) == ("Entities of shop", "markdown")
    assert "```mermaid\nerDiagram\n    Post {" in text
    assert ctx.executed[-1] == ("markdown.toggle_preview", None)


def test_other_projects_are_left_alone(tmp_path: Path) -> None:
    ctx, window, sf = start(tmp_path)
    assert sf.project() is None
    view = FakeView("<?php $this->render('a.html.twig');", syntax="php")
    assert ctx.definitions[0](view, 25) is None and ctx.hovers[0](view, 25) is None
    assert ctx.completions[0](view, 25) is None
    assert ctx.resolve(ctx.trees["routes"].provider.children(None)) == []
    ctx.invoke("symfony_map.go_to_route")
    assert window.statuses == ["Symfony: this is not a Symfony project (no bin/console)"]


@needs_php
def test_live_reading_in_a_trusted_folder(project: Path) -> None:
    ctx, window, sf = start(project, None)
    ctx.invoke("symfony_map.go_to_route")
    rows, _, _ = window.panels[-1]
    assert [r.payload for r in rows] == ["_profiler", "app_home", "blog_show"]  # bin/console's
    p = sf.project()
    assert p is not None and (p.mode, p.note) == ("live", "")
    window.pick("_profiler")
    assert window.statuses[-1] == (
        "Symfony: web_profiler.controller.profiler::panelAction is not in the project"
    )
    ctx.invoke("symfony_map.run_console_command")
    rows, _, _ = window.panels[-1]
    assert [(r.text, r.hint) for r in rows] == [
        ("app:import", "Import products"),
        ("cache:clear", "Clear the cache"),
    ]
    window.pick("cache:clear")
    ctx.run_all()
    text, title, _ = window.new_files[-1]
    assert title == "bin/console cache:clear"
    assert text == "ran cache:clear --no-interaction --no-ansi in shop\n\n[exit code 0]\n"


@needs_php
def test_untrusted_folder_runs_nothing(project: Path) -> None:
    ctx, window, sf = start(project, None, trusted=False)
    ctx.invoke("symfony_map.go_to_route")
    p = sf.project()
    assert p is not None and p.mode == "static" and len(window.panels[-1][0]) == 7
    ctx.invoke("symfony_map.run_console_command")
    assert window.statuses[-1] == (
        "Symfony: not run, this folder is not trusted (Project: Trust This Folder)"
    )
    assert window.new_files == []


def test_a_console_that_fails_falls_back_and_says_why_once(project: Path) -> None:
    ctx, window, sf = start(project, {"php": "no-such-php"})
    ctx.invoke("symfony_map.go_to_route")
    p = sf.project()
    assert p is not None and p.mode == "static" and len(window.panels[-1][0]) == 7
    said = "Symfony: no-such-php not found (setting symfony_map.php) — reading the source only"
    assert window.statuses == [said]
    ctx.invoke("symfony_map.go_to_route")
    assert window.statuses == [said]
    ctx.invoke("symfony_map.run_console_command")  # the commands come from #[AsCommand] then
    assert [r.text for r in window.panels[-1][0]] == ["app:import"]
    window.pick("app:import")
    ctx.run_all()
    assert window.statuses[-1].startswith("Symfony: app:import failed: no-such-php not found")


def test_saving_and_settings_refresh(project: Path) -> None:
    ctx, window, sf = start(project)
    tree = ctx.trees["routes"]
    assert len(ctx.resolve(tree.provider.children(None))) == 7
    controller = project / "src/Controller/HomeController.php"
    controller.write_text(controller.read_text().replace("name: 'app_home'", "name: 'home'"))
    assert "app_home" in [i.id for i in ctx.resolve(tree.provider.children(None))]  # kept
    ctx.events.emit(api.Event("file_saved", view=None, path=project / "README.md"))
    assert tree.refreshes == 0
    ctx.events.emit(api.Event("file_saved", view=None, path=controller))
    assert tree.refreshes == 1
    assert "home" in [i.id for i in ctx.resolve(tree.provider.children(None))]
    ctx.events.emit(api.Event("settings_changed", keys=frozenset({"editor.font_size"})))
    assert tree.refreshes == 1
    ctx.events.emit(api.Event("settings_changed", keys=frozenset({"symfony_map.live"})))
    ctx.events.emit(api.Event("trust_changed"))
    assert tree.refreshes == 3
    ctx.invoke("symfony_map.refresh")
    assert window.statuses[-1] == "Symfony: the project will be read again" and sf.projects


def test_hover_on_a_bundle_template_finds_what_f12_finds(project: Path) -> None:
    ctx, _window, _sf = start(project)
    folder = project / "vendor/acme/shop-bundle/templates"
    folder.mkdir(parents=True)
    (folder / "menu.html.twig").write_text("menu\n", encoding="utf-8")
    (project / "config/packages").mkdir(parents=True, exist_ok=True)
    (project / "config/packages/twig.yaml").write_text(
        "twig:\n    paths:\n        'lib/views': Lib\n", encoding="utf-8"
    )
    (project / "lib/views").mkdir(parents=True)
    (project / "lib/views/x.html.twig").write_text("x\n", encoding="utf-8")
    view = FakeView(
        "{% include '@Shop/menu.html.twig' %}{% include '@Lib/x.html.twig' %}", syntax="twig"
    )
    shop = ctx.resolve(ctx.hovers[0](view, 15)).markdown
    lib = ctx.resolve(ctx.hovers[0](view, 55)).markdown
    assert "vendor/acme/shop-bundle/templates/menu.html.twig" in shop and "not found" not in shop
    assert "lib/views/x.html.twig" in lib and "not found" not in lib
