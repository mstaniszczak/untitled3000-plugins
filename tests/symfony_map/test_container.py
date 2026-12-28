"""Services, parameters, autowiring and environment variables: the source reading against the
answers a real Symfony gave for the same project (``container_project.py``), and the editor
side against API fakes."""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest
from untitled3000 import api

from symfony_map import classes, config_refs, console, env, index, scan, services, yamlish
from symfony_map import container as feature
from symfony_map import main as plugin

from . import container_project
from .fakes_sf import FakeView, SfContext, SfWindow, listing

STRIPE, PAYPAL = "App\\Pay\\StripeGateway", "App\\Pay\\PaypalGateway"


@pytest.fixture
def shop(project: Path) -> Path:
    return container_project.write(project)


def read(root: Path) -> services.Container:
    return services.read_container(root, scan.Psr4.read(root), listing(root))


def wired(c: services.Container, name: str) -> dict[str, tuple[str, str, str]]:
    info = c.classes[name][0]
    return {w.parameter.name: (w.kind, w.text, w.why) for _, w in services.wirings(c, info)}


# == the source ================================================================================
def test_services_of_the_source(shop: Path) -> None:
    c = read(shop)
    mailer = c.services["app.mailer"]
    assert (mailer.cls, mailer.origin, mailer.tags) == (
        "App\\Service\\Mailer",
        "yaml",
        ("app.sender", "app.other"),
    )
    assert mailer.arguments == (
        ("0", "%env(resolve:MAIL_DSN)%"),
        ("1", "@App\\Pay\\PlainFormatter"),
    )
    assert Path(mailer.file) == shop / "config/services.yaml"
    assert c.resolve("app.old_mailer") == mailer
    # excluded folder, #[Exclude], an interface; the test environment's alias does not win
    assert not {"App\\Dto\\Order", "App\\Service\\Mailer", "App\\Pay\\Formatter"} & set(c.services)
    assert c.services["App\\Pay\\Gateway"].alias == STRIPE
    assert c.parameters["app.currency"].value == "PLN"
    assert c.decorators == {"App\\Pay\\Rates": "App\\Pay\\CachedRates"}


def put(root: Path, files: dict[str, str]) -> None:
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


def test_imports_are_followed(tmp_path: Path) -> None:
    root = tmp_path / "shop"
    put(tmp_path, {"outside.yaml": "parameters:\n    out: 1\n"})
    put(
        root,
        {
            "config/services.yaml": (
                "imports:\n"
                "    - { resource: parameters.yaml }\n"
                "    - resource: 'more/'\n"
                "    - '../mod/*/params.yaml'\n"
                "    - ../../outside.yaml\n"
                "    - { resource: '%kernel.project_dir%/config/late.yaml', ignore_errors: true }\n"
                "    - { resource: gone.yaml, ignore_errors: not_found }\n"
                "parameters:\n    own: services\n"
                "when@test:\n    imports: [{ resource: only_test.yaml }]\n"
            ),
            "config/parameters.yaml": (
                "imports:\n    - { resource: services.yaml }\n"  # a circle
                "parameters:\n    own: imported\n    both: early\n    p: 1\n"
            ),
            "config/late.yaml": "parameters:\n    both: late\n",
            "config/more/a/deep.yaml": "services:\n    deep: { class: App\\Deep }\n",
            "config/only_test.yaml": "parameters:\n    both: test\n    t: 1\n",
            "mod/A/params.yaml": "parameters:\n    a: 1\n",
            "mod/A/other.yaml": "parameters:\n    other: 1\n",
        },
    )
    c = read(root)
    values = {q.name: q.value for q in c.parameters.values()}
    # the importing file wins, then the later import; another environment's never does
    assert values == {"own": "services", "both": "late", "p": "1", "a": "1", "t": "1"}
    assert c.services["deep"].cls == "App\\Deep"


