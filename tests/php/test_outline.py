"""The PHP outline (php/outline.py): classes, members with visibility and signatures,
PHP 8.4 syntax, broken code while typing, and input that must not make it crawl."""

from __future__ import annotations

import random
import time
from collections.abc import Sequence

import pytest

from php.outline import Node, outline

CONTROLLER = """<?php

namespace App\\Controller;

use Symfony\\Component\\HttpFoundation\\{Request, Response};

#[Route(path: '/admin/module/shop')]
final class BossController extends AbstractController implements \\Countable
{
    use SomeTrait, Other { foo as bar; }
    private const CSRF = 'shop_token_exceptions_very_long_token_value';
    public const string TYPED = "x{$a["}"]}y";
    protected ?Foo $foo = null, $bar;
    var $old;
    public static int $count = 0;

    public function __construct(private readonly Service $svc, protected int $n = 3, $plain = []) {}

    #[Route(path: '/team/{_locale}', methods: ['GET'], options: ['expose' => true])]
    public function teamAction(Request $request, string $_locale): Response
    {
        $f = function () { return '}'; };
        $c = new class { public function inner() {} };
        // } a comment brace
        /* { another */
        return $this->render('x.html.twig');
    }

    public function editAction(
        Request $request,
        #[Autowire(service: 'module.shop.service.provider')]
        ?ModuleService $audit = null
    ): Response {
        $x = <<<EOT
        } { "
        EOT;
        return $x;
    }

    private function cycleId(mixed $value): int|null { return null; }
    abstract protected function &refs(array &$a, string ...$rest): static;
    function noVisibility() {}
}
"""


def label(n: Node) -> str:
    return n.name + n.detail


def names(nodes: Sequence[Node]) -> list[str]:
    return [n.name for n in nodes]


def only_namespace(text: str) -> Node:
    (ns,) = outline(text)
    assert ns.kind == "namespace"
    return ns


def test_class_members_with_visibility_and_signatures() -> None:
    (ns,) = outline(CONTROLLER)
    assert (ns.kind, ns.name) == ("namespace", "App\\Controller")
    (cls,) = ns.children
    assert (cls.name, cls.kind, cls.visibility) == ("BossController", "class", "")
    rows = [(c.kind, c.visibility, label(c)) for c in cls.children]
    assert rows == [
        ("constant", "private", "CSRF = 'shop_token_exceptions_very_l…"),
        ("constant", "public", 'TYPED: string = "x{$a["}"]}y"'),
        ("property", "protected", "foo: ?Foo"),
        ("property", "protected", "bar: ?Foo"),
        ("property", "public", "old"),
        ("property", "public", "count: int"),
        ("constructor", "public", "__construct(svc: Service, n: int, plain)"),
        ("property", "private", "svc: Service"),  # promoted
        ("property", "protected", "n: int"),
        ("method", "public", "teamAction(request: Request, _locale: string): Response"),
        ("method", "public", "editAction(request: Request, audit: ?ModuleService): Response"),
        ("method", "private", "cycleId(value: mixed): int|null"),
        ("method", "protected", "refs(a: array, ...rest: string): static"),
        ("method", "public", "noVisibility()"),
    ]


def test_offsets_are_characters_and_cover_the_body() -> None:
    (ns,) = outline(CONTROLLER)
    cls = ns.children[0]
    team = next(c for c in cls.children if c.name == "teamAction")
    assert CONTROLLER[team.name_start : team.name_end] == "teamAction"
    assert CONTROLLER[team.start :].startswith("#[Route(path: '/team")  # the attribute is in
    assert CONTROLLER[team.end - 1] == "}"
    assert CONTROLLER[team.end :].startswith("\n\n    public function editAction")
    assert CONTROLLER[cls.start :].startswith("#[Route(path: '/admin")
    assert cls.end == len(CONTROLLER) - 1


def test_non_ascii_names_use_character_offsets() -> None:
    text = "<?php /* żółć 😀 */ class Zażółć { public function gęś(): void {} }"
    (cls,) = outline(text)
    assert text[cls.name_start : cls.name_end] == "Zażółć"
    (m,) = cls.children
    assert (m.name, text[m.name_start : m.name_end]) == ("gęś", "gęś")


def test_crlf_text_keeps_offsets() -> None:
    text = CONTROLLER.replace("\n", "\r\n")
    cls = outline(text)[0].children[0]
    for c in cls.children:
        assert text[c.name_start : c.name_end].lstrip("$") == c.name


