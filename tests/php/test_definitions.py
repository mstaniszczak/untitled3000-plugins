"""Go to definition of PHP and Twig without a language server (php/defs*.py): a small PHP /
web project on disk, as the editor's file list sees it (``vendor/`` is not in the list: Composer
leads there), and the limits every lookup keeps."""

from __future__ import annotations

import dataclasses
import json
import os
import sys
import threading
import time
from collections.abc import Iterator, Mapping
from pathlib import Path

import pytest

from php import defs_index
from php.defs import Request, Snapshot, find_definitions, forget
from php.defs_index import Budget, Index, Location

FILES: dict[str, str] = {
    "composer.json": """{
    "autoload": {"psr-4": {"App\\\\": "src/"}},
    "autoload-dev": {"psr-4": {"App\\\\Tests\\\\": "tests/"}}
}""",
    "vendor/composer/autoload_psr4.php": """<?php
$vendorDir = dirname(__DIR__);
$baseDir = dirname($vendorDir);
return array(
    'Symfony\\\\Bundle\\\\FrameworkBundle\\\\' => array($vendorDir . '/symfony/framework-bundle'),
    'Symfony\\\\Bridge\\\\Twig\\\\' => array($vendorDir . '/symfony/twig-bridge'),
    'App\\\\' => array($baseDir . '/src'),
);
""",
    "vendor/symfony/framework-bundle/Controller/AbstractController.php": """<?php
namespace Symfony\\Bundle\\FrameworkBundle\\Controller;

abstract class AbstractController
{
    protected function redirectToRoute(string $route, array $parameters = []): RedirectResponse
    {
    }

    protected function render(string $view, array $parameters = []): Response
    {
    }
}
""",
    "vendor/symfony/twig-bridge/Extension/RoutingExtension.php": """<?php
namespace Symfony\\Bridge\\Twig\\Extension;

use Twig\\Extension\\AbstractExtension;
use Twig\\TwigFunction;

final class RoutingExtension extends AbstractExtension
{
    public function getFunctions(): array
    {
        return [
            new TwigFunction('url', $this->getUrl(...)),
            new TwigFunction('path', $this->getPath(...)),
        ];
    }

    public function getPath(string $name): string
    {
    }

    public function getUrl(string $name): string
    {
    }
}
""",
    "src/Controller/BlogController.php": """<?php
namespace App\\Controller;

use App\\Repository\\PostRepository;
use App\\Entity\\Post as Article;
use Symfony\\Bundle\\FrameworkBundle\\Controller\\AbstractController;
use Symfony\\Component\\Routing\\Attribute\\Route;

#[Route('/blog', name: 'blog_')]
class BlogController extends AbstractController
{
    public const PER_PAGE = 10;

    public function __construct(private PostRepository $posts)
    {
    }

    #[Route('/', name: 'index')]
    public function index(): Response
    {
        $list = $this->posts->findLatest(self::PER_PAGE);
        return $this->render('blog/index.html.twig', ['posts' => $list]);
    }

    #[Route('/{id}', name: 'show', methods: ['GET'])]
    public function show(int $id, Article $article): Response
    {
        $title = $article->getTitle();
        $other = new Article();
        $other->setTitle($title);
        return $this->redirectToRoute('blog_index');
    }
}
""",
    "src/Repository/PostRepository.php": """<?php
namespace App\\Repository;

use App\\Entity\\Post;

class PostRepository
{
    /** @return Post[] */
    public function findLatest(int $n): array
    {
        return [];
    }

    public function first(): Post
    {
    }
}
""",
    "src/Entity/Post.php": """<?php
namespace App\\Entity;

class Post
{
    use TimestampTrait;

    private ?string $title = null;

    public function getTitle(): ?string
    {
        return $this->title;
    }

    public function setTitle(string $title): static
    {
        $this->title = $title;
        return $this;
    }
}
""",
    "src/Entity/TimestampTrait.php": """<?php
namespace App\\Entity;

trait TimestampTrait
{
    public function touch(): void
    {
    }
}
""",
    "src/Twig/AppExtension.php": """<?php
namespace App\\Twig;

use Twig\\Extension\\AbstractExtension;
use Twig\\TwigFilter;
use Twig\\TwigFunction;
use Twig\\Attribute\\AsTwigFunction;

class AppExtension extends AbstractExtension
{
    public function getFilters(): array
    {
        return [
            new TwigFilter('price', [$this, 'formatPrice']),
            new TwigFilter('slug', [SlugRuntime::class, 'slugify']),
        ];
    }

    public function getFunctions(): array
    {
        return [new TwigFunction('area', [$this, 'calculateArea'])];
    }

    public function formatPrice(float $n): string
    {
    }

    public function calculateArea(int $w, int $h): int
    {
    }

    #[AsTwigFunction('greeting')]
    public function greet(string $name): string
    {
    }
}
""",
    "src/Twig/SlugRuntime.php": """<?php
namespace App\\Twig;

class SlugRuntime
{
    public function slugify(string $s): string
    {
    }
}
""",
    "config/routes.yaml": """controllers:
    resource:
        path: ../src/Controller/
        namespace: App\\Controller
    type: attribute

home:
    path: /
    controller: App\\Controller\\HomeController::index

when@dev:
    _errors:
        resource: '@FrameworkBundle/Resources/config/routing/errors.xml'
""",
    "templates/base.html.twig": """<!DOCTYPE html>
<html>
<body>
{% block body %}{% endblock %}
</body>
</html>
""",
    "templates/macros.html.twig": (
        '{% macro badge(text) %}<span class="badge">{{ text }}</span>{% endmacro %}\n'
    ),
    "templates/blog/index.html.twig": """{% extends 'base.html.twig' %}
{% import 'macros.html.twig' as ui %}
{% block body %}
<a href="{{ path('blog_show', {id: 1}) }}" class="btn btn-primary card__title">x</a>
<div id="main" data-controller="hello" data-action="click->hello#greet">
  {{ post.price|price }} {{ area(2, 3) }} {{ greeting('x') }} {{ 'A B'|slug }}
  {{ ui.badge('new') }} <button onclick="toggleMenu()">m</button>
  <span data-hello-target="output"></span>
</div>
{% include 'blog/_card.html.twig' %}
{{ url('home') }}
{% endblock %}
""",
    "templates/blog/_card.html.twig": "<div class='card'></div>\n",
    "assets/styles/_variables.scss": """$primary: #336699;
$gap-size: 4px;
@mixin button-base($c) {
  color: $c;
}
@function double($x) { @return $x * 2; }
%clearfix { clear: both; }
""",
    "assets/styles/app.scss": """@use 'variables' as vars;
@import 'variables';

.btn {
  @include button-base(vars.$primary);
  margin: double($gap_size);
  @extend %clearfix;
  &-primary { color: $primary; }
}

.card {
  &__title { font-weight: bold; }
}

#main { padding: var(--space); }
:root { --space: 8px; }
""",
    "assets/app.js": """import './styles/app.scss';
import { helper } from './lib/helper';

function toggleMenu() {
  helper();
}
""",
    "assets/lib/helper.js": "export function helper() {}\n",
    "assets/controllers/hello_controller.js": """import { Controller } from '@hotwired/stimulus';

export default class extends Controller {
    static targets = ['output'];

    greet() {
        this.outputTarget.textContent = 'Hi';
    }
}
""",
}