def test_files_only_php_code_loads_give_parameters(tmp_path: Path) -> None:
    put(
        tmp_path,
        {
            "config/services.yaml": "parameters:\n    a: known\n",
            "config/modules_defaults.yaml": (
                "imports:\n    - { resource: '../src/Mod/params.yaml' }\n"
                "parameters:\n #a comment\n    a: loose\n    popup: 1800 #30 min\n"
                "services:\n    loose: { class: App\\Loose }\n"
            ),
            "config/routes.yaml": "parameters:\n    path: /x\n",
            "src/Mod/params.yaml": "parameters:\n    mod: 1\n",
        },
    )
    c = read(tmp_path)
    assert {q.name: q.value for q in c.parameters.values()} == {
        "a": "known",
        "popup": "1800",
        "mod": "1",
    }
    assert c.services == {}  # it may never be loaded: no service, no autowiring from it


def test_an_import_through_a_linked_folder(tmp_path: Path) -> None:
    put(
        tmp_path,
        {
            "config/services.yaml": (
                "imports:\n    - { resource: ../src/Modules/A/p.yaml }\n"
                "    - { resource: '../src/Modules/*/q.yaml' }\n"
            ),
            "Modules/A/p.yaml": "parameters:\n    p: 1\n",
            "Modules/A/q.yaml": "parameters:\n    q: 1\n",
        },
    )
    (tmp_path / "src").mkdir()
    try:
        (tmp_path / "src/Modules").symlink_to(tmp_path / "Modules", target_is_directory=True)
    except OSError:
        pytest.skip("no right to make symbolic links")
    paths = ["config/services.yaml", "Modules/A/p.yaml", "Modules/A/q.yaml"]  # the real ones
    c = services.read_container(tmp_path, scan.Psr4.read(tmp_path), paths)
    assert set(c.parameters) == {"p", "q"}


def test_autowiring_as_symfony_does_it(shop: Path) -> None:
    c = read(shop)
    assert wired(c, "App\\Service\\Checkout") == {
        "gateway": ("service", STRIPE, "alias of the type"),
        "backupGateway": ("service", PAYPAL, "alias named $backupGateway"),
        "other": ("service", PAYPAL, "#[Target]"),
        "formatter": ("service", "App\\Pay\\PlainFormatter", "the only implementation"),
        "rates": ("service", "App\\Pay\\CachedRates", "the type, decorated"),
        "logger": ("none", "", "not in the project's source (a bundle's service?)"),
        "mailer": ("service", "app.mailer", "#[Autowire]"),
        "dir": ("value", "%kernel.project_dir%/var", "#[Autowire]"),
        "money": ("parameter", "app.currency", "#[Autowire]"),
        "secret": ("env", "APP_SECRET", "#[Autowire]"),
        "shopName": ("value", "Shop", "bind string $shopName"),
        "currency": ("parameter", "app.currency", "bind $currency"),
        "retries": ("default", "3", "the default value"),
        "late": ("service", "App\\Pay\\PlainFormatter", "the only implementation"),
    }
    assert wired(c, PAYPAL) == {"paypalKey": ("env", "PAYPAL_KEY", "configured argument")}
    assert wired(c, "App\\Pay\\CachedRates") == {
        "inner": ("service", "App\\Pay\\Rates", "the decorated service")
    }
    # an action: the service, not the request nor the route's id
    assert wired(c, "App\\Controller\\ShopController") == {
        "checkout": ("service", "App\\Service\\Checkout", "the type")
    }


def test_two_implementations_without_an_alias_are_both_named(shop: Path) -> None:
    (shop / "src/Pay/HtmlFormatter.php").write_text(
        "<?php\nnamespace App\\Pay;\n\nclass HtmlFormatter extends PlainFormatter\n{\n}\n"
    )
    c = read(shop)
    info = c.classes["App\\Service\\Checkout"][0]
    late = next(w for _, w in services.wirings(c, info) if w.parameter.name == "late")
    assert (late.kind, late.choices) == (
        "several",
        ("App\\Pay\\HtmlFormatter", "App\\Pay\\PlainFormatter"),
    )


