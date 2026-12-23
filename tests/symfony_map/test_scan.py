"""The static reading: PHP attributes, routes, templates, commands, entities."""

from __future__ import annotations

from pathlib import Path

from symfony_map import php, scan

from .fakes_sf import listing, sf_args


def test_attributes_with_their_targets() -> None:
    text = """<?php
namespace App\\Controller;
#[AsController, Route(path: '/a', name: "a_", methods: ['GET', 'POST'])]
final class A {
    #[Route('/x/{id}', 'x', requirements: ['id' => '\\d+, [a]'])]
    #[IsGranted('ROLE_USER')]
    public function show(int $id) {}

    #[ORM\\Column(type: Types::STRING, nullable: true)]
    private ?string $name = null;
}
"""
    attrs = list(php.attributes(text))
    assert [(a.name, a.target.kind, a.target.name) for a in attrs] == [
        ("AsController", "class", "A"),
        ("Route", "class", "A"),
        ("Route", "method", "show"),
        ("IsGranted", "method", "show"),
        ("ORM\\Column", "property", "name"),
    ]
    route = attrs[2]
    assert php.string(route.get("path", 0)) == "/x/{id}" and php.string(route.get("name", 1)) == "x"
    assert route.named["requirements"] == "['id' => '\\d+, [a]']"  # commas in strings stay
    assert php.strings(attrs[1].get("methods")) == ["GET", "POST"]
    assert attrs[4].short == "Column" and attrs[4].target.type == "?string"
    assert php.boolean(attrs[4].get("nullable")) and not php.boolean(attrs[4].get("unique"))
    assert php.namespace_of(text) == "App\\Controller"
    assert (
        php.class_name("Tag::class") == "Tag"
        and php.class_name("'App\\\\E\\\\Tag'") == "App\\E\\Tag"
    )
    assert php.method_line(text, "show") == 6 and php.method_line(text, "nope") is None
    assert list(php.attributes("<?php #[Route('/a'")) == []  # unbalanced: nothing, no error


def test_default_route_names_are_symfonys() -> None:
    name = scan.default_route_name
    assert name("App\\Controller\\BlogController", "edit") == "app_blog_edit"
    assert (
        name("App\\Controller\\Admin\\DashboardController", "indexAction")
        == "app_admin_dashboard_index"
    )
    assert name("App\\Controller\\HomeController", "__invoke") == "app_home__invoke"
    assert name("Acme\\BlogBundle\\Controller\\PostController", "list") == "acme_blog_post_list"


def test_routes_of_the_project(project: Path) -> None:
    routes = {r.name: r for r in scan.read_routes(project, *sf_args(project, "read_routes"))}
    assert sorted(routes) == [
        "app_admin_dashboard_index",
        "app_home",
        "blog_app_blog_edit",  # the class's name prefix applies to default names too
        "blog_index",
        "blog_show",
        "health",
        "legacy_feed",
    ]  # nothing from vendor/, not the "controllers" resource import
    show = routes["blog_show"]
    assert (show.path, show.methods, show.verbs) == ("/blog/{slug}", ("GET", "HEAD"), "GET|HEAD")
    assert (
        show.controller == "App\\Controller\\BlogController::show"
        and show.action == "BlogController::show"
    )
    assert Path(show.file) == project / "src/Controller/BlogController.php" and show.line == 24
    assert (routes["blog_index"].path, routes["blog_index"].methods) == ("/blog", ("GET",))
    assert (
        routes["blog_app_blog_edit"].path == "/blog/{id}/edit"
        and routes["blog_app_blog_edit"].verbs == "ANY"
    )
    home = routes["app_home"]
    assert (home.path, home.controller, home.line) == ("/", "App\\Controller\\HomeController", 11)
    assert routes["app_admin_dashboard_index"].methods == ("GET",)
    feed = routes["legacy_feed"]  # YAML: located through composer.json's psr-4
    assert Path(feed.file) == project / "src/Controller/BlogController.php" and feed.line == 39
    assert feed.methods == ("GET",)
    health = routes["health"]  # a controller outside the project: the YAML file itself
    assert Path(health.file) == project / "config/routes/health.yaml" and health.line == 0


def test_templates_and_their_uses(project: Path) -> None:
    templates = scan.read_templates(project, *sf_args(project, "read_templates"))
    assert sorted(templates) == [
        "base.html.twig",
        "blog/_card.html.twig",
        "blog/index.html.twig",
        "blog/show.html.twig",
        "home.html.twig",
    ]
    uses = scan.template_uses(
        project, "blog/show.html.twig", scan.Psr4.read(project), listing(project)
    )
    assert [(Path(u.file).name, u.line, u.where) for u in uses] == [
        ("BlogController.php", 30, "BlogController::show"),
        ("BlogController.php", 36, "BlogController::edit"),
    ]
    card = scan.template_uses(
        project, "blog/_card.html.twig", scan.Psr4.read(project), listing(project)
    )
    assert sorted(u.where for u in card) == ["blog/index.html.twig", "blog/show.html.twig"]
    assert (
        len(
            scan.template_uses(project, "base.html.twig", scan.Psr4.read(project), listing(project))
        )
        == 3
    )


