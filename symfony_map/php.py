"""A light reading of PHP source: namespace, classes, attributes (``#[…]``) and what they are
on. Enough for Symfony's and Doctrine's attributes; not a PHP parser (heredocs that contain
``#[`` and attributes built by constants are beyond it).

Pure: text in, values out."""

from __future__ import annotations

import re
from bisect import bisect_left
from collections.abc import Iterator
from dataclasses import dataclass, field
from functools import lru_cache

_NAMESPACE = re.compile(r"^[ \t]*namespace[ \t]+([\w\\]+)[ \t]*[;{]", re.MULTILINE)
_USE = re.compile(r"^[ \t]*use[ \t]+([\w\\]+)(?:[ \t]+as[ \t]+(\w+))?[ \t]*;", re.MULTILINE)
_CLASS = re.compile(
    r"(?:(?:abstract|final|readonly)\s+)*(class|interface|trait|enum)\s+(\w+)", re.ASCII
)
_FUNCTION = re.compile(
    r"(?:(?:public|protected|private|static|final|abstract)\s+)*function\s+&?(\w+)"
)
_PROPERTY = re.compile(
    r"(?:(?:public|protected|private|static|readonly|var)\s+)+(\??[\w\\|&]+\s+)?\$(\w+)"
)
MAX_GROUPS = 16  # attribute groups followed to find what they are on
_NAME = re.compile(r"\\?([\w\\]+)")
_KEY = re.compile(r"(\w+)[ \t\r\n]*:(?!:)")


@dataclass(frozen=True, slots=True)
class Target:
    """What an attribute is written on."""

    kind: str  # "class" | "method" | "property" | ""
    name: str = ""
    type: str = ""  # a property's declared type ("?User", "int", "")


@dataclass(frozen=True, slots=True)
class Attribute:
    name: str  # as written, without a leading "\": "Route", "ORM\\Column"
    args: tuple[str, ...] = ()  # positional arguments, raw PHP
    named: dict[str, str] = field(default_factory=dict)  # name → raw PHP
    offset: int = 0  # of the "#["
    target: Target = Target("")

    @property
    def short(self) -> str:
        return self.name.rsplit("\\", 1)[-1]

    def get(self, name: str, position: int | None = None) -> str | None:
        """The raw value of the argument ``name`` (or the positional one at ``position``)."""
        if name in self.named:
            return self.named[name]
        if position is not None and position < len(self.args):
            return self.args[position]
        return None


def namespace_of(text: str) -> str:
    m = _NAMESPACE.search(text)
    return m.group(1) if m else ""


def uses_of(text: str) -> dict[str, str]:
    """``use`` imports: alias (or last name part) → full name."""
    return {m.group(2) or m.group(1).rsplit("\\", 1)[-1]: m.group(1) for m in _USE.finditer(text)}


@lru_cache(maxsize=8)
def _newlines(text: str) -> tuple[int, ...]:
    return tuple(i for i, ch in enumerate(text) if ch == "\n")


def line_of(text: str, offset: int) -> int:
    """0-based line of ``offset`` (a table per text: many lookups stay cheap)."""
    return bisect_left(_newlines(text), offset)


def string_end(text: str, i: int) -> int:
    """Index after the string that opens at ``text[i]`` (a quote); -1 when it is not closed
    (one pass: the text after an unclosed quote is not searched again)."""
    quote = text[i]
    j, n = i + 1, len(text)
    while j < n:
        c = text[j]
        if c == "\\":
            j += 2
        elif c == quote:
            return j + 1
        else:
            j += 1
    return -1


@lru_cache(maxsize=8)
def _last_comment_end(text: str) -> int:
    return text.rfind("*/")


def _line_end(text: str, pos: int) -> int:
    """Index of the newline that ends the line of ``pos`` (the text's end when none)."""
    nl = _newlines(text)
    k = bisect_left(nl, pos)
    return nl[k] if k < len(nl) else len(text)


def skip(text: str, pos: int) -> int:
    """``pos`` moved past whitespace and comments (``//``, ``#`` that is not ``#[``, ``/* */``);
    an unclosed ``/*`` runs to the end. Linear: no pattern, line ends and the last ``*/`` are
    looked up in tables."""
    n = len(text)
    while pos < n:
        c = text[pos]
        if c in " \t\r\n":
            pos += 1
        elif text.startswith("//", pos) or (c == "#" and not text.startswith("#[", pos)):
            pos = _line_end(text, pos)
        elif text.startswith("/*", pos):
            if _last_comment_end(text) < pos + 2:
                return n
            pos = text.find("*/", pos + 2) + 2
        else:
            break
    return pos


def _closing(text: str, start: int, open_ch: str, close_ch: str) -> int:
    """Index of the bracket closing the one at ``start`` (-1: unbalanced); strings skipped."""
    depth = 0
    i = start
    while i < len(text):
        ch = text[i]
        if ch in "'\"":
            end = string_end(text, i)
            if end < 0:
                return -1
            i = end
            continue
        if ch == open_ch:
            depth += 1
        elif ch == close_ch:
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return -1