def test_the_console_answer_wins_and_knows_the_bundles(shop: Path) -> None:
    source = read(shop)

    def service(name: str, *arguments: str) -> dict:
        given = [{"type": "service", "id": a} for a in arguments]
        return {"class": name, "arguments": given, "tags": [{"name": "t"}, {"name": "t"}]}

    six = (PAYPAL, PAYPAL, PAYPAL, ".errored.x", "App\\Pay\\CachedRates", "monolog.logger")
    data = {
        "definitions": {
            "App\\Service\\Checkout": service("App\\Service\\Checkout", *six),
            PAYPAL: service(PAYPAL),
            "monolog.logger": service("Monolog\\Logger"),
        },
        "aliases": {
            "Psr\\Log\\LoggerInterface": {"service": "monolog.logger"},
            "App\\Pay\\Gateway": {"service": PAYPAL},
        },
    }
    live, arguments = services.merge_console(data, source)
    info = live.classes["App\\Service\\Checkout"][0]
    got = {w.parameter.name: w for _, w in services.wirings(live, info, arguments)}
    assert (got["gateway"].text, got["gateway"].why) == (PAYPAL, "alias of the type")
    assert (got["logger"].text, got["logger"].cls) == ("monolog.logger", "Monolog\\Logger")
    assert live.services["monolog.logger"].tags == ("t",)
    # after a save: the project's from the source, the bundles' from the older answer
    mixed = services.with_older_console(source, live)
    assert mixed.services["App\\Pay\\Gateway"].alias == STRIPE and not mixed.complete
    assert mixed.resolve("Psr\\Log\\LoggerInterface") == live.services["monolog.logger"]
    with pytest.raises(console.ConsoleError, match="no services"):
        console.container_json("[]")


def test_vendor_classes_are_found_inside_the_project_only(shop: Path, tmp_path: Path) -> None:
    (tmp_path / "out/src").mkdir(parents=True)
    (tmp_path / "out/src/Leak.php").write_text("<?php\nnamespace Out;\nclass Leak {}\n")
    (shop / "vendor/acme/log/src").mkdir(parents=True)
    (shop / "vendor/acme/log/src/Logger.php").write_text(
        "<?php\n\nnamespace Acme\\Log;\n\nfinal class Logger\n{\n}\n"
    )
    (shop / "vendor/composer").mkdir()
    (shop / "vendor/composer/autoload_psr4.php").write_text(
        "<?php\nreturn array(\n"
        "    'Out\\\\' => array($baseDir . '/../out/src'),\n"
        "    'Acme\\\\Log\\\\' => array($vendorDir . '/acme/log/src'),\n);\n"
    )
    c, psr4 = read(shop), scan.Psr4.read(shop)
    place = services.class_place("Acme\\Log\\Logger", c, shop, psr4)
    assert place == (str(shop / "vendor/acme/log/src/Logger.php"), 4)
    assert services.class_place("Out\\Leak", c, shop, psr4) is None
    assert services.class_place("Acme\\Log\\Nope", c, shop, psr4) is None


def test_yaml_entries() -> None:
    text = (
        "a:\n  'b c': \"x # y\" # note\n  list:\n  - one\n  - k: v\n    l: w\n"
        "  text: |\n    not: a key\n  e: {f: 1, g: [2, 3]}\n"
    )
    got = [(e.path, e.value, e.line) for e in yamlish.entries(text)]
    assert got == [
        (("a",), "", 0),
        (("a", "b c"), '"x # y"', 1),
        (("a", "list"), "", 2),
        (("a", "list", "-"), "one", 3),
        (("a", "list", "-", "k"), "v", 4),
        (("a", "list", "-", "l"), "w", 5),
        (("a", "text"), "|", 6),
        (("a", "e"), "{f: 1, g: [2, 3]}", 8),
    ]
    assert yamlish.flow_map("{class: App\\X, args: ['@a', \"b\"]}") == {
        "class": "App\\X",
        "args": "['@a', \"b\"]",
    }
    assert yamlish.scalar('"App\\\\X"') == "App\\X"