def _snapshot(root: Path, overrides: Mapping[str, str] | None = None) -> Snapshot:
    """What ``ctx.project_files()`` would give: the files below ``root`` except ``vendor/``
    (git ignores it) with ``/``, plus the unsaved text of other tabs."""
    paths = sorted(
        p.relative_to(root).as_posix()
        for p in root.rglob("*")
        if p.is_file() and "vendor" not in p.relative_to(root).parts
    )
    return Snapshot(str(root), tuple(paths), 1, dict(overrides or {}))


@pytest.fixture
def project(tmp_path: Path) -> Iterator[Path]:
    for rel, text in FILES.items():
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    forget()
    yield tmp_path
    forget()


def defs(
    project: Path,
    rel: str,
    needle: str,
    *,
    at: int = 0,
    syntax: str | None = None,
    overrides: Mapping[str, str] | None = None,
    budget: Budget | None = None,
) -> list[Location]:
    """Definitions for the caret on ``needle`` (``at`` characters into it) in ``rel``."""
    path = project / rel
    text = path.read_bytes().decode("utf-8")  # line breaks as they are
    i = text.index(needle) + at
    if syntax is None:
        ext = path.suffix.lstrip(".")
        syntax = {"php": "php", "twig": "twig"}.get(ext, ext)
    snap = _snapshot(project, overrides)
    return find_definitions(
        Request(syntax, text, i, str(path)), snap, budget or defs_index.NO_LIMIT
    )


def where(project: Path, locs: list[Location]) -> list[tuple[str, str]]:
    """``(relative path, text of the found line, stripped)``."""
    out = []
    for loc in locs:
        p = Path(loc.path)
        line = p.read_bytes().decode("utf-8").split("\n")[loc.line].strip()
        out.append((p.relative_to(project).as_posix(), line))
    return out


def first(project: Path, locs: list[Location]) -> tuple[str, str]:
    assert locs, "nothing found"
    return where(project, locs)[0]


# -- PHP -----------------------------------------------------------------------------------------
def test_php_class_from_use_line_and_type_hint(project: Path) -> None:
    rel = "src/Controller/BlogController.php"
    assert first(project, defs(project, rel, "PostRepository;", at=2)) == (
        "src/Repository/PostRepository.php",
        "class PostRepository",
    )
    # an alias (use … as Article) in a parameter type
    assert first(project, defs(project, rel, "Article $article", at=1))[0] == "src/Entity/Post.php"
    # vendor class through autoload_psr4.php (vendor/ is not in the editor's file list)
    assert first(project, defs(project, rel, "extends AbstractController", at=10)) == (
        "vendor/symfony/framework-bundle/Controller/AbstractController.php",
        "abstract class AbstractController",
    )


def test_php_members(project: Path) -> None:
    rel = "src/Controller/BlogController.php"
    # promoted constructor property, then a method of its type
    assert first(project, defs(project, rel, "posts->findLatest", at=1))[1].startswith(
        "public function __construct(private PostRepository $posts)"
    )
    assert first(project, defs(project, rel, "findLatest(self", at=2)) == (
        "src/Repository/PostRepository.php",
        "public function findLatest(int $n): array",
    )
    assert first(project, defs(project, rel, "PER_PAGE)", at=1))[1] == "public const PER_PAGE = 10;"
    # inherited method (vendor parent class)
    assert first(project, defs(project, rel, "redirectToRoute(", at=3))[1].startswith(
        "protected function redirectToRoute("
    )
    # parameter type → method; `new` → method; method returning static → chained
    assert first(project, defs(project, rel, "getTitle()", at=2))[1] == (
        "public function getTitle(): ?string"
    )
    assert first(project, defs(project, rel, "setTitle($title)", at=2))[0] == "src/Entity/Post.php"


def test_php_trait_member_and_property(project: Path) -> None:
    path = project / "src/Entity/Post.php"
    text = path.read_text(encoding="utf-8") + "\nfunction t(Post $p) { $p->touch(); $p->title; }\n"
    path.write_text(text, encoding="utf-8")
    assert first(project, defs(project, "src/Entity/Post.php", "touch();", at=1)) == (
        "src/Entity/TimestampTrait.php",
        "public function touch(): void",
    )
    assert first(project, defs(project, "src/Entity/Post.php", "$this->title;", at=8))[1] == (
        "private ?string $title = null;"
    )


def test_php_variable_goes_to_first_appearance(project: Path) -> None:
    rel = "src/Controller/BlogController.php"
    assert first(project, defs(project, rel, "$title);", at=2))[1] == (
        "$title = $article->getTitle();"
    )
    assert first(project, defs(project, rel, "$article->getTitle", at=3))[1].startswith(
        "public function show(int $id, Article $article)"
    )


def test_php_strings_class_names_only(project: Path) -> None:
    """A class name in a string is resolved; route names, templates and message keys are a
    framework plugin's (Symfony Map's definition provider is asked first)."""
    rel = "src/Controller/BlogController.php"
    assert defs(project, rel, "'blog_index'", at=3) == []
    assert defs(project, rel, "blog/index.html.twig", at=3) == []
    path = project / "src/z.php"
    path.write_text("<?php\n$class = 'App\\\\Entity\\\\Post';\n", encoding="utf-8")
    assert first(project, defs(project, "src/z.php", "Entity", at=1)) == (
        "src/Entity/Post.php",
        "class Post",
    )


