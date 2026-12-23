"""PHP outline without a language server: a pure function, text in, items out.

What a JetBrains "Structure" view shows of a PHP file: namespaces, classes, interfaces,
traits and enums with their constants, properties (promoted constructor parameters
included), enum cases and methods, plus top-level functions and constants. Members carry
their visibility (no modifier = ``public``) and a detail the Outline pane appends to the
name:

* methods / functions: ``(request: Request, id: int): Response``
* properties: ``: ?Foo``, constants: ``: string = 'value'`` (long values cut), enum cases
  ``= 'value'``

The servers (intelephense, phpactor) report neither visibility nor signatures, and this
works before a server is installed or has indexed the project; the pack registers it with
``prefer=True``.

How: a small tokenizer (HTML outside ``<?php … ?>`` skipped; comments, strings, heredoc /
nowdoc and attributes ``#[…]`` handled) and a scan of declarations; function bodies are
skipped by bracket matching, so nothing inside a method shows up. PHP 8.4 syntax: promoted
constructor properties, enum cases, ``readonly``, asymmetric visibility
(``public private(set) int $x``), property hooks, anonymous classes (not listed). Broken
code (an unclosed brace while typing) still gives an outline: whatever was found so far,
ranges running to the end of the text. It never raises, and every loop consumes a token, so
hostile input cannot make it crawl: the cost is linear in the text.

Offsets are **character** offsets into the text. This module imports nothing from the
editor, so it also runs under plugin API 1.8; the pack turns :class:`Node` into
``api.OutlineItem`` (API 1.9) in ``main.py``.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

__all__ = ["VALUE_MAX", "Node", "outline"]

VALUE_MAX = 30  # characters of a constant's value shown in its detail
CHECK_EVERY = 4096  # tokens (and parser steps) between two calls of the ``check`` hook
MAX_DEPTH = 40  # nested ``{`` blocks / interpolations followed (deeper ones are skipped)

# token kinds
_ID, _VAR, _STR, _NUM, _OP = range(5)

_NAME = r"[A-Za-z_\u0080-\U0010ffff][\w\u0080-\U0010ffff]*"
_TOKEN = re.compile(
    rf"""
    (?P<ws>\s+)
  | (?P<lc>(?://|\#(?!\[))[^\r\n?]*(?:\?(?!>)[^\r\n?]*)*)
  | (?P<bc>/\*.*?(?:\*/|\Z))
  | (?P<close>\?>)
  | (?P<quote>['"`])
  | (?P<heredoc><<<[ \t]*(?P<hq>['"]?)(?P<hid>{_NAME})(?P=hq)[ \t]*\r?\n)
  | (?P<var>\${_NAME})
  | (?P<id>\\?{_NAME}(?:\\{_NAME})*)
  | (?P<num>\d[\w.]*)
  | (?P<attr>\#\[)
  | (?P<op>::|\?->|->|=>|\.\.\.|.)
    """,
    re.X | re.S,
)

_CLASS_KINDS = {"class": "class", "interface": "interface", "trait": "trait", "enum": "enum"}
_CLASS_MODIFIERS = {"abstract", "final", "readonly"}
_MEMBER_MODIFIERS = {
    "public",
    "protected",
    "private",
    "static",
    "readonly",
    "abstract",
    "final",
    "var",
}
_VISIBILITY = {"public": "public", "protected": "protected", "private": "private"}
_OPEN = {"(": ")", "[": "]", "{": "}", "#[": "]"}
_STATEMENT_START = ("", ";", "{", "}")
_DECLARATION_WORDS = frozenset(
    ("class", "interface", "trait", "enum", "namespace", "abstract", "final", "function")
)
_NOT_NAMES = _MEMBER_MODIFIERS | {"function", "const", "case", "use"}


class _Tok:
    __slots__ = ("end", "kind", "low", "start", "text")

    def __init__(self, kind: int, text: str, start: int, end: int) -> None:
        self.kind = kind
        self.text = text
        self.low = text.lower() if kind == _ID else text
        self.start = start
        self.end = end


@dataclass(slots=True)
class Node:
    """One outline entry (a plain mirror of ``api.OutlineItem``)."""

    name: str
    kind: str
    start: int
    end: int
    name_start: int
    name_end: int
    detail: str = ""
    visibility: str = ""
    children: list[Node] = field(default_factory=list)


def _string_end(src: str, i: int, quote: str, depth: int = 0) -> int:
    """End of a quoted string whose opening quote is at ``i - 1``. Double quotes and
    backticks interpolate: quotes inside ``{$…}`` do not end the string."""
    n = len(src)
    level = 0
    interpolates = quote != "'"
    while i < n:
        c = src[i]
        if c == "\\":
            i += 2
            continue
        if level == 0:
            if c == quote:
                return i + 1
            if interpolates and c == "{" and i + 1 < n and src[i + 1] == "$":
                level = 1
                i += 2
                continue
        elif c == "{":
            level += 1
        elif c == "}":
            level -= 1
        elif c in "\"'" and depth < MAX_DEPTH:  # a string inside the interpolation
            i = _string_end(src, i + 1, c, depth + 1)
            continue
        i += 1
    return n


def _tokens(src: str, check: Callable[[], None] | None = None) -> list[_Tok]:
    toks: list[_Tok] = []
    n = len(src)
    i = 0
    while i < n:
        j = src.find("<?", i)  # HTML until the next PHP tag
        if j < 0:
            break
        if src[j : j + 5].lower() == "<?php":
            i = j + 5
        elif src.startswith("<?=", j):
            i = j + 3
        else:
            i = j + 2
        i = _php_tokens(src, i, toks, check)
    return toks


_HEREDOC_LINE = re.compile(rf"^[ \t]*({_NAME})", re.M)


def _heredoc_end(src: str, ident: str, pos: int) -> int:
    """The end of the heredoc closing line (``ident`` alone at the start of a line, blanks
    before it allowed) searched from ``pos``; the end of the text when there is none. One
    pattern for every identifier, so nothing is compiled per heredoc and the scan is linear."""
    for m in _HEREDOC_LINE.finditer(src, pos):
        if m.group(1) == ident:
            return m.end()
    return len(src)


def _php_tokens(src: str, i: int, toks: list[_Tok], check: Callable[[], None] | None = None) -> int:
    """Tokens from ``i`` to the closing ``?>`` (or the end); returns where HTML resumes."""
    n = len(src)
    match = _TOKEN.match
    add = toks.append
    ticks = 0
    while i < n:
        ticks += 1
        if check is not None and ticks % CHECK_EVERY == 0:
            check()
        m = match(src, i)
        if m is None:  # pragma: no cover - the last alternative matches any character
            i += 1
            continue
        kind = m.lastgroup
        end = m.end()
        if kind == "ws" or kind == "lc" or kind == "bc":
            pass
        elif kind == "id":
            add(_Tok(_ID, m.group(), i, end))
        elif kind == "var":
            add(_Tok(_VAR, m.group(), i, end))
        elif kind == "close":
            add(_Tok(_OP, ";", i, end))  # ?> ends a statement
            return end
        elif kind == "quote":
            end = _string_end(src, end, src[i])
            add(_Tok(_STR, src[i:end], i, end))
        elif kind == "heredoc":
            end = _heredoc_end(src, m.group("hid"), end)
            add(_Tok(_STR, "<<<", i, end))
        elif kind == "num":
            add(_Tok(_NUM, m.group(), i, end))
        else:  # attr, op
            add(_Tok(_OP, m.group(), i, end))
        i = end
    return n


class _Parser:
    def __init__(self, src: str, check: Callable[[], None] | None = None) -> None:
        self.src = src
        self.check = check
        self.ticks = 0
        self.toks = _tokens(src, check)
        self.p = 0
        self.block_end = len(src)  # where the block the last scope() call ended

    # -- token helpers --------------------------------------------------------------------
    def tick(self) -> None:
        """Called once per declaration step: lets the caller stop a long parse."""
        self.ticks += 1
        if self.check is not None and self.ticks % CHECK_EVERY == 0:
            self.check()

    def peek(self, ahead: int = 0) -> _Tok | None:
        i = self.p + ahead
        return self.toks[i] if i < len(self.toks) else None

    @staticmethod
    def is_op(t: _Tok | None, text: str) -> bool:
        return t is not None and t.kind == _OP and t.text == text

    @staticmethod
    def word(t: _Tok | None) -> str:
        return t.low if t is not None and t.kind == _ID else ""

    def prev_text(self) -> str:
        return self.toks[self.p - 1].low if self.p > 0 else ""

    def skip_group(self) -> int:
        """At an opening bracket: skip past its match; returns the end offset."""
        closing: list[str] = []
        end = len(self.src)
        toks = self.toks
        while self.p < len(toks):
            t = toks[self.p]
            self.p += 1
            if t.kind == _OP:
                text = t.text
                if text in _OPEN:
                    closing.append(_OPEN[text])
                elif closing and text == closing[-1]:
                    closing.pop()
                    if not closing:
                        return t.end
                elif text == "}" and "}" in closing:  # unbalanced: resynchronise
                    while closing and closing[-1] != "}":
                        closing.pop()
                    closing.pop()
                    if not closing:
                        return t.end
        return end

    def skip_expression(self) -> tuple[int, int]:
        """Up to (not past) a ``,`` / ``;`` / closing bracket at depth 0: the text span."""
        first = self.peek()
        start = first.start if first is not None else len(self.src)
        end = start
        while (t := self.peek()) is not None:
            if t.kind == _OP and t.text in (",", ";", ")", "]", "}"):
                break
            if t.kind == _OP and t.text in _OPEN:
                end = self.skip_group()
                continue
            self.p += 1
            end = t.end
        return start, end

    def skip_statement(self) -> int:
        """Past the next ``;`` at depth 0, or past a ``{…}`` group that ends the statement
        (``use A, B { … }``); returns the end offset."""
        while (t := self.peek()) is not None:
            if t.kind == _OP and t.text in _OPEN:
                end = self.skip_group()
                if t.text == "{":
                    nxt = self.peek()
                    if self.is_op(nxt, ";") and nxt is not None:
                        self.p += 1
                        return nxt.end
                    if nxt is None or nxt.text != ",":
                        return end
                continue
            if t.kind == _OP and t.text == "}":
                return t.start  # the enclosing block ends: leave it to the caller
            self.p += 1
            if t.kind == _OP and t.text == ";":
                return t.end
        return len(self.src)

    def type_text(self, stop: set[str]) -> str:
        """Tokens of a type until one of ``stop`` (op texts) or a variable: ``?int``,
        ``int|null``, ``(A&B)|null``."""
        parts: list[str] = []
        depth = 0  # inside the parentheses of a DNF type: (A&B)|null
        while (t := self.peek()) is not None:
            if t.kind == _VAR:
                break
            if t.kind == _OP:
                if t.text == "(":
                    depth += 1
                elif t.text == ")" and depth:
                    depth -= 1
                elif depth == 0 and (t.text in stop or (t.text == "&" and self._by_ref_ahead())):
                    break
                elif depth and t.text in ("{", ";", "}"):
                    break  # broken: the parenthesis never closes
            parts.append(t.text)
            self.p += 1
        return "".join(parts)

    def _by_ref_ahead(self) -> bool:
        """``&`` followed by ``$x`` or ``...$x``: a by-reference parameter, not ``A&B``."""
        nxt = self.peek(1)
        return nxt is not None and (nxt.kind == _VAR or self.is_op(nxt, "..."))

    def skip_set_visibility(self) -> bool:
        """At ``private`` / ``protected`` / ``public`` followed by ``(set)``: skip all four
        tokens (PHP 8.4 asymmetric visibility)."""
        if (
            self.is_op(self.peek(1), "(")
            and self.word(self.peek(2)) == "set"
            and self.is_op(self.peek(3), ")")
        ):
            self.p += 4
            return True
        return False

    # -- declarations ---------------------------------------------------------------------
    def parse(self) -> list[Node]:
        return self.scope(0)

    def scope(self, depth: int) -> list[Node]:
        """Top level, namespace blocks and other blocks outside classes and functions. For
        a nested block (``depth > 0``) it returns after the closing ``}`` (its end offset
        is left in :attr:`block_end`)."""
        out: list[Node] = []
        namespace: Node | None = None  # the open ``namespace X;`` (no braces)
        start: int | None = None  # first attribute / modifier of the coming declaration

        def put(nodes: list[Node]) -> None:
            (namespace.children if namespace is not None else out).extend(nodes)

        while (t := self.peek()) is not None:
            self.tick()
            w = self.word(t)
            if t.kind == _OP and t.text == "}":
                self.p += 1
                if depth:
                    self.block_end = t.end
                    break
                start = None
                continue
            if t.kind == _OP and t.text == "{":
                self.p += 1
                if depth >= MAX_DEPTH:
                    self.p -= 1
                    self.skip_group()
                else:
                    put(self.scope(depth + 1))
                start = None
                continue
            if t.kind == _OP and t.text == "#[":
                start = t.start if start is None else start
                self.skip_group()
                continue
            if w in _CLASS_MODIFIERS:
                start = t.start if start is None else start
                self.p += 1
                continue
            if w == "class" and self._anonymous_class_ahead():
                self.anonymous_class()
                start = None
                continue
            if w in _CLASS_KINDS and self._class_ahead():
                put([self.class_like(t.start if start is None else start)])
                start = None
                continue
            if w == "function" and self._named_function_ahead():
                node, _ = self.function(t.start if start is None else start, "", in_class=False)
                put([node])
                start = None
                continue
            if w in ("function", "fn") and self.prev_text() not in ("::", "->", "?->"):
                self.closure()
                start = None
                continue
            if w == "const" and self.prev_text() not in ("::", "->"):
                put(self.constants(t.start if start is None else start, ""))
                start = None
                continue
            if w == "namespace" and self.prev_text() in _STATEMENT_START:
                nxt = self.peek(1)
                if nxt is not None and (nxt.kind == _ID or self.is_op(nxt, "{")):
                    node, braced = self.namespace(t.start, depth)
                    if namespace is not None:
                        namespace.end = max(namespace.name_end, t.start)
                    out.append(node)
                    namespace = None if braced else node
                    start = None
                    continue
            if w == "use" and self.prev_text() in _STATEMENT_START:
                self.p += 1
                self.skip_statement()
                start = None
                continue
            self.p += 1
            start = None
        if namespace is not None:
            namespace.end = max(namespace.end, len(self.src))
        return out

    def namespace(self, start: int, depth: int) -> tuple[Node, bool]:
        """``namespace A\\B;`` (the declarations after it belong to it: the caller adds
        them) or ``namespace A\\B { … }`` / ``namespace { … }``."""
        self.p += 1  # namespace
        name = self.peek()
        node = Node("", "namespace", start, start, start, start)
        if name is not None and name.kind == _ID:
            self.p += 1
            node.name = name.text.lstrip("\\")
            node.name_start, node.name_end, node.end = name.start, name.end, name.end
        nxt = self.peek()
        braced = False
        if self.is_op(nxt, "{") and nxt is not None:
            braced = True
            self.p += 1
            if not node.name:  # ``namespace { … }``: the global namespace has no entry
                node.name = "\\"
                node.name_start = node.name_end = nxt.start
            if depth >= MAX_DEPTH:
                self.p -= 1
                node.end = self.skip_group()
            else:
                node.children = self.scope(depth + 1)
                node.end = self.block_end
        elif self.is_op(nxt, ";") and nxt is not None:
            self.p += 1
            node.end = nxt.end
        if not node.name:
            node.name = "namespace"
        return node, braced

    def _class_ahead(self) -> bool:
        if self.prev_text() in ("::", "->", "?->", "new", "$"):
            return False
        name = self.peek(1)
        if name is None or name.kind != _ID:
            return False
        after = self.peek(2)
        if self.word(self.peek()) == "enum":  # also a plain identifier: enum(…)
            return after is not None and (
                self.is_op(after, "{") or self.is_op(after, ":") or self.word(after) == "implements"
            )
        return True

    def _anonymous_class_ahead(self) -> bool:
        """``class`` with no name: ``new class {``, ``new readonly class(…)``,
        ``new #[A] class extends B``."""
        if self.prev_text() in ("::", "->", "?->", "$"):
            return False
        nxt = self.peek(1)
        return nxt is not None and (
            self.is_op(nxt, "(")
            or self.is_op(nxt, "{")
            or self.word(nxt) in ("extends", "implements")
        )

    def _named_function_ahead(self) -> bool:
        if self.prev_text() in ("::", "->", "?->"):
            return False
        i = 1
        if self.is_op(self.peek(i), "&"):
            i += 1
        name = self.peek(i)
        return name is not None and name.kind == _ID and self.is_op(self.peek(i + 1), "(")

    def anonymous_class(self) -> None:
        """``new class(args) extends X implements Y { … }``: not listed, and its members
        must not leak into the scope around it."""
        self.p += 1  # class
        while (t := self.peek()) is not None and not (t.kind == _OP and t.text in ("{", ";")):
            if t.kind == _OP and t.text in ("(", "["):
                self.skip_group()
            elif t.kind == _OP and t.text in (")", "]", "}", ","):
                return
            else:
                self.p += 1
        if self.is_op(self.peek(), "{"):
            self.skip_group()

    def skip_header(self) -> bool:
        """At the ``(`` of a signature: skip to its ``)``; True when it closed. Broken code
        (the parenthesis is never closed) stops at ``{``, ``;``, ``}`` or the keyword of
        a declaration, which are left for the caller, so what follows is not hidden."""
        depth = 0
        while (t := self.peek()) is not None:
            if t.kind == _OP:
                if t.text in ("(", "[", "#["):
                    depth += 1
                elif t.text in (")", "]"):
                    depth -= 1
                    self.p += 1
                    if depth <= 0:
                        return True
                    continue
                elif t.text in ("{", ";", "}"):
                    return False
            elif t.kind == _ID and t.low in _DECLARATION_WORDS and self.prev_text() != "::":
                return False
            self.p += 1
        return False

    def closure(self) -> None:
        """``function (…) use (…): T { … }`` / ``fn (…) => …``: skipped, so that what is in
        its body is not a declaration of the scope around it."""
        arrow = self.peek() is not None and self.word(self.peek()) == "fn"
        self.p += 1
        if self.is_op(self.peek(), "&"):
            self.p += 1
        if not self.is_op(self.peek(), "(") or not self.skip_header():
            return
        if self.word(self.peek()) == "use" and self.is_op(self.peek(1), "("):
            self.p += 1
            if not self.skip_header():
                return
        if arrow:
            return  # the expression after ``=>`` is read as ordinary tokens
        while (t := self.peek()) is not None and not (
            t.kind == _OP and t.text in ("{", ";", ")", ",", "]", "}")
        ):
            if t.kind == _ID and t.low in _DECLARATION_WORDS:
                return
            self.p += 1
        if self.is_op(self.peek(), "{"):
            self.skip_group()

    def class_like(self, start: int) -> Node:
        kw = self.peek()
        assert kw is not None
        kind = _CLASS_KINDS[kw.low]
        self.p += 1
        name = self.peek()
        assert name is not None  # _class_ahead saw it
        self.p += 1
        node = Node(name.text, kind, start, name.end, name.start, name.end)
        while (t := self.peek()) is not None and not (t.kind == _OP and t.text in ("{", ";", "}")):
            self.p += 1
            node.end = t.end
        t = self.peek()
        if self.is_op(t, "{"):
            self.p += 1
            node.children, node.end = self.class_body(kind)
        elif self.is_op(t, ";") and t is not None:
            self.p += 1
            node.end = t.end
        return node

    def class_body(self, kind: str) -> tuple[list[Node], int]:
        out: list[Node] = []
        mods: list[str] = []
        start: int | None = None

        def reset() -> None:
            nonlocal start
            mods.clear()
            start = None

        while (t := self.peek()) is not None:
            self.tick()
            w = self.word(t)
            if t.kind == _OP and t.text == "}":
                self.p += 1
                return out, t.end
            if t.kind == _OP and t.text == "#[":
                start = t.start if start is None else start
                self.skip_group()
                continue
            if w in _MEMBER_MODIFIERS:
                start = t.start if start is None else start
                if w in _VISIBILITY and self.skip_set_visibility():
                    continue  # ``private(set)`` says nothing of who may read it
                mods.append(w)
                self.p += 1
                continue
            begin = t.start if start is None else start
            visibility = next((_VISIBILITY[m] for m in mods if m in _VISIBILITY), "public")
            if w == "use":
                self.p += 1
                self.skip_statement()
            elif w == "case" and kind == "enum":
                out.append(self.enum_case(begin))
            elif w == "const":
                out += self.constants(begin, visibility)
            elif w == "function":
                node, promoted = self.function(begin, visibility, in_class=True)
                out += promoted
                out.append(node)
            elif t.kind == _VAR or t.kind == _ID or (t.kind == _OP and t.text in ("?", "(")):
                out += self.properties(begin, visibility)
            elif t.kind == _OP and t.text == "{":
                self.skip_group()
            else:
                self.p += 1
            reset()
        return out, len(self.src)

    def enum_case(self, start: int) -> Node:
        self.p += 1  # case
        name = self.peek()
        if name is None or name.kind != _ID:
            return Node("", "enum_member", start, start, start, start)
        self.p += 1
        node = Node(name.text, "enum_member", start, name.end, name.start, name.end)
        if self.is_op(self.peek(), "="):
            self.p += 1
            a, b = self.skip_expression()
            node.detail = " = " + self._value(a, b)
            node.end = b
        node.end = self._end_statement(node.end)
        return node

    def constants(self, start: int, visibility: str) -> list[Node]:
        """``const [type] A = 1, B = 2;`` (typed class constants: PHP 8.3)."""
        self.p += 1  # const
        out: list[Node] = []
        while True:
            before: list[_Tok] = []
            while (t := self.peek()) is not None and not (
                t.kind == _OP and t.text in ("=", ";", ",", "}")
            ):
                before.append(t)
                self.p += 1
            if not before:
                break
            name = before[-1]
            ctype = "".join(x.text for x in before[:-1])
            node = Node(
                name.text,
                "constant",
                start,
                name.end,
                name.start,
                name.end,
                visibility=visibility,
            )
            detail = f": {ctype}" if ctype else ""
            if self.is_op(self.peek(), "="):
                self.p += 1
                a, b = self.skip_expression()
                detail += " = " + self._value(a, b)
                node.end = b
            node.detail = detail
            out.append(node)
            if self.is_op(self.peek(), ","):
                self.p += 1
                nxt = self.peek()
                start = nxt.start if nxt is not None else node.end
                continue
            break
        end = self._end_statement(out[-1].end if out else start)
        if out:
            out[-1].end = end
        return out

    def properties(self, start: int, visibility: str) -> list[Node]:
        """``[type] $a [= 1], $b;`` or one with property hooks ``$a { get => …; }``."""
        ptype = self.type_text({";", "=", ",", "{", "}"})
        out: list[Node] = []
        while (t := self.peek()) is not None and t.kind == _VAR:
            self.p += 1
            node = Node(
                t.text[1:],
                "property",
                start,
                t.end,
                t.start,
                t.end,
                f": {ptype}" if ptype else "",
                visibility,
            )
            out.append(node)
            if self.is_op(self.peek(), "="):
                self.p += 1
                _, node.end = self.skip_expression()
            if self.is_op(self.peek(), "{"):  # property hooks
                node.end = self.skip_group()
                return out
            if self.is_op(self.peek(), ","):
                self.p += 1
                nxt = self.peek()
                start = nxt.start if nxt is not None else node.end
                continue
            break
        if out:
            out[-1].end = self._end_statement(out[-1].end)
        elif self.peek() is not None and not self.is_op(self.peek(), "}"):
            self.p += 1  # not a property after all: never stall
        return out

    def function(self, start: int, visibility: str, *, in_class: bool) -> tuple[Node, list[Node]]:
        """``function [&]name(params)[: type] {…}`` or ``…;`` (abstract / interface).
        Returns the node and the properties its parameters promote (``__construct``)."""
        self.p += 1  # function
        if self.is_op(self.peek(), "&"):
            self.p += 1
        name = self.peek()
        if (
            name is None
            or name.kind != _ID
            or (name.low in _NOT_NAMES and not self.is_op(self.peek(1), "("))
        ):
            # ``function`` with no name yet (being typed): nothing to list; the name is
            # empty, so the outline leaves it out; the next member is not its name
            if self.is_op(self.peek(), "(") and self.skip_header() and self.is_op(self.peek(), "{"):
                self.skip_group()
            return Node("", "function", start, start, start, start), []
        self.p += 1
        kind = "method" if in_class else "function"
        if in_class and name.text.lower() == "__construct":
            kind = "constructor"
        node = Node(name.text, kind, start, name.end, name.start, name.end, visibility=visibility)
        params: list[str] = []
        promoted: list[Node] = []
        if self.is_op(self.peek(), "("):
            self.p += 1
            params, promoted, node.end = self.parameters(in_class)
        ret = ""
        if self.is_op(self.peek(), ":"):
            self.p += 1
            ret = self.type_text({"{", ";", "}"})
        node.detail = "(" + ", ".join(params) + ")" + (f": {ret}" if ret else "")
        t = self.peek()
        if self.is_op(t, "{"):
            node.end = self.skip_group()
        elif self.is_op(t, ";") and t is not None:
            self.p += 1
            node.end = t.end
        if kind != "constructor":
            promoted = []
        return node, promoted

    def parameters(self, in_class: bool) -> tuple[list[str], list[Node], int]:
        """After ``(``: the parameters up to the matching ``)``."""
        out: list[str] = []
        promoted: list[Node] = []
        end = len(self.src)
        while (t := self.peek()) is not None:
            if self.is_op(t, ")"):
                self.p += 1
                return out, promoted, t.end
            if t.kind == _OP and t.text in ("{", ";", "}"):
                return out, promoted, t.start  # broken signature: stop at the body
            begin = t.start
            visibility = ""
            while (t := self.peek()) is not None:
                if self.is_op(t, "#["):
                    self.skip_group()
                elif self.word(t) in _VISIBILITY and self.skip_set_visibility():
                    visibility = visibility or "public"
                elif self.word(t) in ("public", "protected", "private", "readonly"):
                    visibility = _VISIBILITY.get(self.word(t), visibility or "public")
                    self.p += 1
                else:
                    break
            ptype = self.type_text({",", ")", "=", "...", "{", ";", "}"})
            prefix = ""
            if self.is_op(self.peek(), "&"):
                self.p += 1
            if self.is_op(self.peek(), "..."):
                prefix = "..."
                self.p += 1
            var = self.peek()
            if var is not None and var.kind == _VAR:
                self.p += 1
                pname = var.text[1:]
                out.append(f"{prefix}{pname}: {ptype}" if ptype else prefix + pname)
                if visibility and in_class:
                    promoted.append(
                        Node(
                            pname,
                            "property",
                            begin,
                            var.end,
                            var.start,
                            var.end,
                            f": {ptype}" if ptype else "",
                            visibility,
                        )
                    )
            if self.is_op(self.peek(), "="):
                self.p += 1
                self.skip_expression()
            if self.is_op(self.peek(), "{"):  # property hooks of a promoted parameter
                hooks_end = self.skip_group()
                if promoted and visibility:
                    promoted[-1].end = hooks_end
            if self.is_op(self.peek(), ","):
                self.p += 1
            elif not self.is_op(self.peek(), ")") and self.peek() is not None:
                nxt = self.peek()
                if nxt is not None and nxt.kind == _OP and nxt.text in ("{", ";", "}"):
                    continue
                self.p += 1  # unexpected token: never stall
        return out, promoted, end

    def _end_statement(self, end: int) -> int:
        t = self.peek()
        if self.is_op(t, ";") and t is not None:
            self.p += 1
            return t.end
        return end

    def _value(self, a: int, b: int) -> str:
        text = " ".join(self.src[a:b].split())
        return text if len(text) <= VALUE_MAX else text[: VALUE_MAX - 1] + "…"


def _freeze(nodes: Sequence[Node]) -> list[Node]:
    """Drop what has no name, put the members in source order and make every range at
    least as long as its name."""
    out: list[Node] = []
    for n in nodes:
        if not n.name:
            continue
        n.end = max(n.end, n.name_end)
        n.children = _freeze(sorted(n.children, key=lambda c: c.start))
        out.append(n)
    return out


def outline(text: str, check: Callable[[], None] | None = None) -> list[Node]:
    """The outline of a PHP file (see the module docstring); ``[]`` for text it cannot
    read at all. ``check`` is called every few thousand tokens: it may raise to stop a
    parse that is no longer wanted (the exception propagates)."""
    try:
        return _freeze(_Parser(text, check).parse())
    except RecursionError:  # pragma: no cover - the depth limits keep it away
        return []