def test_commands_and_entities(project: Path) -> None:
    (command,) = scan.read_commands(project, *sf_args(project, "read_commands"))
    assert (command.name, command.description, command.line) == ("app:import", "Import products", 7)
    entities = {e.name: e for e in scan.read_entities(project, *sf_args(project, "read_entities"))}
    assert sorted(entities) == ["Post", "Tag", "User"]
    post = entities["Post"]
    assert (post.fqcn, post.table, post.line) == ("App\\Entity\\Post", "blog_post", 9)
    assert [(f.name, f.type, f.primary, f.nullable) for f in post.fields] == [
        ("id", "integer", True, False),
        ("title", "string", False, False),
        ("body", "text", False, True),
        ("publishedAt", "datetime_immutable", False, False),
    ]
    assert [(r.kind, r.name, r.target, r.owning) for r in post.relations] == [
        ("ManyToOne", "author", "User", True),
        ("ManyToMany", "tags", "Tag", True),
    ]
    user = entities["User"]
    assert [(f.name, f.type, f.primary) for f in user.fields] == [
        ("id", "uuid", True),
        ("email", "string", False),
    ]
    assert [(r.kind, r.target, r.owning) for r in user.relations] == [
        ("OneToMany", "Post", False),
        ("OneToOne", "Profile", True),
    ]


def test_what_a_symfony_project_is(project: Path, tmp_path: Path) -> None:
    assert scan.is_symfony_project(project)
    plain = tmp_path / "plain"
    plain.mkdir()
    assert not scan.is_symfony_project(plain)
    (plain / "composer.json").write_text('{"require": {"symfony/framework-bundle": "^7"}}')
    assert scan.is_symfony_project(plain)
    (plain / "composer.json").write_text("not json")
    assert not scan.is_symfony_project(plain)
    assert scan.Psr4.read(plain).roots == [("App", plain / "src")]


PHP_ROUTES = """<?php
namespace App\\Controller;

use Symfony\\Component\\Routing\\Attribute\\Route;

#[Route('/inv', name: 'invoke_it', methods: ['POST'])]
final class InvokableController
{
    public function __invoke(): void {}
}

#[Route('/shop', name: 'shop_')]
class ShopController
{
    #[Route('/about', name: 'about')]
    #[Route('/about-us')]
    #[Route('/more')]
    public function aboutAction() {}

    #[Route(path: ['en' => '/cart', 'nl' => '/winkelwagen'], name: 'cart')]
    public function cart() {}

    #[Route('/item/{id<\\d{4}>}/{page?1}/{slug:post}')]
    public function item() {}

    #[Route('/plain')]
    public function plain_action() {}
}
"""


def test_invokable_localized_default_names_and_constraints() -> None:
    routes = {r.name: r for r in scan.routes_in(PHP_ROUTES, "f.php")}
    inv = routes["invoke_it"]  # a class-level Route on an invokable controller
    assert (inv.path, inv.methods, inv.controller) == (
        "/inv",
        ("POST",),
        "App\\Controller\\InvokableController",
    )
    assert (routes["shop_cart.en"].path, routes["shop_cart.nl"].path) == (
        "/shop/cart",
        "/shop/winkelwagen",
    )  # one route per locale
    # default names: per method, "_1" for the second unnamed route of one method, the
    # "Action" / "_action" suffix of the method dropped (only that)
    assert "shop_app_shop_about" in routes and "shop_app_shop_about_1" in routes
    assert "shop_app_shop_plain_" in routes and "shop_app_shop_cart.en" not in routes
    assert routes["shop_app_shop_item"].path == "/shop/item/{id}/{page}/{slug}"
    assert [n for n in routes if n.startswith("shop_about")] == ["shop_about"]


def test_normalize_path() -> None:
    assert (
        scan.normalize_path("/a/{id<\\d+>}/{b?5}/{c:post}/{d<[a-z]{2}>}/x")
        == "/a/{id}/{b}/{c}/{d}/x"
    )
    assert scan.normalize_path("/open/{x") == "/open/{x"


def test_yaml_routes_in_every_shape() -> None:
    text = """# a comment
block:
    path: /block   # trailing comment
    defaults:
        _controller: 'App\\Controller\\A::block'
    methods: [GET, 'POST']
flow:
    path: '/flow#anchor'
    defaults: { _controller: 'App\\Controller\\A::flow', _locale: en }
    methods: GET|HEAD
plain:
    path: /plain
    controller: App\\Controller\\A::plain
imported:
    resource: ../src/Controller/
    prefix: /x
    type: attribute
"""
    assert scan.yaml_routes(text) == [
        ("block", "/block", "App\\Controller\\A::block", ("GET", "POST")),
        ("flow", "/flow#anchor", "App\\Controller\\A::flow", ("GET", "HEAD")),
        ("plain", "/plain", "App\\Controller\\A::plain", ()),
    ]
