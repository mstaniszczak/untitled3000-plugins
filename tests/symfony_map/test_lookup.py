"""Go to definition beyond routes (``lookup.py``): Twig functions / filters / tests,
templates (also of bundles), macros, blocks, message keys, Stimulus — against a small
project written to disk — and the same through the plugin's definition provider."""

from __future__ import annotations

from pathlib import Path

import pytest

from symfony_map import index, lookup
from symfony_map import main as plugin

from .fakes_sf import FakeView, SfContext, SfWindow

FILES: dict[str, str] = {
    "composer.json": (
        "{\n"
        '    "autoload": {"psr-4": {"App\\\\": "src/"}},\n'
        '    "autoload-dev": {"psr-4": {"App\\\\Tests\\\\": "tests/"}}\n'
        "}"
    ),
    "vendor/composer/autoload_psr4.php": (
        "<?php\n"
        "$vendorDir = dirname(__DIR__);\n"
        "$baseDir = dirname($vendorDir);\n"
        "return array(\n"
        "    'Symfony\\\\Bundle\\\\FrameworkBundle\\\\' => "
        "array($vendorDir . '/symfony/framework-bundle'),\n"
        "    'Symfony\\\\Bridge\\\\Twig\\\\' => array($vendorDir . '/symfony/twig-bridge'),\n"
        "    'App\\\\' => array($baseDir . '/src'),\n"
        ");\n"
    ),
    "vendor/symfony/twig-bridge/Extension/RoutingExtension.php": (
        "<?php\n"
        "namespace Symfony\\Bridge\\Twig\\Extension;\n"
        "\n"
        "use Twig\\Extension\\AbstractExtension;\n"
        "use Twig\\TwigFunction;\n"
        "\n"
        "final class RoutingExtension extends AbstractExtension\n"
        "{\n"
        "    public function getFunctions(): array\n"
        "    {\n"
        "        return [\n"
        "            new TwigFunction('url', $this->getUrl(...)),\n"
        "            new TwigFunction('path', $this->getPath(...)),\n"
        "        ];\n"
        "    }\n"
        "\n"
        "    public function getPath(string $name): string\n"
        "    {\n"
        "    }\n"
        "\n"
        "    public function getUrl(string $name): string\n"
        "    {\n"
        "    }\n"
        "}\n"
    ),
    "src/Twig/AppExtension.php": (
        "<?php\n"
        "namespace App\\Twig;\n"
        "\n"
        "use Twig\\Extension\\AbstractExtension;\n"
        "use Twig\\TwigFilter;\n"
        "use Twig\\TwigFunction;\n"
        "use Twig\\Attribute\\AsTwigFunction;\n"
        "\n"
        "class AppExtension extends AbstractExtension\n"
        "{\n"
        "    public function getFilters(): array\n"
        "    {\n"
        "        return [\n"
        "            new TwigFilter('price', [$this, 'formatPrice']),\n"
        "            new TwigFilter('slug', [SlugRuntime::class, 'slugify']),\n"
        "        ];\n"
        "    }\n"
        "\n"
        "    public function getFunctions(): array\n"
        "    {\n"
        "        return [new TwigFunction('area', [$this, 'calculateArea'])];\n"
        "    }\n"
        "\n"
        "    public function formatPrice(float $n): string\n"
        "    {\n"
        "    }\n"
        "\n"
        "    public function calculateArea(int $w, int $h): int\n"
        "    {\n"
        "    }\n"
        "\n"
        "    #[AsTwigFunction('greeting')]\n"
        "    public function greet(string $name): string\n"
        "    {\n"
        "    }\n"
        "}\n"
    ),
    "src/Twig/SlugRuntime.php": (
        "<?php\n"
        "namespace App\\Twig;\n"
        "\n"
        "class SlugRuntime\n"
        "{\n"
        "    public function slugify(string $s): string\n"
        "    {\n"
        "    }\n"
        "}\n"
    ),
    "templates/base.html.twig": (
        "<!DOCTYPE html>\n<html>\n<body>\n{% block body %}{% endblock %}\n</body>\n</html>\n"
    ),
    "templates/macros.html.twig": (
        '{% macro badge(text) %}<span class="badge">{{ text }}</span>{% endmacro %}\n'
    ),
    "templates/blog/index.html.twig": (
        "{% extends 'base.html.twig' %}\n"
        "{% import 'macros.html.twig' as ui %}\n"
        "{% block body %}\n"
        '<a href="{{ path(\'blog_show\', {id: 1}) }}" class="btn btn-primary card__title">x</a>\n'
        '<div id="main" data-controller="hello" data-action="click->hello#greet">\n'
        "  {{ post.price|price }} {{ area(2, 3) }} {{ greeting('x') }} {{ 'A B'|slug }}\n"
        "  {{ ui.badge('new') }} <button onclick=\"toggleMenu()\">m</button>\n"
        '  <span data-hello-target="output"></span>\n'
        "</div>\n"
        "{% include 'blog/_card.html.twig' %}\n"
        "{{ url('home') }}\n"
        "{% endblock %}\n"
    ),
    "templates/blog/_card.html.twig": ("<div class='card'></div>\n"),
    "assets/controllers/hello_controller.js": (
        "import { Controller } from '@hotwired/stimulus';\n"
        "\n"
        "export default class extends Controller {\n"
        "    static targets = ['output'];\n"
        "\n"
        "    greet() {\n"
        "        this.outputTarget.textContent = 'Hi';\n"
        "    }\n"
        "}\n"
    ),
    "bin/console": ("#!/usr/bin/env php\n"),
}