def test_php_unknown_receiver_lists_methods_of_that_name(project: Path) -> None:
    path = project / "src/x.php"
    path.write_text("<?php\n$thing->findLatest(1);\n", encoding="utf-8")
    assert where(project, defs(project, "src/x.php", "findLatest", at=1)) == [
        ("src/Repository/PostRepository.php", "public function findLatest(int $n): array")
    ]


def test_php_functions_and_constants_of_the_project_and_of_composer(project: Path) -> None:
    (project / "src/helpers.php").write_text(
        "<?php\nconst SHOP_LIMIT = 5;\ndefine('SHOP_MODE', 'dev');\n"
        "function shop_total(int $n): int { return $n; }\n",
        encoding="utf-8",
    )
    (project / "vendor/composer/autoload_files.php").write_text(
        "<?php\n$vendorDir = dirname(__DIR__);\n$baseDir = dirname($vendorDir);\n"
        "return array(\n    'a1b2' => $vendorDir . '/acme/dump/functions.php',\n"
        "    'c3d4' => $baseDir . '/../escape.php',\n);\n",
        encoding="utf-8",
    )
    (project / "vendor/acme/dump").mkdir(parents=True)
    (project / "vendor/acme/dump/functions.php").write_text(
        "<?php\nif (!function_exists('acme_dump')) {\n    function acme_dump($v) {}\n}\n",
        encoding="utf-8",
    )
    (project / "src/use.php").write_text(
        "<?php\nshop_total(SHOP_LIMIT);\necho SHOP_MODE;\nacme_dump(1);\n", encoding="utf-8"
    )
    rel = "src/use.php"
    assert first(project, defs(project, rel, "shop_total(", at=2)) == (
        "src/helpers.php",
        "function shop_total(int $n): int { return $n; }",
    )
    assert first(project, defs(project, rel, "SHOP_LIMIT", at=2))[1] == "const SHOP_LIMIT = 5;"
    assert first(project, defs(project, rel, "SHOP_MODE", at=2))[1].startswith("define('SHOP_MODE'")
    assert first(project, defs(project, rel, "acme_dump(", at=2)) == (
        "vendor/acme/dump/functions.php",
        "function acme_dump($v) {}",
    )


def test_php_chain_through_return_types(project: Path) -> None:
    path = project / "src/Controller/BlogController.php"
    text = path.read_text(encoding="utf-8").replace(
        "$list = $this->posts", "$this->posts->first()->getTitle();\n        $list = $this->posts"
    )
    path.write_text(text, encoding="utf-8")
    assert first(
        project, defs(project, "src/Controller/BlogController.php", "getTitle();", at=2)
    ) == (
        "src/Entity/Post.php",
        "public function getTitle(): ?string",
    )


def test_php_imports_group_alias_and_declarations(project: Path) -> None:
    path = project / "src/y.php"
    path.write_text(
        "<?php\nnamespace App;\n\nuse App\\Entity\\{Post, TimestampTrait};\n"
        "use App\\Repository\\PostRepository as Repo;\n\n"
        "function make(Repo $r) { return $r; }\n",
        encoding="utf-8",
    )
    assert first(project, defs(project, "src/y.php", "Post,", at=1))[0] == "src/Entity/Post.php"
    assert first(project, defs(project, "src/y.php", "Repo;", at=1))[0] == (
        "src/Repository/PostRepository.php"
    )
    assert first(project, defs(project, "src/y.php", "Repo $r", at=1))[0] == (
        "src/Repository/PostRepository.php"
    )
    # the name being declared is not looked up anywhere
    assert defs(project, "src/y.php", "make(", at=1) == []


def test_php_class_outside_composer_is_found_by_searching_the_project(project: Path) -> None:
    (project / "legacy").mkdir()
    (project / "legacy/odd.php").write_text(
        "<?php\nnamespace Legacy;\nclass Oddly {}\n", encoding="utf-8"
    )
    (project / "src/u.php").write_text("<?php\nuse Legacy\\Oddly;\n", encoding="utf-8")
    assert first(project, defs(project, "src/u.php", "Oddly", at=1)) == (
        "legacy/odd.php",
        "class Oddly {}",
    )


def test_php_class_in_a_vendor_folder_that_breaks_psr4_is_listed_from_its_package(
    project: Path,
) -> None:
    pkg = project / "vendor/acme/lib/src/Deep/Er"
    pkg.mkdir(parents=True)
    (pkg / "Widget.php").write_text("<?php\nnamespace Acme\\Lib;\nclass Widget {}\n", "utf-8")
    psr4 = project / "vendor/composer/autoload_psr4.php"
    psr4.write_text(
        psr4.read_text(encoding="utf-8").replace(
            "return array(",
            "return array(\n    'Acme\\\\Lib\\\\' => array($vendorDir . '/acme/lib/src'),",
        ),
        encoding="utf-8",
    )
    (project / "src/w.php").write_text("<?php\nuse Acme\\Lib\\Widget;\n", encoding="utf-8")
    assert first(project, defs(project, "src/w.php", "Widget", at=1)) == (
        "vendor/acme/lib/src/Deep/Er/Widget.php",
        "class Widget {}",
    )


def test_php_class_map_line_is_found(project: Path) -> None:
    (project / "vendor/lib").mkdir()
    (project / "vendor/lib/Mapped.php").write_text("<?php\nclass Mapped {}\n", encoding="utf-8")
    (project / "vendor/composer/autoload_classmap.php").write_text(
        "<?php\n$vendorDir = dirname(__DIR__);\n$baseDir = dirname($vendorDir);\n"
        "return array(\n    'Map\\\\Mapped' => $vendorDir . '/lib/Mapped.php',\n);\n",
        encoding="utf-8",
    )
    (project / "src/m.php").write_text("<?php\nuse Map\\Mapped;\n", encoding="utf-8")
    assert first(project, defs(project, "src/m.php", "Mapped", at=1)) == (
        "vendor/lib/Mapped.php",
        "class Mapped {}",
    )