def test_interfaces_enums_traits_and_top_level() -> None:
    src = """<?php
interface Foo { const A = 1; public function bar(): void; }
enum Suit: string implements HasLabel {
    case Hearts = 'H';
    case Spades = 'S';
    const Wild = self::Spades;
    public function label(): string { return match($this) { default => '' }; }
}
trait T { public $x; }
function helper($a, &$b): void {}
const TOP = 1;
$x = Foo::class; $y = enum(1); $z = $obj->function;
?>
<div class="x"><?= $x ?> function notPhp() {}</div>
<?php function after() {}
"""
    syms = outline(src)
    assert [(s.kind, label(s)) for s in syms] == [
        ("interface", "Foo"),
        ("enum", "Suit"),
        ("trait", "T"),
        ("function", "helper(a, b): void"),
        ("constant", "TOP = 1"),
        ("function", "after()"),
    ]
    assert [label(s) for s in syms[1].children] == [
        "Hearts = 'H'",
        "Spades = 'S'",
        "Wild = self::Spades",
        "label(): string",
    ]
    assert [s.kind for s in syms[1].children][:2] == ["enum_member", "enum_member"]
    assert syms[0].children[1].visibility == "public"  # interface members: public


def test_namespace_blocks_nest_and_conditional_functions_stay() -> None:
    src = """<?php
namespace A { class One {} }
namespace B {
    if (!function_exists('b')) { function b() {} }
    class Two { public function m() {} }
}
"""
    a, b = outline(src)
    assert (a.kind, a.name, names(a.children)) == ("namespace", "A", ["One"])
    assert (b.kind, b.name, names(b.children)) == ("namespace", "B", ["b", "Two"])
    assert src[b.end - 1] == "}"


def test_semicolon_namespaces_take_what_follows_up_to_the_next_one() -> None:
    src = "<?php\nnamespace A;\nclass One {}\nnamespace B\\C;\nfunction f() {}\nclass Two {}\n"
    a, b = outline(src)
    assert (a.name, names(a.children)) == ("A", ["One"])
    assert (b.name, names(b.children)) == ("B\\C", ["f", "Two"])
    assert a.end <= b.start
    assert b.end == len(src)


def test_global_namespace_block_and_namespace_relative_names() -> None:
    src = "<?php\nnamespace { class G {} }\n$x = new namespace\\Foo();\n"
    (g,) = outline(src)
    assert names(g.children) == ["G"]


def test_property_hooks_and_typed_constants() -> None:
    src = """<?php class P {
    public string $full { get => $this->a . $this->b; }
    final public const int MAX = 10;
    public function after() {}
}"""
    (cls,) = outline(src)
    assert [label(c) for c in cls.children] == ["full: string", "MAX: int = 10", "after()"]


def test_php_84_asymmetric_visibility_and_hooked_promoted_parameters() -> None:
    src = """<?php class P {
    public private(set) int $a = 1;
    protected(set) string $b;
    private(set) readonly array $c;
    public function __construct(
        public private(set) int $id,
        public string $n { set => trim($n); }
    ) {}
    public function after() {}
}"""
    (cls,) = outline(src)
    rows = [(c.kind, c.visibility, label(c)) for c in cls.children]
    assert rows == [
        ("property", "public", "a: int"),
        ("property", "public", "b: string"),
        ("property", "public", "c: array"),
        ("constructor", "public", "__construct(id: int, n: string)"),
        ("property", "public", "id: int"),
        ("property", "public", "n: string"),
        ("method", "public", "after()"),
    ]


def test_attributes_readonly_class_and_enum_with_interface() -> None:
    src = """<?php
#[A, B(1)] #[C]
final readonly class V { public function __construct(public int $x = 0) {} }
abstract class W { abstract public function f(): int; }
"""
    v, w = outline(src)
    assert (v.name, names(v.children)) == ("V", ["__construct", "x"])
    assert src[v.start :].startswith("#[A, B(1)]")
    assert (w.name, label(w.children[0])) == ("W", "f(): int")


def test_anonymous_classes_and_closures_do_not_leak_members() -> None:
    src = """<?php
$o = new class(1) extends Base implements I { public function inner() {} const X = 1; };
$f = function (int $a) use ($o): int { function nested() {} class Local {} return 1; };
$g = fn($x) => $x * 2;
$h = static function () {};
function real() {}
"""
    assert names(outline(src)) == ["real"]