def split_top(text: str, sep: str = ",") -> list[str]:
    """``text`` split at the ``sep`` outside brackets and strings."""
    parts: list[str] = []
    depth = 0
    start = i = 0
    while i < len(text):
        ch = text[i]
        if ch in "'\"":
            end = string_end(text, i)
            if end < 0:
                break  # the rest is one unclosed string
            i = end
            continue
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
        elif ch == sep and depth == 0:
            parts.append(text[start:i])
            start = i + 1
        i += 1
    parts.append(text[start:])
    return [p.strip() for p in parts if p.strip()]


def _arguments(text: str) -> tuple[tuple[str, ...], dict[str, str]]:
    args: list[str] = []
    named: dict[str, str] = {}
    for part in split_top(text):
        m = _KEY.match(part)
        if m:
            named[m.group(1)] = part[m.end() :].strip()
        else:
            args.append(part)
    return tuple(args), named


def _target(text: str, pos: int) -> Target:
    for _ in range(MAX_GROUPS):
        pos = skip(text, pos)
        if text.startswith("#[", pos):  # another attribute group on the same thing
            end = _closing(text, pos + 1, "[", "]")
            if end < 0:
                return Target("")
            pos = end + 1
            continue
        break
    else:
        return Target("")  # more attribute groups than anyone writes on one thing
    if m := _CLASS.match(text, pos):
        return Target("class", m.group(2))
    if m := _FUNCTION.match(text, pos):
        return Target("method", m.group(1))
    if m := _PROPERTY.match(text, pos):
        return Target("property", m.group(2), (m.group(1) or "").strip())
    return Target("")


def attributes(text: str) -> Iterator[Attribute]:
    """Every attribute of ``text`` in source order, with what it is on."""
    pos = 0
    while True:
        start = text.find("#[", pos)
        if start < 0:
            return
        end = _closing(text, start + 1, "[", "]")
        if end < 0:
            return
        window = max(0, start - 400)
        before = text[text.rfind("\n", window, start) + 1 or window : start]
        if "//" in before or before.lstrip().startswith(("*", "/*", "#")):
            pos = start + 2  # commented out
            continue
        target = _target(text, end + 1)
        for part in split_top(text[start + 2 : end]):
            m = _NAME.match(part)
            if m is None:
                continue
            rest = part[m.end() :].strip()
            if rest and not (rest.startswith("(") and rest.endswith(")")):
                continue
            args, named = _arguments(rest[1:-1] if rest else "")
            yield Attribute(m.group(1), args, named, start, target)
        pos = end + 1


def classes(text: str) -> list[tuple[str, int]]:
    """``(name, offset)`` of the classes (interfaces, traits, enums) declared in ``text``."""
    return [
        (m.group(2), m.start())
        for m in re.finditer(r"^[ \t]*" + _CLASS.pattern, text, re.MULTILINE | re.ASCII)
    ]


# -- values ------------------------------------------------------------------------------------
def string(raw: str | None) -> str | None:
    """The text of a PHP string literal (None: not one)."""
    if raw is None:
        return None
    raw = raw.strip()
    if len(raw) < 2 or raw[0] not in "'\"" or string_end(raw, 0) != len(raw):
        return None
    body = raw[1:-1]
    if raw[0] == "'":  # single quotes: only \\ and \' are escapes
        return re.sub(r"\\([\\'])", r"\1", body)
    return re.sub(r'\\([\\"$])', r"\1", body)


def strings(raw: str | None) -> list[str]:
    """The strings of ``'a'`` or ``['a', 'b']``."""
    if raw is None:
        return []
    raw = raw.strip()
    if raw.startswith("[") and raw.endswith("]"):
        return [s for s in (string(p) for p in split_top(raw[1:-1])) if s is not None]
    one = string(raw)
    return [one] if one is not None else []


def class_name(raw: str | None) -> str | None:
    """``Foo::class`` / ``'App\\Entity\\Foo'`` → the name as written."""
    if raw is None:
        return None
    raw = raw.strip()
    if raw.endswith("::class"):
        return raw[: -len("::class")].lstrip("\\")
    text = string(raw)
    return text.lstrip("\\") if text else None


def boolean(raw: str | None) -> bool:
    return raw is not None and raw.strip().lower() == "true"


@lru_cache(maxsize=8)
def function_starts(text: str) -> list[tuple[int, str]]:
    """``(offset, name)`` of every ``function name(`` in source order (one scan per text)."""
    return [(m.start(), m.group(1)) for m in re.finditer(r"\bfunction\s+&?(\w+)\s*\(", text)]


@lru_cache(maxsize=8)
def _functions(text: str) -> dict[str, int]:
    out: dict[str, int] = {}
    for m in re.finditer(r"\bfunction\s+&?(\w+)\s*\(", text):
        out.setdefault(m.group(1), m.start())
    return out


def method_line(text: str, method: str) -> int | None:
    """0-based line where ``function method(`` is first declared (one scan per text)."""
    at = _functions(text).get(method)
    return line_of(text, at) if at is not None else None