# -- Twig and markup -----------------------------------------------------------------------------
TPL = "templates/blog/index.html.twig"


def test_twig_markup_css_and_js(project: Path) -> None:
    assert first(project, defs(project, TPL, "btn-primary", at=5)) == (
        "assets/styles/app.scss",
        "&-primary { color: $primary; }",
    )
    assert first(project, defs(project, TPL, "card__title", at=6)) == (
        "assets/styles/app.scss",
        "&__title { font-weight: bold; }",
    )
    assert first(project, defs(project, TPL, 'id="main"', at=5)) == (
        "assets/styles/app.scss",
        "#main { padding: var(--space); }",
    )
    assert first(project, defs(project, TPL, "toggleMenu()", at=2)) == (
        "assets/app.js",
        "function toggleMenu() {",
    )
    # Twig's and Symfony's own names are a plugin's: nothing from the built-in lookup
    for needle in ("blog_show", "|price", "area(2", "base.html.twig", "badge('new')", '"hello"'):
        assert defs(project, TPL, needle, at=2) == []


def test_nothing_outside_code(project: Path) -> None:
    assert defs(project, "templates/base.html.twig", "DOCTYPE", at=1) == []


def test_class_name_inside_a_twig_string_in_an_attribute(project: Path) -> None:
    path = project / "templates/t.html.twig"
    path.write_text("<a class=\"x {{ on ? 'btn' : '' }}\">\n", encoding="utf-8")
    assert first(project, defs(project, "templates/t.html.twig", "'btn'", at=2)) == (
        "assets/styles/app.scss",
        ".btn {",
    )


def test_markup_inside_a_php_file_and_href_files(project: Path) -> None:
    path = project / "templates/page.php"
    path.write_text('<?php $a = 1; ?>\n<div class="btn"><a href="/styles/_variables.scss"></a>\n')
    assert where(project, defs(project, "templates/page.php", "btn", at=1))[0] == (
        "assets/styles/app.scss",
        ".btn {",
    )
    (project / "public").mkdir()
    (project / "public/logo.svg").write_text("<svg/>", encoding="utf-8")
    path.write_text('<?php $a = 1; ?>\n<img src="/logo.svg?v=2">\n<a href="https://x.test/a">\n')
    assert first(project, defs(project, "templates/page.php", "logo.svg", at=1))[0] == (
        "public/logo.svg"
    )
    assert defs(project, "templates/page.php", "x.test", at=1) == []


def test_css_url_with_slashes_is_not_a_comment(project: Path) -> None:
    (project / "public").mkdir()
    (project / "public/site.css").write_text(
        ".hero { background: url(//cdn.example/x.png) } .after-url { color: red }\n"
        '/* .ghost { } */ .real[data-x="}"] { }\n',
        encoding="utf-8",
    )
    tpl = project / "templates/c.html.twig"
    tpl.write_text('<p class="after-url real ghost"></p>\n', encoding="utf-8")
    assert first(project, defs(project, "templates/c.html.twig", "after-url", at=2))[0] == (
        "public/site.css"
    )
    assert (
        first(project, defs(project, "templates/c.html.twig", "real", at=2))[0] == "public/site.css"
    )
    assert defs(project, "templates/c.html.twig", "ghost", at=2) == []


# -- line breaks, unsaved text, odd paths ------------------------------------------------
def test_crlf_text_keeps_lines_and_columns(project: Path) -> None:
    for rel in ("src/Controller/BlogController.php", "src/Repository/PostRepository.php"):
        p = project / rel
        p.write_bytes(p.read_bytes().replace(b"\n", b"\r\n"))
    rel = "src/Controller/BlogController.php"
    locs = defs(project, rel, "findLatest(self", at=2)
    assert first(project, locs) == (
        "src/Repository/PostRepository.php",
        "public function findLatest(int $n): array",
    )
    target = Path(locs[0].path).read_bytes().decode().split("\r\n")[locs[0].line]
    assert target[locs[0].col :].startswith("findLatest")
    assert first(project, defs(project, rel, "PostRepository;", at=2))[0].endswith(
        "PostRepository.php"
    )
    tpl = project / "templates/crlf.twig"
    tpl.write_bytes(b'<p>\r\n<div class="btn">\r\n')
    assert where(project, defs(project, "templates/crlf.twig", "btn", at=1))[0][1] == ".btn {"


def test_non_ascii_text_gives_character_columns(project: Path) -> None:
    p = project / "src/Entity/Zażółć.php"
    p.write_text(
        "<?php\nnamespace App\\Entity;\n\nclass Zażółć\n{\n"
        "    public function gęślą(): void {}\n}\n",
        encoding="utf-8",
    )
    (project / "src/q.php").write_text(
        "<?php\nuse App\\Entity\\Zażółć;\nfunction f(Zażółć $z) { $z->gęślą(); }\n",
        encoding="utf-8",
    )
    (loc,) = defs(project, "src/q.php", "gęślą();", at=1)
    line = p.read_text(encoding="utf-8").split("\n")[loc.line]
    assert line[loc.col : loc.col + 5] == "gęślą"
    (cls,) = defs(project, "src/q.php", "Zażółć;", at=2)
    assert p.read_text(encoding="utf-8").split("\n")[cls.line][cls.col :].startswith("Zażółć")


def test_unsaved_text_of_the_open_tab_and_of_other_tabs_wins_over_the_disk(project: Path) -> None:
    repo = project / "src/Repository/PostRepository.php"
    edited = repo.read_text(encoding="utf-8").replace("findLatest", "findNewest")
    ctl = "src/Controller/BlogController.php"
    other = {str(repo): edited}
    # another tab's unsaved text: the method has a new name
    assert defs(project, ctl, "findLatest(self", at=2, overrides=other) == []
    # the open tab's own text beats the disk's: the caret sits on a method added in the tab
    path = project / "src/n.php"
    path.write_text("<?php\n", encoding="utf-8")
    text = "<?php\nfunction fresh() {}\nfresh();\n"
    snap = _snapshot(project)
    (loc,) = find_definitions(Request("php", text, text.index("fresh();") + 1, str(path)), snap)
    assert (loc.line, loc.col) == (1, 9)