# == environment variables =====================================================================
def test_env_files(shop: Path) -> None:
    files = index.ProjectIndex(str(shop), listing(shop))
    found = env.variables(container_project.FILES[".env"])
    assert [(v.name, v.value, v.line) for v in found] == [
        ("APP_SECRET", "", 1),
        ("MAIL_FROM", "shop@example.com", 2),
        ("PAYPAL_KEY", "abc", 3),
        ("MAIL_DSN", "smtp://user:hunter2@localhost", 4),
        ("GREETING", "a", 5),
        ("MAIL_COPY", "${MAIL_FROM}", 7),
    ]
    assert [Path(d.path).name for d in env.definitions(files, "PAYPAL_KEY")] == [
        ".env",
        ".env.local",
    ]
    uses = [(Path(u.path).name, u.line) for u in env.uses(files, "MAIL_FROM")]
    assert uses == [("compose.yaml", 3), ("services.yaml", 2), ("ShopController.php", 14)]


def test_secrets_are_not_shown() -> None:
    def shown(name: str, value: str, file: str = ".env") -> str:
        return env.Variable(name, value, file, 0, 0).shown

    assert shown("MAIL_FROM", "me") == "`me`"
    assert "not shown" in shown("PAYPAL_KEY", "abc") and "not shown" in shown("APP_SECRET", "x")
    assert "not shown" in shown("MAIL_FROM", "me", ".env.local")
    assert shown("MAIL_DSN", "smtp://user:hunter2@host/x") == "`smtp://user:***@host/x`"
    assert shown("KEYBOARD", "pl") == "`pl`"


# == what is under the caret ===================================================================
@pytest.mark.parametrize(
    ("syntax", "line", "needle", "kind", "name"),
    [
        ("yaml", "    x: '@app.mailer'", "mailer", "service", "app.mailer"),
        ("yaml", "    x: '@?App\\Pay\\Gateway'", "Pay", "service", "App\\Pay\\Gateway"),
        ("yaml", "        alias: app.mailer", "mailer", "service", "app.mailer"),
        ("yaml", "    App\\Pay\\Rates:", "Rates", "class", "App\\Pay\\Rates"),
        ("yaml", "    x: '%app.currency%/%app.b%'", "app.b", "parameter", "app.b"),
        ("yaml", "    x: '%env(json:file:LIST)%'", "json", "env", "LIST"),
        ("yaml", "    x: 'me@example.com'", "example", None, ""),
        ("yaml", "    x: '@@literal'", "literal", None, ""),
        ("php", "#[Autowire(service: 'app.mailer')]", "mailer", "service", "app.mailer"),
        ("php", "#[Autowire('@app.mailer')]", "mailer", "service", "app.mailer"),
        ("php", "#[Autowire('%app.currency%')]", "currency", "parameter", "app.currency"),
        ("php", "#[Autowire(env: 'bool:DEBUG')]", "DEBUG", "env", "DEBUG"),
        ("php", "$_ENV['MAIL_FROM']", "FROM", "env", "MAIL_FROM"),
        ("php", "$this->getParameter('app.currency')", "app", "parameter", "app.currency"),
        ("php", "$x = 'app.mailer';", "app", None, ""),
        ("dotenv", "MAIL_COPY=${MAIL_FROM}", "FROM", "env", "MAIL_FROM"),
        ("dotenv", "MAIL_COPY=x", "COPY", "env_name", "MAIL_COPY"),
        ("dotenv", "# MAIL_COPY=x", "COPY", None, ""),
        ("twig", "'@app.mailer'", "app", None, ""),
        ("twig", "{% set t = parameter('app.x') %}", "app", "parameter", "app.x"),
        ("twig", '{{ parameter( "app.x" ) }}', "app", "parameter", "app.x"),
        ("twig", "{{ env('APP_X') }}", "APP", "env", "APP_X"),
        ("twig", "{{ form.parameter('app.x') }}", "app", None, ""),
        ("twig", "{{ my_parameter('app.x') }}", "app", None, ""),
        ("twig", "{{ parameter('%app.x%') }}", "app", None, ""),
    ],
)
def test_refs(syntax: str, line: str, needle: str, kind: str | None, name: str) -> None:
    ref = config_refs.ref_at(syntax, line, line.index(needle) + 1)
    assert (ref.kind, ref.name) == (kind, name) if ref is not None else kind is None


