"""The lines of a Symfony YAML configuration file as ``(path of keys, value, line)``: the
block style configuration files are written in, with values left as they are written (a flow
``{a: b}`` / ``[a, b]`` is read by :func:`flow_map` / :func:`flow_list`). Not a YAML parser:
anchors, multi-line flow collections and multi-line strings are not followed.

Pure and linear: text in, values out."""

from __future__ import annotations

from dataclasses import dataclass

from . import php

MAX_LINES = 20_000
MAX_DEPTH = 30


@dataclass(frozen=True, slots=True)
class Entry:
    path: tuple[str, ...]  # ("services", "App\\Mailer", "arguments", "$dsn"); "-" for a list item
    value: str  # raw, without a comment; "" when a block follows
    line: int  # 0-based
    col: int  # of the key (of the value for a list item)


def strip_comment(line: str) -> str:
    """``line`` without a ``# comment`` (a ``#`` in quotes, or not after a space, is text)."""
    quote = ""
    for i, ch in enumerate(line):
        if quote:
            if ch == quote:
                quote = ""
        elif ch in "'\"":
            quote = ch
        elif ch == "#" and (i == 0 or line[i - 1] in " \t"):
            return line[:i]
    return line


def scalar(value: str) -> str:
    """The text of a plain or quoted scalar (``"App\\\\Foo"`` is ``App\\Foo``)."""
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1]:
        if value[0] == "'":
            return value[1:-1].replace("''", "'")
        if value[0] == '"':
            return value[1:-1].replace('\\"', '"').replace("\\\\", "\\")
    return value


def _split_key(text: str) -> tuple[str, str] | None:
    """``key: value`` of a line without its indentation (None: not a mapping entry)."""
    if text[:1] in ("'", '"'):
        end = text.find(text[0], 1)
        if end < 0 or text[end + 1 : end + 2] != ":":
            return None
        return scalar(text[: end + 1]), text[end + 2 :].strip()
    if text[:1] in ("{", "["):
        return None
    if text.endswith(":") and ": " not in text:
        return text[:-1].strip(), ""
    key, colon, value = text.partition(": ")
    return (key.strip(), value.strip()) if colon else None


def entries(text: str) -> list[Entry]:
    out: list[Entry] = []
    stack: list[tuple[int, str]] = []  # (indentation, key) of the open blocks
    literal = -1  # inside a "|" / ">" text: the indentation of its key
    for n, raw in enumerate(text.split("\n")[:MAX_LINES]):
        body = raw.strip()
        if not body or body.startswith("#"):
            continue
        indent = len(raw) - len(raw.lstrip())
        if literal >= 0:
            if indent > literal:
                continue
            literal = -1
        line = strip_comment(raw).strip()
        item = line == "-" or line.startswith("- ")
        # a list may sit at the indentation of its key ("arguments:" then "- x" below it)
        while stack and (
            stack[-1][0] > indent or (stack[-1][0] == indent and (not item or stack[-1][1] == "-"))
        ):
            stack.pop()
        if len(stack) >= MAX_DEPTH:
            continue
        parents = tuple(k for _, k in stack)
        if item:
            value = line[1:].strip()
            col = indent + len(line) - len(value)
            pair = _split_key(value) if value else None
            stack.append((indent, "-"))
            if pair is None:
                out.append(Entry((*parents, "-"), value, n, col))
                continue
            parents, indent = (*parents, "-"), col
        else:
            pair, col = _split_key(line), indent
            if pair is None:
                continue
        key, value = pair
        out.append(Entry((*parents, key), value, n, col))
        stack.append((indent, key))
        if value[:1] in ("|", ">"):
            literal = indent
    return out


def flow_list(value: str) -> list[str]:
    """The items of ``[a, 'b']``; one scalar is a list of itself; "" is empty."""
    value = value.strip()
    if value.startswith("["):
        return [scalar(p) for p in php.split_top(value[1:].removesuffix("]"))]
    return [scalar(value)] if value else []


def flow_map(value: str) -> dict[str, str]:
    """``{class: App\\X, public: true}`` as a dict, one level, values raw; {} when it is not
    a flow mapping."""
    value = value.strip()
    if not value.startswith("{"):
        return {}
    out: dict[str, str] = {}
    for part in php.split_top(value[1:].removesuffix("}")):
        pair = _split_key(part)
        if pair is not None:
            out[pair[0]] = pair[1]
    return out