def test_a_tab_without_a_file_or_a_project_still_resolves_what_is_in_it() -> None:
    text = "<?php\nclass A { public function m() {} }\n(new A)->m();\n$a = new A();\n$a->m();\n"
    (loc,) = find_definitions(Request("php", text, text.rindex("m();") + 1, "C:/loose/a.php"))
    assert loc.line == 1


@pytest.mark.skipif(sys.platform != "win32", reason="Windows paths")
def test_windows_drive_letter_case_and_slashes(project: Path) -> None:
    ctl = project / "src/Controller/BlogController.php"
    text = ctl.read_text(encoding="utf-8")
    flipped = str(project)
    flipped = flipped[0].swapcase() + flipped[1:]
    snap = Snapshot(flipped.replace("\\", "/"), _snapshot(project).paths, 1, {})
    i = text.index("findLatest(self") + 2
    locs = find_definitions(Request("php", text, i, str(ctl).replace("\\", "/")), snap)
    assert locs and locs[0].path.lower().endswith("postrepository.php")


def test_a_project_folder_with_spaces_and_non_ascii_names(tmp_path: Path) -> None:
    root = tmp_path / "żółte projekty" / "demo shop"
    for rel, text in FILES.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    forget()
    try:
        locs = defs(root, "src/Controller/BlogController.php", "findLatest(self", at=2)
        assert first(root, locs)[0] == "src/Repository/PostRepository.php"
        vendor = defs(
            root, "src/Controller/BlogController.php", "extends AbstractController", at=10
        )
        assert first(root, vendor)[0].startswith("vendor/symfony/framework-bundle/")
    finally:
        forget()