@pytest.mark.parametrize(
    ("syntax", "text", "kind", "typed"),
    [
        ("yaml", "    x: '@app.|'", "service", "app."),
        ("yaml", "    x: '%app|'", "parameter", "app"),
        ("yaml", "    x: '%a%|'", None, ""),
        ("yaml", "    x: '%env(int:PO|'", "env", "PO"),
        ("yaml", "    alias: ap|", "service", "ap"),
        ("php", "#[Autowire(service: 'app|')]", "service", "app"),
        ("php", "#[Autowire('@|')]", "service", ""),
        ("php", "#[Autowire(env: '|')]", "env", ""),
        ("php", "$x = 'a@|'", None, ""),
        ("php", "$x = |", None, ""),
        ("twig", "{{ parameter('app|') }}", "parameter", "app"),
        ("twig", "{{ path('app|') }}", None, ""),
        ("twig", "{{ '%app|' }}", None, ""),
    ],
)
def test_what_is_being_typed(syntax: str, text: str, kind: str | None, typed: str) -> None:
    col = text.index("|")
    ref = config_refs.completion_at(syntax, text.replace("|", ""), col)
    assert (ref.kind, ref.name) == (kind, typed) if ref is not None else kind is None


def test_hostile_text_costs_time_in_proportion() -> None:
    n = 40_000
    began = time.perf_counter()
    for text in (
        "'\\" * n,
        "/*" * n,
        "class A {" + "function f(" * n,
        "class A { function f(" + "#[A] " * n,
        "class A { function f(" + "(" * n + ")" * n + ") }",
        "class A " + "a " * n,
        "use A\\{" * n,
    ):
        classes.classes_in(text)
    for text in ("a: " * n, "- " * n, "a:\n" * n, "'" * n, "[" * n):
        yamlish.entries(text)
    for line in ("%env(" * n, "a\\" * n, "@" * n, "'" * n, "a:" * n):
        for syntax in config_refs.SYNTAXES:
            config_refs.ref_at(syntax, line, n)
            config_refs.completion_at(syntax, line, n)
    assert time.perf_counter() - began < 8.0


# == the editor side ===========================================================================
def start(
    root: Path, settings: dict | None = None, *, trusted: bool = True
) -> tuple[SfContext, SfWindow]:
    window = SfWindow(root)
    ctx = SfContext(window, settings or {"live": False}, trusted=trusted)
    plugin.SymfonyMap(ctx).activate()
    return ctx, window


def view_of(root: Path, rel: str) -> FakeView:
    syntax = "php" if rel.endswith(".php") else "yaml" if rel.endswith(".yaml") else "dotenv"
    return FakeView((root / rel).read_text(encoding="utf-8"), path=root / rel, syntax=syntax)


def go(ctx: SfContext, view: FakeView, needle: str) -> list[tuple[str, int]]:
    found = ctx.resolve(ctx.definitions[1](view, view.text().index(needle) + 2)) or []
    return [(loc.path.name, loc.line) for loc in found]


def test_go_to_definition(shop: Path) -> None:
    ctx, _window = start(shop)
    yaml = view_of(shop, "config/services.yaml")
    assert go(ctx, yaml, "app.mailer\n\nwhen") == [("Mailer.php", 7), ("services.yaml", 24)]
    assert go(ctx, yaml, "PaypalGateway'") == [("PaypalGateway.php", 3), ("services.yaml", 20)]
    assert go(ctx, yaml, "app.currency%") == [("services.yaml", 1)]
    assert go(ctx, yaml, "PAYPAL_KEY") == [(".env", 3), (".env.local", 0)]
    php = view_of(shop, "src/Controller/ShopController.php")
    assert go(ctx, php, "app.mailer") == [("Mailer.php", 7), ("services.yaml", 24)]
    assert go(ctx, php, "app.currency") == [("services.yaml", 1)]
    assert go(ctx, php, "page") == []  # ->get() of a query: no service, no answer
    dotenv = view_of(shop, ".env")
    assert go(ctx, dotenv, "PAYPAL_KEY") == [("services.yaml", 22)]  # from the name: its uses
    assert go(ctx, dotenv, "MAIL_FROM}") == [(".env", 2), (".env.local", 1)]
    compose = view_of(shop, "compose.yaml")  # outside config/: not Symfony's YAML
    assert ctx.definitions[1](compose, 5) is None