def test_class_name_after_new_or_arrow_is_not_a_declaration() -> None:
    src = (
        "<?php\n$a = $b->class; $c = new Foo(); $e = Foo::class; $d = $x?->function();\nclass K {}"
    )
    assert names(outline(src)) == ["K"]


def test_heredoc_nowdoc_and_html_between_php_blocks() -> None:
    src = (
        "<?php\n$a = <<<'X'\nclass Fake {}\nX;\n$b = <<<\"Y\"\n  function fake() {}\n  Y;\n"
        "class Real {}\n?>\n<p>class Html {}</p>\n<?php\nfunction after() {}\n"
    )
    assert names(outline(src)) == ["Real", "after"]


def test_comments_and_strings_hide_declarations() -> None:
    src = (
        "<?php\n// class A {}\n# class B {}\n/* class C {} */\n$s = 'class D {}';\n"
        '$t = "class E {} {$x["class"]}";\n#[Attr]\nclass F {}\n'
    )
    assert names(outline(src)) == ["F"]


def test_unfinished_code_still_gives_an_outline() -> None:
    src = "<?php\nclass A {\n    public function done() {}\n    public function typing(\n"
    (cls,) = outline(src)
    assert names(cls.children) == ["done", "typing"]
    assert cls.end == len(src)
    assert outline("") == []
    assert outline("<html>no php</html>") == []
    assert names(outline("<?php class")) == []
    assert names(outline("<?php class B { public function x() { if (1) { ")) == ["B"]


def test_function_without_a_name_yet_does_not_break_the_outline() -> None:
    text = "<?php\nclass A {\n    public function ok(): void {}\n    public function"
    for tail in ("", " ", " (", " {", " &", " (int $x) {}\n}\n"):
        (cls,) = outline(text + tail)
        assert [c.name for c in cls.children] == ["ok"], tail
    assert outline("<?php\nfunction") == []


def test_every_prefix_of_a_real_file_is_an_outline() -> None:
    """Typing: whatever prefix of the text is there, the answer is a list, never an error,
    and the offsets stay inside the text."""

    def check(nodes: Sequence[Node], n: int) -> None:
        for node in nodes:
            assert 0 <= node.start <= node.name_start <= node.name_end <= node.end <= n
            check(node.children, n)

    for end in range(0, len(CONTROLLER), 7):
        check(outline(CONTROLLER[:end]), end)


# -- speed and hostile input ----------------------------------------------------------------
def _timed(text: str) -> float:
    t0 = time.perf_counter()
    outline(text)
    return time.perf_counter() - t0


def test_speed_5000_lines() -> None:
    method = (
        "    #[Route('/x/{{id}}', name: 'x', methods: ['GET'])]\n"
        "    public function action{n}(Request $request, int $id): Response\n"
        "    {{\n"
        "        $data = ['a' => 1, 'b' => \"x {{$id}}\"];\n"
        "        return $this->render('x.html.twig', $data);\n"
        "    }}\n\n"
    )

    def build(count: int) -> str:
        return "<?php\nclass Big {\n" + "".join(method.format(n=i) for i in range(count)) + "}\n"

    def best(text: str) -> float:
        times = []
        for _ in range(3):
            t0 = time.perf_counter()
            outline(text)
            times.append(time.perf_counter() - t0)
        return min(times)

    small, large = build(180), build(720)
    assert large.count("\n") > 5000
    (cls,) = outline(large)
    assert len(cls.children) == 720
    # linear: four times the text takes about four times as long (generous bound, no clock limit
    # near the real time); and 5000 lines are far below a second even on a slow machine
    assert best(large) < best(small) * 12 + 0.02
    assert best(large) < 1.0


HOSTILE = {
    "open brackets": "<?php " + "(" * 200_000,
    "open braces": "<?php " + "{" * 200_000,
    "open blocks of classes": "<?php " + "class A { function f() { " * 20_000,
    "nested interpolation": "<?php " + "\"{$a['" * 20_000,
    "quotes": "<?php " + "'\"`" * 100_000,
    "unclosed comments": "<?php " + "/* " * 100_000,
    "unclosed heredocs": "<?php " + "<<<A\n" * 50_000,
    "heredocs and closers": "<?php " + "<<<A\nx\nA;\n" * 30_000,
    "many tags": "<?php " + "?><?php " * 50_000,
    "short tags": "<? " * 100_000,
    "attributes": "<?php " + "#[A(" * 50_000,
    "modifiers": "<?php class A { " + "public static readonly " * 50_000,
    "dollars": "<?php class A { public $" + "$" * 200_000,
    "namespaces": "<?php " + "namespace A { " * 20_000,
    "namespace statements": "<?php " + "namespace A; " * 50_000,
    "long type": "<?php class A { public " + "A|" * 100_000 + "$x; }",
    "long line": "<?php " + "a " * 300_000,
    "whitespace": "<?php class A { " + " " * 500_000,
    "qualified names": "<?php class A { public " + "\\a" * 100_000 + " $x; }",
    "closures": "<?php " + "function(" * 50_000,
    "anonymous classes": "<?php " + "new class { " * 50_000,
    "parameters": "<?php function f(" + "#[A] public ?int $a = [1, 2], " * 20_000,
}


