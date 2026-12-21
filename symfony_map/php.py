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

_NAMESPACE = re.compile(r"^\s*namespace\s+([\w\\]+)\s*[;{]", re.MULTILINE)
_USE = re.compile(r"^\s*use\s+([\w\\]+)(?:\s+as\s+(\w+))?\s*;", re.MULTILINE)
_CLASS = re.compile(
    r"(?:(?:abstract|final|readonly)\s+)*(class|interface|trait|enum)\s+(\w+)", re.ASCII
)
_FUNCTION = re.compile(
    r"(?:(?:public|protected|private|static|final|abstract)\s+)*function\s+&?(\w+)"
)
_PROPERTY = re.compile(
    r"(?:(?:public|protected|private|static|readonly|var)\s+)+(\??[\w\\|&]+\s+)?\$(\w+)"
)
_SKIP = re.compile(r"(?:\s+|//[^\n]*|#(?!\[)[^\n]*|/\*.*?\*/)+", re.DOTALL)
_STRING = re.compile(r"""'((?:[^'\\]|\\.)*)'|"((?:[^"\\]|\\.)*)\"""", re.DOTALL)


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


def _closing(text: str, start: int, open_ch: str, close_ch: str) -> int:
    """Index of the bracket closing the one at ``start`` (-1: unbalanced); strings skipped."""
    depth = 0
    i = start
    while i < len(text):
        ch = text[i]
        if ch in "'\"":
            m = _STRING.match(text, i)
            i = m.end() if m else i + 1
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
            m = _STRING.match(text, i)
            i = m.end() if m else i + 1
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
        m = re.match(r"(\w+)\s*:(?!:)\s*(.*)$", part, re.DOTALL)
        if m:
            named[m.group(1)] = m.group(2).strip()
        else:
            args.append(part)
    return tuple(args), named


def _target(text: str, pos: int) -> Target:
    while True:
        m = _SKIP.match(text, pos)
        if m:
            pos = m.end()
        if text.startswith("#[", pos):  # another attribute group on the same thing
            end = _closing(text, pos + 1, "[", "]")
            if end < 0:
                return Target("")
            pos = end + 1
            continue
        break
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
        before = text[text.rfind("\n", 0, start) + 1 : start]
        if "//" in before or before.lstrip().startswith(("*", "/*", "#")):
            pos = start + 2  # commented out
            continue
        target = _target(text, end + 1)
        for part in split_top(text[start + 2 : end]):
            m = re.match(r"\\?([\w\\]+)\s*(?:\((.*)\))?\s*$", part, re.DOTALL)
            if m:
                args, named = _arguments(m.group(2) or "")
                yield Attribute(m.group(1), args, named, start, target)
        pos = end + 1


def classes(text: str) -> list[tuple[str, int]]:
    """``(name, offset)`` of the classes (interfaces, traits, enums) declared in ``text``."""
    return [
        (m.group(2), m.start())
        for m in re.finditer(r"^\s*" + _CLASS.pattern, text, re.MULTILINE | re.ASCII)
    ]


# -- values ------------------------------------------------------------------------------------
def string(raw: str | None) -> str | None:
    """The text of a PHP string literal (None: not one)."""
    if raw is None:
        return None
    m = _STRING.fullmatch(raw.strip())
    if m is None:
        return None
    if m.group(1) is not None:  # single quotes: only \\ and \' are escapes
        return re.sub(r"\\([\\'])", r"\1", m.group(1))
    return re.sub(r'\\([\\"$])', r"\1", m.group(2))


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