def test_a_parameter_in_twig(shop: Path) -> None:
    put(
        shop,
        {
            "config/modules_defaults.yaml": "parameters:\n    app_popup: 1800\n",
            "templates/p.html.twig": (
                "<script>{% set t = parameter('app_popup') %}{{ parameter('nope') }}</script>"
            ),
        },
    )
    ctx, _window = start(shop)
    rel = shop / "templates/p.html.twig"
    view = FakeView(rel.read_text(encoding="utf-8"), path=rel, syntax="twig")
    assert go(ctx, view, "app_popup") == [("modules_defaults.yaml", 1)]
    assert go(ctx, view, "nope") == []
    assert ctx.resolve(ctx.hovers[1](view, view.text().index("nope") + 1)) is None
    h = ctx.resolve(ctx.hovers[1](view, view.text().index("app_popup") + 1))
    assert "`1800`" in h.markdown


def test_hovers(shop: Path) -> None:
    ctx, _window = start(shop)

    def hover(view: FakeView, needle: str) -> str:
        h = ctx.resolve(ctx.hovers[1](view, view.text().index(needle) + 2))
        return h.markdown if h is not None else ""

    yaml = view_of(shop, "config/services.yaml")
    assert hover(yaml, "app.mailer\n\nwhen") == (
        "Service **app.mailer**\n\n`App\\Service\\Mailer`\n\ntags: `app.sender`, `app.other`\n\n"
        "`config/services.yaml:25`"
    )
    assert "**app.currency**\n\n`PLN`" in hover(yaml, "app.currency%")
    assert "hunter2" not in hover(yaml, "MAIL_DSN") and "`.env`" in hover(yaml, "MAIL_DSN")
    checkout = view_of(shop, "src/Service/Checkout.php")
    text = hover(checkout, "$gateway,")
    assert text.startswith(f"Symfony injects the service **{STRIPE}** into `$gateway`")
    assert hover(checkout, "$this->gateway") == text
    assert hover(checkout, "$this->late") == ""  # set by a setter: not the constructor's
    order = view_of(shop, "src/Dto/Order.php")
    assert hover(order, "$gateway") == ""  # not a service
    controller = view_of(shop, "src/Controller/ShopController.php")
    assert "App\\Service\\Checkout" in hover(controller, "$checkout")
    assert hover(controller, "$request,") == "" and hover(controller, "$id)") == ""
    unknown = FakeView("x: '@nope.x'", path=shop / "config/a.yaml", syntax="yaml")
    assert "not known to the source reading" in hover(unknown, "nope")


def test_completion(shop: Path) -> None:
    ctx, _window = start(shop)

    def labels(text: str, syntax: str = "yaml") -> dict[str, api.CompletionItem]:
        view = FakeView(text.replace("|", ""), path=shop / f"config/x.{syntax}", syntax=syntax)
        items = ctx.resolve(ctx.completions[1](view, text.index("|"))) or []
        return {i.label: i for i in items}

    got = labels("x: '@app.|'")
    assert "app.mailer" in got and STRIPE in got
    assert not any(" " in label for label in got)  # "Gateway $backup" is no reference
    assert got["app.old_mailer"].detail == "alias of app.mailer"
    double = labels('x: "@App|"')[STRIPE]
    assert double.insert_text == STRIPE.replace("\\", "\\\\")
    percent = labels("x: '%|'")
    assert {"app.currency", "kernel.project_dir", "env(MAIL_FROM)"} <= set(percent)
    names = labels("#[Autowire(env: '|')]", "php")
    assert names["MAIL_FROM"].detail == ".env, .env.local"
    assert "env(MAIL_FROM)" in labels("#[Autowire('%|')]", "php")
    assert labels("sprintf('%|')", "php") == {}
    assert labels("$x = 'a|'", "php") == {}