@pytest.mark.parametrize("name", sorted(HOSTILE))
def test_hostile_input_is_linear(name: str) -> None:
    text = HOSTILE[name]
    elapsed = _timed(text)
    assert elapsed < 2.0, (name, elapsed)


def test_random_token_soup_never_raises_or_hangs() -> None:
    rng = random.Random(7)
    pieces = [
        "class", "interface", "enum", "trait", "function", "const", "namespace", "use", "case",
        "public", "private(set)", "static", "readonly", "abstract", "new", "fn", "A", "$x",
        "{", "}", "(", ")", "[", "]", "#[", ";", ",", "=", "=>", ":", "?", "&", "...", "'", '"',
        "<<<E\n", "E\n", "/*", "*/", "//", "?>", "<?php", "\n", " ", "\\", "->", "::", "1", "{$",
    ]  # fmt: skip
    t0 = time.perf_counter()
    for _ in range(600):
        text = "<?php " + " ".join(rng.choice(pieces) for _ in range(rng.randint(1, 80)))
        outline(text)
    assert time.perf_counter() - t0 < 5.0


# -- review fixes ---------------------------------------------------------------------------------
def test_dnf_types_do_not_end_the_parameter_list() -> None:
    src = """<?php class D {
    public (A&B)|null $prop = null;
    public function m((A&B)|null $x, int $y): (C&D)|null { return null; }
    public function next(): void {}
}
function top((A&B)|string $a, $b = 1) {}
function after() {}
"""
    cls, top, after = outline(src)
    assert [(c.kind, label(c)) for c in cls.children] == [
        ("property", "prop: (A&B)|null"),
        ("method", "m(x: (A&B)|null, y: int): (C&D)|null"),
        ("method", "next(): void"),
    ]
    assert (label(top), after.name) == ("top(a: (A&B)|string, b)", "after")


def test_anonymous_classes_with_modifiers_and_attributes_do_not_leak() -> None:
    src = """<?php
$a = new readonly class(1) { public function leak1() {} };
$b = new #[A] class extends Base { public function leak2() {} };
$c = new class { const X = 1; };
$d = new #[A, B(1)] readonly class implements I { public function leak3() {} };
function real() {}
class Named {}
"""
    assert names(outline(src)) == ["real", "Named"]


def test_a_function_without_a_name_does_not_take_the_next_modifier_as_its_name() -> None:
    src = """<?php class A {
    public function
    public function ok(): void {}
    private function
    private int $x = 1;
}"""
    (cls,) = outline(src)
    assert [(c.kind, c.name) for c in cls.children] == [("method", "ok"), ("property", "x")]


def test_an_unclosed_closure_header_does_not_hide_what_follows() -> None:
    for head in ("$f = function (", "$f = function ($a, ", "$g = fn(", "$h = function () use ("):
        src = f"<?php\n{head}\nclass A {{ public function m() {{}} }}\nfunction after() {{}}\n"
        found = outline(src)
        assert names(found) == ["A", "after"], head
        assert names(found[0].children) == ["m"], head


def test_the_budget_is_checked_while_tokenizing() -> None:
    class Stop(Exception):
        pass

    calls = 0

    def check() -> None:
        nonlocal calls
        calls += 1
        if calls == 3:
            raise Stop

    text = "<?php\n" + "$a = [1, 2, 3];\n" * 50_000
    with pytest.raises(Stop):
        outline(text, check)
    assert calls == 3


def test_many_different_heredoc_ids_are_linear() -> None:
    text = (
        "<?php\n" + "".join(f"$a = <<<ID{n}\nx\nID{n};\n" for n in range(20_000)) + "class Z {}\n"
    )
    assert _timed(text) < 3.0
    assert names(outline(text)) == ["Z"]
