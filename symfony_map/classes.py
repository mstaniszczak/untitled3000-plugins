"""What the container needs to know of a PHP class: its parents, whether it can be a service,
its ``#[AsAlias]`` / ``#[AsDecorator]`` and the parameters Symfony may fill (the constructor's,
``#[Required]`` methods', a controller's actions).

Pure and linear: text in, values out; not a PHP parser."""

from __future__ import annotations

import re
from bisect import bisect_right
from dataclasses import dataclass

from . import php

#: strings and comments; an unclosed one runs to the end, so no text is scanned twice
_OPAQUE = re.compile(
    r"""'(?:[^'\\]|\\.?)*+(?:'|\Z)"""
    r"""|"(?:[^"\\]|\\.?)*+(?:"|\Z)"""
    r"|//[^\n]*|\#(?!\[)[^\n]*|/\*(?:[^*]|\*(?!/))*+(?:\*/|\Z)",
    re.S,
)
_NOT_NEWLINE = re.compile(r"[^\n]")
_CLASS = re.compile(
    r"^[ \t]*((?:(?:abstract|final|readonly)\s+)*)(class|interface|trait|enum)\s+(\w+)([^{;]*)\{",
    re.M | re.A,
)
_METHOD = re.compile(
    r"((?:\b(?:public|protected|private|static|final|abstract)\s+)*)\bfunction\s+&?(\w+)\s*\("
)
_ATTRIBUTE_NAME = re.compile(r"\\?([\w\\]+)")
_PARAMETER = re.compile(
    r"((?:(?:public|protected|private|readonly|final)(?:\(set\))?\s+)*)"
    r"([?\\\w|&()\s]*?)\s*&?\s*(\.\.\.)?\s*\$(\w+)\s*(=)?"
)
MAX_PARAMETERS = 200


@dataclass(frozen=True, slots=True)
class Parameter:
    name: str  # without the "$"
    type: str  # as written: "?Gateway", "string", ""
    attributes: tuple[php.Attribute, ...]
    begin: int  # offsets of the whole parameter in the file
    end: int
    name_at: int  # offset of the "$"
    default: str = ""  # raw PHP
    index: int = 0  # position in its method


@dataclass(frozen=True, slots=True)
class Method:
    name: str
    offset: int
    parameters: tuple[Parameter, ...]
    public: bool
    required: bool  # #[Required]


@dataclass(frozen=True, slots=True)
class ClassInfo:
    name: str
    fqcn: str
    kind: str  # class | interface | trait | enum
    abstract: bool
    offset: int
    end: int
    line: int
    parents: tuple[str, ...]  # full names of what it extends and implements
    interfaces: tuple[str, ...]  # full names after "implements" (an interface: "extends")
    attributes: tuple[php.Attribute, ...]  # the class's own
    namespace: str
    uses: dict[str, str]
    methods: tuple[Method, ...] = ()

    def has(self, *short: str) -> bool:
        return any(a.short in short for a in self.attributes)

    @property
    def is_controller(self) -> bool:
        return self.name.endswith("Controller") or self.has("AsController", "Route")

    def qualify(self, name: str) -> str:
        return qualify(name, self.namespace, self.uses)


def qualify(name: str, namespace: str, uses: dict[str, str]) -> str:
    """The full name of the class ``name`` as written in a file of ``namespace``."""
    name = name.strip()
    if name.startswith("\\"):
        return name[1:]
    head, _, rest = name.partition("\\")
    if head in uses:
        return f"{uses[head]}\\{rest}" if rest else uses[head]
    return f"{namespace}\\{name}" if namespace else name


def _blank(m: re.Match[str]) -> str:
    text = m.group()
    if text[0] in "'\"":  # the quotes stay: a string is still seen as one
        inner = _NOT_NEWLINE.sub(" ", text[1:-1])
        return text[0] + inner + text[-1] if len(text) > 1 else text
    return _NOT_NEWLINE.sub(" ", text)


def without_text(text: str) -> str:
    """``text`` with comments and the contents of strings blanked; offsets stay the same."""
    return _OPAQUE.sub(_blank, text)


def _comments_only(m: re.Match[str]) -> str:
    return m.group() if m.group()[0] in "'\"" else _NOT_NEWLINE.sub(" ", m.group())


_USE_GROUP = re.compile(r"^[ \t]*use[ \t]+([\w\\]+)\\\{([^}]*)\}", re.M)


def imports(text: str) -> dict[str, str]:
    """``use`` imports, also ``use App\\{A, B as C};``: alias -> full name."""
    out = php.uses_of(text)
    for m in _USE_GROUP.finditer(text):
        for part in m.group(2).split(","):
            words = part.split()
            if not words or words[0] in ("function", "const"):
                continue
            alias = words[2] if len(words) == 3 and words[1] == "as" else words[0]
            out[alias.rsplit("\\", 1)[-1]] = f"{m.group(1)}\\{words[0]}"
    return out


def _closing(code: str, start: int) -> int:
    """Index of the bracket that closes the one at ``start`` in blanked code (-1: none)."""
    depth = 0
    for m in _BRACKET.finditer(code, start):
        depth += 1 if m.group() in "([{" else -1
        if depth == 0:
            return m.start()
    return -1