TRANSLATIONS: dict[str, str] = {
    "translations/messages.pl.yaml": (
        "module:\n"
        "    eval360:\n"
        "        invites:\n"
        "            indyvidual_dates: 'Indywidualne terminy'\n"
        "            help: |\n"
        "                fake.key: not a key\n"
        "        title: Ocena 360\n"
        "flat.dotted.key: Płaski\n"
        "mixed.prefix:\n"
        "    leaf: Mieszany\n"
    ),
    "translations/messages.en.yaml": (
        "module.eval360.invites.indyvidual_dates: Individual dates\n"
    ),
    "translations/admin.pl.xlf": (
        '<?xml version="1.0"?>\n'
        '<xliff version="1.2"><file><body>\n'
        '<trans-unit id="a1" resname="admin.menu.users">\n'
        "  <source>admin.menu.users</source>\n"
        "  <target>Użytkownicy</target>\n"
        "</trans-unit>\n"
        "</body></file></xliff>\n"
    ),
    "translations/validators.pl.php": (
        "<?php\n"
        "// messages\n"
        "return [\n"
        "    'user' => [\n"
        "        'name' => ['blank' => 'Podaj imię'],\n"
        "        'age' => 'Wiek',\n"
        "    ],\n"
        "    'flat.php.key' => 'Płaski',\n"
        "];\n"
    ),
    "translations/js.pl.json": ('{"cart": {"empty": "Koszyk jest pusty"}}\n'),
    "templates/tr.html.twig": (
        "{% trans_default_domain 'messages' %}\n"
        "<span>{{ 'module.eval360.invites.indyvidual_dates'|trans }}</span>\n"
        "{{ 'admin.menu.users'|trans({}, 'admin') }} {{ 'flat.dotted.key' | trans }}\n"
        "{{ t('mixed.prefix.leaf') }} {% set label = 'user.name.blank' %}\n"
        "{{ 'cart.empty'|trans }} {{ 'fake.key'|trans }} {{ 'flat.php.key'|trans }}\n"
    ),
    "src/Service/Mailer.php": (
        "<?php\n"
        "namespace App\\Service;\n"
        "\n"
        "class Mailer\n"
        "{\n"
        "    public function send($translator)\n"
        "    {\n"
        "        $a = $translator->trans('module.eval360.title');\n"
        "        $b = ['label' => 'user.age'];\n"
        "        return $translator->trans('admin.menu.users', [], 'admin');\n"
        "    }\n"
        "}\n"
    ),
}

TPL = "templates/blog/index.html.twig"
TR = "templates/tr.html.twig"


@pytest.fixture
def project(tmp_path: Path) -> Path:
    for rel, text in (FILES | TRANSLATIONS).items():
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    index.forget()
    return tmp_path


def syntax_of(rel: str) -> str:
    return {"twig": "twig", "php": "php"}.get(rel.rsplit(".", 1)[-1], "html")


def defs(project: Path, rel: str, needle: str, *, at: int = 0) -> list[index.Location]:
    """Definitions for the caret on ``needle`` (``at`` characters into it) in ``rel``."""
    path = project / rel
    text = path.read_text(encoding="utf-8")
    files = index.index_for(str(project), {str(path): text})
    return lookup.definitions(files, syntax_of(rel), str(path), text, text.index(needle) + at)