def test_go_to_service(shop: Path) -> None:
    ctx, window = start(shop)
    ctx.invoke("symfony_map.go_to_service")
    rows, _, placeholder = window.panels[-1]
    assert placeholder == "Service id or class"
    assert ("app.mailer", "App\\Service\\Mailer") in [(r.text, r.hint) for r in rows]
    window.pick("app.old_mailer")
    ctx.run_all()
    assert window.opened[-1] == (shop / "src/Service/Mailer.php", 7)


def test_show_autowiring(shop: Path) -> None:
    ctx, window = start(shop)
    view = view_of(shop, "src/Service/Checkout.php")
    caret = view.text().index("$backupGateway")
    view.set_selections([api.Region(caret, caret)])
    ctx.invoke("symfony_map.show_autowiring", view)
    rows, _, placeholder = window.panels[-1]
    assert placeholder == "Injected into Checkout" and len(rows) == 14
    assert (rows[0].text, rows[0].hint) == (  # the parameter at the caret first
        f"$backupGateway  →  {PAYPAL}",
        "Gateway · alias named $backupGateway",
    )
    for row, place in (
        ("$gateway", ("src/Pay/StripeGateway.php", 6)),
        ("$mailer", ("src/Service/Mailer.php", 7)),
        ("$secret", (".env", 1)),
        ("$currency", ("config/services.yaml", 1)),
    ):
        window.panels[-1][1](next(r for r in rows if r.text.startswith(row + " ")))
        ctx.run_all()
        assert window.opened[-1] == (shop / place[0], place[1])
    order = view_of(shop, "src/Dto/Order.php")
    ctx.invoke("symfony_map.show_autowiring", order)
    assert window.panels[-1][2] == "Injected into Order (not registered as a service)"
    ctx.invoke("symfony_map.show_autowiring", view_of(shop, "src/Pay/Rates.php"))
    assert window.statuses[-1] == "Symfony: nothing is injected into Rates"


def test_uses_of_an_environment_variable(shop: Path) -> None:
    ctx, window = start(shop)
    view = view_of(shop, ".env")
    caret = view.text().index("PAYPAL_KEY")
    view.set_selections([api.Region(caret, caret)])
    ctx.invoke("symfony_map.uses_of_env_variable", view)
    assert window.opened[-1] == (shop / "config/services.yaml", 22)
    ctx.invoke("symfony_map.uses_of_env_variable")
    window.pick("MAIL_FROM")
    ctx.run_all()
    assert window.panels[-1][2] == "Uses of MAIL_FROM" and len(window.panels[-1][0]) == 3


def test_the_console_runs_only_for_a_command_in_a_trusted_folder(
    shop: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[list[str]] = []

    def run(php: object, script: object, args: list[str], **kwargs: object) -> str:
        calls.append(args)
        definition = {"class": "Acme\\Clock", "arguments": [], "tags": []}
        return json.dumps({"definitions": {"clock": definition}, "aliases": {}})

    monkeypatch.setattr(feature.console, "run", run)
    yaml = FakeView("x: '@clock'", path=shop / "config/a.yaml", syntax="yaml")
    ctx, _window = start(shop, {"live": True}, trusted=False)
    ctx.invoke("symfony_map.go_to_service")
    assert calls == []
    ctx, window = start(shop, {"live": True})
    assert "not known" in ctx.resolve(ctx.hovers[1](yaml, 6)).markdown and calls == []
    ctx.invoke("symfony_map.go_to_service")
    ctx.invoke("symfony_map.go_to_service")  # still fresh: not asked again
    assert calls == [["debug:container", "--format=json"]]
    assert [r.text for r in window.panels[-1][0]] == ["clock"]
    saved = api.Event("file_saved", view=None, path=shop / "src/Pay/Rates.php")
    ctx.events.emit(saved)
    assert "Acme\\Clock" in ctx.resolve(ctx.hovers[1](yaml, 6)).markdown  # the bundle's stays
    assert len(calls) == 1
    window.pick("clock")
    ctx.run_all()
    assert window.statuses[-1] == "Symfony: clock is not in the project"