_BRACKET = re.compile(r"[()\[\]{}]")
_BRACKET_OR_COMMA = re.compile(r"[()\[\]{},]")


def _spans(code: str, begin: int, end: int) -> list[tuple[int, int]]:
    """The parts between the commas of ``code[begin:end]`` that are outside brackets."""
    out, depth, start = [], 0, begin
    for m in _BRACKET_OR_COMMA.finditer(code, begin, end):
        ch = m.group()
        if ch == ",":
            if depth == 0:
                out.append((start, m.start()))
                start = m.end()
        else:
            depth += 1 if ch in "([{" else -1
    out.append((start, end))
    return out[:MAX_PARAMETERS]


def _attribute_group(text: str, code: str, begin: int, end: int) -> list[php.Attribute]:
    """The attributes of ``#[A, B(...)]`` between ``begin`` (after ``#[``) and ``end``."""
    out = []
    for a, b in _spans(code, begin, end):
        m = _ATTRIBUTE_NAME.match(text, a + len(code[a:b]) - len(code[a:b].lstrip()), b)
        if m is None:
            continue
        rest = text[m.end() : b].strip()
        args, named = php.arguments(rest[1:-1]) if rest.startswith("(") else ((), {})
        out.append(php.Attribute(m.group(1), args, named, a))
    return out


def _parameters(text: str, code: str, begin: int, end: int) -> tuple[Parameter, ...]:
    out: list[Parameter] = []
    for a, b in _spans(code, begin, end):
        at = a
        attributes: list[php.Attribute] = []
        while True:
            while at < b and code[at].isspace():
                at += 1
            if not code.startswith("#[", at):
                break
            close = _closing(code, at + 1)
            if close < 0 or close >= b:
                break
            attributes += _attribute_group(text, code, at + 2, close)
            at = close + 1
        dollar = code.find("$", at, b)
        if dollar < 0:
            continue
        m = _PARAMETER.match(code, at, b)
        if m is None:
            continue
        kind = "".join(m.group(2).split())
        default = text[m.end() : b].strip() if m.group(5) else ""
        out.append(
            Parameter(m.group(4), kind, tuple(attributes), at, b, m.start(4) - 1, default, len(out))
        )
    return tuple(out)


def _header(info: str) -> tuple[list[str], list[str]]:
    """``(extends, implements)`` as written, from what stands between a class's name and ``{``."""
    extends: list[str] = []
    implements: list[str] = []
    into: list[str] | None = None
    for word in info.replace(",", " ").split():
        if word == "extends":
            into = extends
        elif word == "implements":
            into = implements
        elif into is not None:
            into.append(word)
    return extends, implements


def classes_in(source: str, *, methods: bool = True) -> list[ClassInfo]:
    """The classes, interfaces, traits and enums of one PHP file."""
    text = _OPAQUE.sub(_comments_only, source)  # strings stay: attribute arguments are read
    code = without_text(source)
    heads = list(_CLASS.finditer(code))
    if not heads:
        return []
    namespace, uses = php.namespace_of(code), imports(code)
    on_class: dict[str, list[php.Attribute]] = {}
    required: set[str] = set()
    if "#[" in code:
        for attribute in php.attributes(text):
            if attribute.target.kind == "class":
                on_class.setdefault(attribute.target.name, []).append(attribute)
            elif attribute.short == "Required" and attribute.target.kind == "method":
                required.add(attribute.target.name)
    starts = [m.start(2) for m in heads]
    found: list[list[Method]] = [[] for _ in heads]
    if methods:
        done = 0  # no text is scanned twice: a "function" inside a parameter list is not one
        for m in _METHOD.finditer(code):
            k = bisect_right(starts, m.start()) - 1
            if k < 0 or m.start() < done:
                continue
            close = _closing(code, m.end() - 1)
            if close < 0:
                break  # still being typed: what follows cannot be told apart
            done = close
            modifiers = m.group(1).split()
            found[k].append(
                Method(
                    m.group(2),
                    m.start(2),
                    _parameters(text, code, m.end(), close),
                    not {"private", "protected", "static"}.intersection(modifiers),
                    m.group(2) in required,
                )
            )
    out = []
    for k, m in enumerate(heads):
        extends, implements = _header(m.group(4))
        interface = m.group(2) == "interface"
        full = [qualify(n, namespace, uses) for n in (*extends, *implements)]
        name = m.group(3)
        out.append(
            ClassInfo(
                name=name,
                fqcn=f"{namespace}\\{name}" if namespace else name,
                kind=m.group(2),
                abstract="abstract" in m.group(1).split(),
                offset=m.start(3),
                end=heads[k + 1].start() if k + 1 < len(heads) else len(source),
                line=php.line_of(source, m.start(3)),
                parents=tuple(full),
                interfaces=tuple(full if interface else full[len(extends) :]),
                attributes=tuple(on_class.get(name, ())),
                namespace=namespace,
                uses=uses,
                methods=tuple(found[k]),
            )
        )
    return out