def where(project: Path, locs: list[index.Location]) -> list[tuple[str, str]]:
    """``(relative path, text of the found line, stripped)``."""
    out = []
    for loc in locs:
        p = Path(loc.path)
        line = p.read_text(encoding="utf-8").split("\n")[loc.line].strip()
        out.append((p.relative_to(project).as_posix(), line))
    return out


def first(project: Path, locs: list[index.Location]) -> tuple[str, str]:
    assert locs, "nothing found"
    return where(project, locs)[0]


def test_twig_functions_and_filters_go_to_the_extension_method(project: Path) -> None:
    (loc,) = defs(project, TPL, "|price", at=2)
    assert where(project, [loc]) == [
        ("src/Twig/AppExtension.php", "public function formatPrice(float $n): string")
    ]
    assert loc.col == len("    public function ")  # the method's name, in characters
    assert first(project, defs(project, TPL, "area(2", at=1))[1] == (
        "public function calculateArea(int $w, int $h): int"
    )
    # #[AsTwigFunction('greeting')] on the method
    assert first(project, defs(project, TPL, "greeting(", at=1))[1] == (
        "public function greet(string $name): string"
    )
    # [SlugRuntime::class, 'slugify']: another class, found through Composer's PSR-4
    assert first(project, defs(project, TPL, "|slug", at=2)) == (
        "src/Twig/SlugRuntime.php",
        "public function slugify(string $s): string",
    )
    # a vendor extension (first-class callable)
    assert first(project, defs(project, TPL, "path(", at=1)) == (
        "vendor/symfony/twig-bridge/Extension/RoutingExtension.php",
        "public function getPath(string $name): string",
    )
    assert defs(project, TPL, "post.price", at=1) == []  # a variable


def test_a_callable_inherited_from_a_parent_extension(project: Path) -> None:
    (project / "src/Twig/BaseExtension.php").write_text(
        "<?php\nnamespace App\\Twig;\n\nabstract class BaseExtension\n{\n"
        "    public function shout(string $s): string\n    {\n    }\n}\n",
        encoding="utf-8",
    )
    (project / "src/Twig/LoudExtension.php").write_text(
        "<?php\nnamespace App\\Twig;\n\nuse Twig\\TwigFilter;\n\n"
        "class LoudExtension extends BaseExtension\n{\n"
        "    public function getFilters(): array\n    {\n"
        "        return [new TwigFilter('loud', [$this, 'shout'])];\n    }\n}\n",
        encoding="utf-8",
    )
    (project / "templates/loud.html.twig").write_text("{{ name|loud }}\n", encoding="utf-8")
    assert first(project, defs(project, "templates/loud.html.twig", "loud", at=1)) == (
        "src/Twig/BaseExtension.php",
        "public function shout(string $s): string",
    )


def test_twig_templates_macros_and_blocks(project: Path) -> None:
    assert first(project, defs(project, TPL, "base.html.twig", at=1))[0] == (
        "templates/base.html.twig"
    )
    assert first(project, defs(project, TPL, "blog/_card", at=1))[0] == (
        "templates/blog/_card.html.twig"
    )
    assert first(project, defs(project, TPL, "badge('new')", at=1))[0] == (
        "templates/macros.html.twig"
    )
    assert first(project, defs(project, TPL, "block body", at=7)) == (
        "templates/base.html.twig",
        "{% block body %}{% endblock %}",
    )
    # route names are the routes' business (main.py), not answered here
    assert defs(project, TPL, "blog_show", at=2) == []


def test_template_of_a_bundle_inside_the_project(project: Path) -> None:
    """``@Shop/…`` of a bundle that is not in vendor/ (``Modules/ShopBundle``): the folder
    of the bundle class, like Symfony."""
    bundle = project / "Modules/ShopBundle"
    (bundle / "Resources/views").mkdir(parents=True)
    (bundle / "ShopBundle.php").write_text("<?php\nclass ShopBundle {}\n", encoding="utf-8")
    (bundle / "Resources/views/menu.html.twig").write_text("<nav></nav>\n", encoding="utf-8")
    page = bundle / "Resources/views/page.html.twig"
    page.write_text("{% include '@Shop/menu.html.twig' %}\n", encoding="utf-8")
    rel = "Modules/ShopBundle/Resources/views/page.html.twig"
    assert first(project, defs(project, rel, "@Shop/menu", at=3))[0] == (
        "Modules/ShopBundle/Resources/views/menu.html.twig"
    )
    php = project / "src/Shop.php"
    php.write_text("<?php\nreturn $this->render('@Shop/menu.html.twig');\n", encoding="utf-8")
    assert first(project, defs(project, "src/Shop.php", "@Shop/menu", at=3))[0] == (
        "Modules/ShopBundle/Resources/views/menu.html.twig"
    )