# -- limits --------------------------------------------------------------------------------------
def test_text_cache_is_bounded_and_dropped_with_the_project(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(defs_index, "MAX_CACHED_CHARS", 300)
    idx = Index(_snapshot(project))
    files = idx.files((".php", ".twig", ".scss", ".js"))
    sizes = []
    for f in files:
        text = idx.read(f)
        assert text is not None
        sizes.append(len(text))
        listed = sum(map(len, files))  # the listing counts too
        assert defs_index.kept_chars() <= max(300, len(text)) + listed
    assert sum(sizes) > 300 and defs_index.kept_chars() < sum(sizes) + sum(map(len, files))
    forget(str(project))
    assert defs_index.kept_chars() == 0 and defs_index.kept_roots() == []


def test_default_cache_budget_is_about_eight_million_characters() -> None:
    assert 7_000_000 <= defs_index.MAX_CACHED_CHARS <= 9_000_000


def test_only_a_couple_of_projects_are_kept(tmp_path: Path) -> None:
    forget()
    for n in range(5):
        root = tmp_path / f"p{n}"
        root.mkdir()
        (root / "a.php").write_text("<?php\nclass A {}\n", encoding="utf-8")
        idx = Index(Snapshot(str(root), ("a.php",), 1))
        assert idx.read(root / "a.php") is not None
    assert len(defs_index.kept_roots()) <= defs_index.MAX_ROOTS
    forget()


def test_files_over_the_size_limit_are_not_read(project: Path) -> None:
    big = project / "src/big.php"
    big.write_text("<?php\n" + "// x\n" * (defs_index.MAX_FILE_BYTES // 4), encoding="utf-8")
    assert Index(_snapshot(project)).read(big) is None


def test_a_file_outside_the_project_is_never_read(project: Path, tmp_path_factory) -> None:
    outside = tmp_path_factory.mktemp("outside") / "Secret.php"
    outside.write_text("<?php\nclass Secret {}\n", encoding="utf-8")
    idx = Index(_snapshot(project))
    assert idx.read(outside) is None
    assert idx.read(project / ".." / outside.parent.name / "Secret.php") is None
    assert Index(Snapshot(None)).read(outside) is None  # no project: only the open tabs


def test_composer_paths_outside_the_project_are_not_read(tmp_path: Path) -> None:
    """``composer.json`` and the autoload files belong to the project: an absolute folder
    or ``..`` in them must not make a click read files elsewhere."""
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "Secret.php").write_text("<?php\nnamespace Out;\nclass Secret {}\n", "utf-8")
    root = tmp_path / "proj"
    (root / "src").mkdir(parents=True)
    (root / "vendor/composer").mkdir(parents=True)
    (root / "composer.json").write_text(
        json.dumps({"autoload": {"psr-4": {"Out\\": "../outside/", "Abs\\": str(outside)}}}),
        "utf-8",
    )
    (root / "vendor/composer/autoload_psr4.php").write_text(
        "<?php\n$vendorDir = dirname(__DIR__);\n$baseDir = dirname($vendorDir);\n"
        "return array(\n    'Up\\\\' => array($baseDir . '/../outside'),\n);\n",
        "utf-8",
    )
    (root / "vendor/composer/autoload_classmap.php").write_text(
        "<?php\n$vendorDir = dirname(__DIR__);\n$baseDir = dirname($vendorDir);\n"
        "return array(\n    'Map\\\\Secret' => $baseDir . '/../outside/Secret.php',\n);\n",
        "utf-8",
    )
    forget()
    from php import defs_composer

    index = Index(Snapshot(str(root)))
    for name in ("Out\\Secret", "Abs\\Secret", "Up\\Secret", "Map\\Secret"):
        assert defs_composer.class_file(index, name) is None, name
        assert defs_composer.listed_class_file(index, name) is None, name
    (root / "src/t.php").write_text("<?php\nuse Out\\Secret;\nuse Map\\Secret as S;\n", "utf-8")
    snap = Snapshot(str(root), ("src/t.php",), 1)
    text = (root / "src/t.php").read_text(encoding="utf-8")
    for needle in ("Secret;", "Map\\Secret"):
        req = Request("php", text, text.index(needle) + 1, str(root / "src/t.php"))
        assert find_definitions(req, snap) == []
    forget()


def test_a_spent_budget_or_a_cancel_flag_ends_the_lookup(project: Path) -> None:
    rel = "src/Controller/BlogController.php"
    assert defs(project, rel, "findLatest(self", at=2)  # sanity: found without limits
    late = Budget(deadline=time.monotonic() - 1)
    assert defs(project, rel, "findLatest(self", at=2, budget=late) == []
    stop = Budget()
    stop.cancel.set()
    assert defs(project, rel, "findLatest(self", at=2, budget=stop) == []


def test_a_lookup_stops_at_the_next_file_when_cancelled_midway(project: Path) -> None:
    for n in range(300):
        (project / f"src/gen{n}.php").write_text(
            f"<?php\nclass Gen{n} {{ public function needle() {{}} }}\n", encoding="utf-8"
        )
    path = project / "src/x.php"
    path.write_text("<?php\n$thing->needle();\n", encoding="utf-8")
    budget = Budget()
    reads = 0
    original = Index.read

    def counting(self: Index, p: str | os.PathLike[str]) -> str | None:
        nonlocal reads
        reads += 1
        if reads == 5:
            budget.cancel.set()
        return original(self, p)

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(Index, "read", counting)
        assert defs(project, "src/x.php", "needle", at=1, budget=budget) == []
    assert reads < 20


def test_var_docblock_type_and_a_long_run_of_blanks(project: Path) -> None:
    path = project / "src/v.php"
    path.write_text(
        "<?php\nnamespace App;\n\nuse App\\Entity\\Post;\n\nclass V\n{\n"
        "    /**\n     * @var Post\n     */\n    private $post;\n\n"
        "    /** @var " + " \t" * 200_000 + "x */\n"
        "    public function run()\n    {\n        $this->post->getTitle();\n    }\n}\n",
        encoding="utf-8",
    )
    started = time.monotonic()
    found = first(project, defs(project, "src/v.php", "getTitle", at=2))
    assert found == ("src/Entity/Post.php", "public function getTitle(): ?string")
    assert time.monotonic() - started < 20.0


HOSTILE_PHP = {
    "blank lines then use": "<?php\n" + "\n" * 300_000 + "use A;\n",
    "many use lines": "<?php\n" + "use a\n" * 100_000,
    "use with no end": "<?php\nuse " + "A, " * 150_000,
    "namespace and blanks": "<?php\n" + " \n" * 300_000 + "namespace ",
    "word run": "<?php\n$x = " + "a" * 500_000 + ";",
    "word runs and blanks": "<?php\nfunction f(" + "ab " * 100_000 + "$x) { $x->go(); }",
    "many variables": "<?php\nfunction f() {\n" + "$x $x $x $x\n" * 50_000 + "$x->go();\n}",
    "closures": "<?php\nclass A { function f() {\n"
    + "function () use ($x) { " * 20_000
    + "$x->go(); }}",
    "chain": "<?php\n" + "$a" + "->b()" * 50_000 + "->go();",
    "parens": "<?php\n" + "f(" * 100_000 + "$x->go();",
    "long line": "<?php\n$a = '" + "x" * 1_000_000 + "'; $b->go();",
    "quotes": "<?php\n" + "'\"" * 200_000 + "$x->go();",
    "docblocks": "<?php\nclass A {\n"
    + "/** @var " * 50_000
    + "\n private $x;\n function f() { $this->x->go(); } }",
    "attributes": "<?php\n" + "#[" * 100_000 + "class A {}",
}


@pytest.mark.parametrize("name", sorted(HOSTILE_PHP))
def test_hostile_php_does_not_make_a_lookup_crawl(project: Path, name: str) -> None:
    text = HOSTILE_PHP[name]
    path = project / "src/hostile.php"
    path.write_bytes(text.encode("utf-8")[: defs_index.MAX_FILE_BYTES - 10])
    text = path.read_text(encoding="utf-8")
    snap = _snapshot(project)
    carets = {0, len(text) // 2, max(0, len(text) - 12)} | {
        text.rfind(s) for s in ("go", "A;", "A,", "$x", "namespace", "x)") if s in text
    }
    started = time.monotonic()
    for i in sorted(carets):
        find_definitions(Request("php", text, max(i, 0) + 1, str(path)), snap)
    assert time.monotonic() - started < 20.0, name


def test_hostile_markup_does_not_make_a_lookup_crawl(project: Path) -> None:
    for name, text in {
        "attributes": "<a " + 'b="' * 100_000,
        "greater-thans": '<p class="' + ">" * 200_000,
        "long name": "<p " + "a" * 300_000 + '="x">',
        "many tags": "<p class='btn'>" * 50_000,
        "style": "<style>" + ".a { " * 100_000,
    }.items():
        path = project / "templates/hostile.twig"
        path.write_text(text, encoding="utf-8")
        snap = _snapshot(project)
        started = time.monotonic()
        for i in (5, len(text) // 2, len(text) - 3):
            find_definitions(Request("twig", text, i, str(path)), snap)
        assert time.monotonic() - started < 20.0, name


def test_every_position_of_the_php_and_twig_files_is_safe(project: Path) -> None:
    """No lookup raises, wherever the caret is."""
    snap = _snapshot(project)
    for rel, text in FILES.items():
        syntax = {"php": "php", "twig": "twig"}.get(rel.rsplit(".", 1)[-1])
        if syntax is None:
            continue
        path = str(project / rel)
        for offset in range(0, len(text) + 1, 3):
            find_definitions(Request(syntax, text, offset, path), snap)


def test_the_text_cache_is_shared_but_not_the_unsaved_text(project: Path) -> None:
    a = Index(_snapshot(project, {str(project / "x.scss"): "$a: 1;"}))
    b = Index(_snapshot(project))
    assert a.read(str(project / "x.scss")) == "$a: 1;"
    assert b.read(str(project / "x.scss")) is None
    threads = [
        threading.Thread(target=lambda: [b.read(f) for f in b.files((".php",))]) for _ in range(4)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    assert not any(t.is_alive() for t in threads)


# -- review fixes ---------------------------------------------------------------------------------
def test_dnf_parameter_types_give_the_type_of_a_variable(project: Path) -> None:
    # a second class with the same method: only the real type tells them apart
    (project / "src/Other.php").write_text(
        "<?php\nnamespace App;\n\nclass Other { public function getTitle(): int {} }\n",
        encoding="utf-8",
    )
    (project / "src/dnf.php").write_text(
        "<?php\nnamespace App;\n\nuse App\\Entity\\Post;\n\n"
        "function t((Post&\\Countable)|null $p, int $n) { $p->getTitle(); }\n",
        encoding="utf-8",
    )
    found = defs(project, "src/dnf.php", "getTitle", at=2)
    assert where(project, found) == [("src/Entity/Post.php", "public function getTitle(): ?string")]


def test_names_in_attributes_are_classes_not_functions(project: Path) -> None:
    (project / "src/Attribute").mkdir()
    (project / "src/Attribute/Marker.php").write_text(
        "<?php\nnamespace App\\Attribute;\n\n#[\\Attribute]\nfinal class Marker {}\n",
        encoding="utf-8",
    )
    (project / "src/Attribute/Other.php").write_text(
        "<?php\nnamespace App\\Attribute;\n\nclass Other {}\n", encoding="utf-8"
    )
    (project / "src/attr.php").write_text(
        "<?php\nnamespace App;\n\nuse App\\Attribute\\{Marker, Other};\n\n"
        "#[Marker('x')]\nclass A {\n    #[Other, Marker(name: 'y')]\n    public function f() {}\n"
        "    #[Other(\n        1\n    ), Marker]\n    public function g() {}\n}\n",
        encoding="utf-8",
    )
    for needle, at, target in (
        ("Marker('x')", 1, "Marker.php"),
        ("Other, Marker(name", 1, "Other.php"),
        ("Marker(name", 1, "Marker.php"),
        ("Marker]", 1, "Marker.php"),
    ):
        assert first(project, defs(project, "src/attr.php", needle, at=at))[0].endswith(target), (
            needle
        )


def test_a_name_resolved_to_a_namespace_must_match_it(project: Path) -> None:
    (project / "src/foreign.php").write_text(
        "<?php\nnamespace App;\n\nuse Doctrine\\Foo\\Post;\n\nfunction f(Post $p) {}\n",
        encoding="utf-8",
    )
    assert defs(project, "src/foreign.php", "Foo\\Post", at=5) == []
    assert defs(project, "src/foreign.php", "Post $p", at=1) == []
    # the real one still resolves
    assert first(project, defs(project, "src/Controller/BlogController.php", "Article $a", at=1))[
        0
    ] == ("src/Entity/Post.php")


def test_use_function_and_the_namespace_decide_which_function(project: Path) -> None:
    (project / "src/Util").mkdir()
    (project / "src/Util/fn.php").write_text(
        "<?php\nnamespace App\\Util;\n\nfunction slugify(string $s): string { return $s; }\n"
        "function local_only() {}\n",
        encoding="utf-8",
    )
    (project / "src/global.php").write_text(
        "<?php\nfunction slugify($s) { return 'global'; }\nfunction plain() {}\n", encoding="utf-8"
    )
    (project / "src/call1.php").write_text(
        "<?php\nnamespace App\\Other;\n\nuse function App\\Util\\slugify;\n\nslugify('x');\n",
        encoding="utf-8",
    )
    (project / "src/call2.php").write_text(
        "<?php\nnamespace App\\Util;\n\nlocal_only();\nplain();\nslugify('y');\n", encoding="utf-8"
    )
    (project / "src/call3.php").write_text(
        "<?php\nnamespace App\\X;\n\nplain();\n", encoding="utf-8"
    )
    one = defs(project, "src/call1.php", "slugify('x')", at=2)
    assert [w[0] for w in where(project, one)] == ["src/Util/fn.php"]
    assert [w[0] for w in where(project, defs(project, "src/call2.php", "slugify('y')", at=2))] == [
        "src/Util/fn.php"
    ]
    assert first(project, defs(project, "src/call2.php", "plain()", at=1))[0] == "src/global.php"
    assert first(project, defs(project, "src/call3.php", "plain()", at=1))[0] == "src/global.php"
    assert first(project, defs(project, "src/call1.php", "slugify;", at=2))[0] == "src/Util/fn.php"


def test_namespace_relative_names_indented_and_long_use_lines(project: Path) -> None:
    (project / "src/rel.php").write_text(
        "<?php\nnamespace App\\Entity;\n\n$p = new namespace\\Post();\n", encoding="utf-8"
    )
    assert first(project, defs(project, "src/rel.php", "namespace\\Post", at=11))[0] == (
        "src/Entity/Post.php"
    )
    (project / "src/block.php").write_text(
        "<?php\nnamespace A {\n    use App\\Entity\\Post;\n\n    function f(Post $p) {}\n}\n",
        encoding="utf-8",
    )
    assert (
        first(project, defs(project, "src/block.php", "Post $p", at=1))[0] == "src/Entity/Post.php"
    )
    pad = ", ".join(f"Pad{n}" for n in range(120))  # a group of well over 400 characters
    (project / "src/group.php").write_text(
        f"<?php\nnamespace App;\n\nuse App\\Entity\\{{{pad}, Post}};\n\nfunction f(Post $p) {{}}\n",
        encoding="utf-8",
    )
    assert (
        first(project, defs(project, "src/group.php", "Post $p", at=1))[0] == "src/Entity/Post.php"
    )
    # a trait `use` inside a class is not an import
    (project / "src/tr.php").write_text(
        "<?php\nnamespace App;\n\nclass T {\n    use Post;\n}\nfunction g(Post $p) {}\n",
        encoding="utf-8",
    )
    assert first(project, defs(project, "src/tr.php", "Post $p", at=1))[0] == "src/Entity/Post.php"


def test_a_missing_class_does_not_read_every_file(project: Path) -> None:
    for n in range(1200):
        (project / f"src/gen{n}.php").write_text(f"<?php\nclass Gen{n} {{}}\n", encoding="utf-8")
    (project / "src/miss.php").write_text("<?php\nnew \\Nowhere\\Missing();\n", encoding="utf-8")
    reads = 0
    original = Index.read

    def counting(self: Index, p: str | os.PathLike[str]) -> str | None:
        nonlocal reads
        reads += 1
        return original(self, p)

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(Index, "read", counting)
        assert defs(project, "src/miss.php", "Missing", at=1) == []
    assert reads < 600


def test_the_class_map_is_read_once_per_lookup(project: Path) -> None:
    from php import defs_composer

    (project / "vendor/composer/autoload_classmap.php").write_text(
        "<?php\n$vendorDir = dirname(__DIR__);\nreturn array(\n);\n", encoding="utf-8"
    )
    (project / "src/many.php").write_text(
        "<?php\nnamespace App;\n\n$a = new Nope1(); $b = new Nope2(); $c = new Nope3();\n"
        "Nope1::x(); Nope2::y(); (new Nope3())->z();\n",
        encoding="utf-8",
    )
    calls = 0
    original = defs_composer._read_big

    def counting(index: Index, path: str) -> str | None:
        nonlocal calls
        calls += 1
        return original(index, path)

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(defs_composer, "_read_big", counting)
        defs(project, "src/many.php", "Nope1::x", at=7)
    assert calls <= 1


def test_the_active_text_is_capped_and_parsed_within_the_budget(project: Path) -> None:
    body = (
        "<?php\nclass Big {\n" + "    public function m() { return [1, 2, 3]; }\n" * 21_000 + "}\n"
    )
    tail = "$v = 1;\n$v;\n"
    assert len(body) < defs_index.MAX_FILE_BYTES
    path = project / "src/big.php"
    path.write_text("<?php\n", encoding="utf-8")
    snap = _snapshot(project)
    req = Request("php", body + tail, len(body) + len(tail) - 4, str(path))
    assert len(find_definitions(req, snap)) == 1  # the first $v
    spent = Budget(deadline=time.monotonic() + 0.01)  # the parse is stopped, not finished
    assert find_definitions(req, snap, spent) == []
    huge = "<?php\n" + "// x\n" * 400_000 + tail
    assert len(huge) > defs_index.MAX_FILE_BYTES
    assert find_definitions(Request("php", huge, len(huge) - 4, str(path)), snap) == []


# -- review fixes: what is kept, and links -----------------------------------------------
def test_everything_kept_is_dropped_when_idle_with_one_reused_timer(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(defs_index, "IDLE_S", 0.3)
    before = threading.active_count()
    for _ in range(40):  # many lookups: still one timer
        idx = Index(_snapshot(project))
        idx.read(project / "src/Entity/Post.php")
    assert threading.active_count() <= before + 1
    assert defs_index.kept_chars() > 0
    deadline = time.monotonic() + 5
    while defs_index.kept_chars() and time.monotonic() < deadline:
        time.sleep(0.05)
    assert defs_index.kept_chars() == 0 and defs_index.kept_roots() == []
    assert threading.active_count() <= before


def test_a_forgotten_project_is_not_refilled_by_a_lookup_still_running(project: Path) -> None:
    idx = Index(_snapshot(project))
    assert idx.files((".php",))
    assert idx.read(project / "src/Entity/Post.php") is not None
    assert defs_index.kept_chars() > 0
    forget(str(project))
    assert defs_index.kept_chars() == 0
    assert idx.read(project / "src/Repository/PostRepository.php") is not None  # still answers
    assert idx.memo("x", str(project / "src/Entity/Post.php"), len) is not None
    assert idx.files((".twig",))
    assert defs_index.kept_chars() == 0 and defs_index.kept_roots() == []


def test_file_listings_count_in_the_weight_and_go_with_the_project(project: Path) -> None:
    idx = Index(_snapshot(project))
    files = idx.files((".php", ".scss"))
    assert defs_index.kept_chars() >= sum(map(len, files))
    forget(str(project))
    assert defs_index.kept_chars() == 0


def _link(target: Path, link: Path) -> None:
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(target), str(link))
    else:
        link.symlink_to(target, target_is_directory=True)


def test_a_link_out_of_the_project_is_not_followed(project: Path, tmp_path_factory) -> None:
    outside = tmp_path_factory.mktemp("elsewhere")
    (outside / "Secret.php").write_text("<?php\nnamespace Ext;\nclass Secret {}\n", "utf-8")
    try:
        _link(outside, project / "vendor" / "linked")
    except OSError:
        pytest.skip("cannot make links here")
    idx = Index(_snapshot(project))
    assert idx.read(project / "vendor/linked/Secret.php") is None
    assert not idx.contains(str(project / "vendor/linked/Secret.php"))
    assert idx.contains(
        str(project / "vendor/symfony/framework-bundle/Controller/AbstractController.php")
    )
    # a Composer path repository: PSR-4 points through the link, and gives no answer
    psr4 = project / "vendor/composer/autoload_psr4.php"
    psr4.write_text(
        psr4.read_text(encoding="utf-8").replace(
            "return array(", "return array(\n    'Ext\\\\' => array($vendorDir . '/linked'),"
        ),
        encoding="utf-8",
    )
    (project / "src/ext.php").write_text("<?php\nuse Ext\\Secret;\nnew Secret();\n", "utf-8")
    assert defs(project, "src/ext.php", "Secret;", at=1) == []


@pytest.mark.parametrize(
    ("name", "decl", "active", "text", "needle"),
    [
        ("lib.php", "function go() {}\n", "src/i.php", "<?php\ngo();\n", "go()"),
        ("lib.php", "const GO = 1;\n", "src/i.php", "<?php\n$a = GO;\n", "GO"),
        ("lib.php", "define('GO', 1);\n", "src/i.php", "<?php\n$a = GO;\n", "GO"),
        ("lib.php", "class A { function go() {} }\n", "src/i.php", "<?php\n$u->go();\n", "go()"),
        ("lib.js", "function go() {}\n", "templates/i.twig", '<p onclick="go()">', "go()"),
        ("lib.css", ".go { a: b; }\n", "templates/i.twig", '<p class="go">', "go"),
        ("lib.txt", "", "templates/i.twig", '<p class="go"><style>' + ".go{a:b}\n" * 500, "go"),
    ],
)
def test_thousands_of_equal_names_give_a_short_list(
    project: Path, name: str, decl: str, active: str, text: str, needle: str
) -> None:
    """Every result costs a walk over its file, so their number is limited, not only shown."""
    (project / "src" / name).write_text(
        ("<?php\n" if name.endswith(".php") else "") + decl * 500, encoding="utf-8"
    )
    path = project / active
    path.write_text(text, encoding="utf-8")
    request = Request("php" if active.endswith(".php") else "twig", text, text.index(needle) + 1)
    found = find_definitions(dataclasses.replace(request, path=str(path)), _snapshot(project))
    assert 1 <= len(found) <= 60