def test_stimulus_in_twig_and_html(project: Path) -> None:
    assert first(project, defs(project, TPL, 'data-controller="hello"', at=18))[0] == (
        "assets/controllers/hello_controller.js"
    )
    assert first(project, defs(project, TPL, "hello#greet", at=8)) == (
        "assets/controllers/hello_controller.js",
        "greet() {",
    )
    assert first(project, defs(project, TPL, '"output"', at=3)) == (
        "assets/controllers/hello_controller.js",
        "static targets = ['output'];",
    )
    page = project / "public/page.html"
    page.parent.mkdir()
    page.write_text('<div data-controller="hello" class="box"></div>\n', encoding="utf-8")
    assert first(project, defs(project, "public/page.html", "hello", at=2))[0] == (
        "assets/controllers/hello_controller.js"
    )
    # CSS classes, ids and on… handlers are the editor's own lookup
    assert defs(project, "public/page.html", "box", at=1) == []
    assert defs(project, TPL, "btn-primary", at=3) == []


def test_twig_trans_key_opens_every_locale_that_has_it(project: Path) -> None:
    locs = defs(project, TR, "module.eval360.invites", at=20)
    assert where(project, locs) == [
        (
            "translations/messages.en.yaml",
            "module.eval360.invites.indyvidual_dates: Individual dates",
        ),
        ("translations/messages.pl.yaml", "indyvidual_dates: 'Indywidualne terminy'"),
    ]
    assert [loc.title for loc in locs] == [
        "messages.en — Individual dates",
        "messages.pl — Indywidualne terminy",
    ]


def test_translation_formats_and_shapes(project: Path) -> None:
    assert first(project, defs(project, TR, "admin.menu.users", at=3)) == (
        "translations/admin.pl.xlf",
        '<trans-unit id="a1" resname="admin.menu.users">',
    )
    assert first(project, defs(project, TR, "flat.dotted.key", at=3))[1] == (
        "flat.dotted.key: Płaski"
    )
    assert first(project, defs(project, TR, "mixed.prefix.leaf", at=3))[1] == "leaf: Mieszany"
    # not next to trans, still a key
    assert first(project, defs(project, TR, "user.name.blank", at=3)) == (
        "translations/validators.pl.php",
        "'name' => ['blank' => 'Podaj imię'],",
    )
    assert first(project, defs(project, TR, "flat.php.key", at=3))[1] == (
        "'flat.php.key' => 'Płaski',"
    )
    assert first(project, defs(project, TR, "cart.empty", at=3))[0] == "translations/js.pl.json"
    # text inside a block scalar is not a key
    assert defs(project, TR, "fake.key", at=3) == []


def test_php_trans_and_label_keys(project: Path) -> None:
    rel = "src/Service/Mailer.php"
    assert first(project, defs(project, rel, "module.eval360.title", at=3)) == (
        "translations/messages.pl.yaml",
        "title: Ocena 360",
    )
    assert first(project, defs(project, rel, "user.age", at=3))[1] == "'age' => 'Wiek',"
    assert first(project, defs(project, rel, "admin.menu.users", at=3))[0] == (
        "translations/admin.pl.xlf"
    )
    assert defs(project, rel, "$translator", at=3) == []  # PHP code: not this plugin's


def test_crlf_text_and_unsaved_text(project: Path) -> None:
    path = project / TR
    text = path.read_text(encoding="utf-8").replace("\n", "\r\n")
    files = index.index_for(str(project), {str(path): text})
    found = lookup.definitions(files, "twig", str(path), text, text.index("flat.dotted") + 3)
    assert first(project, found)[1] == "flat.dotted.key: Płaski"
    # the unsaved text of the tab is what is read (a macro that is not on disk yet)
    tpl = project / TPL
    text = "{% macro fresh() %}{% endmacro %}\n{{ _self.fresh() }}\n"
    files = index.index_for(str(project), {str(tpl): text})
    (loc,) = lookup.definitions(files, "twig", str(tpl), text, text.rindex("fresh") + 1)
    assert (loc.line, loc.col, loc.title) == (0, len("{% macro "), "macro fresh")


def test_every_position_of_every_file_is_safe(project: Path) -> None:
    """No lookup raises, wherever the caret is."""
    files = index.index_for(str(project))
    for rel, text in (FILES | TRANSLATIONS).items():
        if rel.endswith((".php", ".twig")):
            for offset in range(len(text) + 1):
                lookup.definitions(files, syntax_of(rel), str(project / rel), text, offset)
                lookup.definitions(files, "html", str(project / rel), text, offset)


def test_through_the_definition_provider(project: Path) -> None:
    window = SfWindow(project)
    ctx = SfContext(window, {"live": False})
    plugin.SymfonyMap(ctx).activate()
    assert ctx.provider_args["definition"]["syntaxes"] == ["php", "twig", "html"]
    provider = ctx.definitions[0]

    def ask(rel: str, needle: str, at: int) -> list[tuple[str, int, int, str | None]]:
        path = project / rel
        view = FakeView(path.read_text(encoding="utf-8"), path=path, syntax=syntax_of(rel))
        found = ctx.resolve(provider(view, view.text().index(needle) + at)) or []
        return [
            (loc.path.relative_to(project).as_posix(), loc.line, loc.column, loc.title)
            for loc in found
        ]

    assert ask(TPL, "|price", 2) == [("src/Twig/AppExtension.php", 23, 20, "formatPrice()")]
    assert ask(TR, "module.eval360.invites", 9) == [
        ("translations/messages.en.yaml", 0, 0, "messages.en — Individual dates"),
        ("translations/messages.pl.yaml", 3, 12, "messages.pl — Indywidualne terminy"),
    ]
    assert ask("src/Service/Mailer.php", "user.age", 2) == [
        ("translations/validators.pl.php", 5, 9, "validators.pl — Wiek")
    ]
    assert ask(TPL, "base.html.twig", 2) == [
        ("templates/base.html.twig", 0, 0, "template base.html.twig")
    ]
    assert ask(TPL, "hello#greet", 8) == [
        ("assets/controllers/hello_controller.js", 5, 4, "hello#greet")
    ]
    assert ask(TPL, "btn-primary", 2) == []  # CSS: left to the editor


def test_yaml_with_a_byte_order_mark_and_quoted_values_over_several_lines(project: Path) -> None:
    """A BOM before the first key and a quoted text that continues at column 0 must not
    lose the keys that follow."""
    (project / "translations/messages.pl.yaml").write_text(
        "﻿module:\n"
        "  eval360:\n"
        "    help:\n"
        '      long: "pierwsza \\" linia\n'
        'dalej: w kolumnie zero"\n'
        "      short: 'it''s'\n"
        "    invites:\n"
        "      cycle_finished: Zmień cykl\n",
        encoding="utf-8",
    )
    tpl = project / "templates/c.html.twig"
    tpl.write_text("{{ 'module.eval360.invites.cycle_finished'|trans }}\n", encoding="utf-8")
    index.forget()
    locs = defs(project, "templates/c.html.twig", "cycle_finished", at=3)
    assert where(project, locs) == [("translations/messages.pl.yaml", "cycle_finished: Zmień cykl")]
    assert defs(project, "templates/c.html.twig", "module.eval360", at=1) != []


def test_composer_paths_outside_the_project_are_not_read(tmp_path: Path) -> None:
    from symfony_map import classes

    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "Secret.php").write_text("<?php\nnamespace Out;\nclass Secret {}\n", "utf-8")
    root = tmp_path / "proj"
    (root / "src/In").mkdir(parents=True)
    (root / "src/In/Ok.php").write_text("<?php\nnamespace App\\In;\nclass Ok {}\n", "utf-8")
    (root / "composer.json").write_text(
        '{"autoload": {"psr-4": {"Out\\\\": "../outside/", "App\\\\": "src/"}}}', "utf-8"
    )
    files = index.index_for(str(root))
    assert classes.class_file(files, "Out\\Secret") is None
    assert classes.class_file(files, "App\\In\\Ok") == str(root / "src/In/Ok.php")
