"""What is under the caret in a PHP or Twig line: a route name or a template name.

* a template — any quoted string ending in ``.twig`` (``render('blog/show.html.twig')``,
  ``{% extends 'base.html.twig' %}``, ``#[Template('x.html.twig')]``);
* a route — the first string argument of ``path()`` / ``url()`` (Twig, PHP),
  ``generateUrl()``, ``redirectToRoute()``, ``->generate()``, ``is_route``-like helpers are
  not guessed.

Pure: a line and a column in, a :class:`Ref` out."""

from __future__ import annotations

import re
from dataclasses import dataclass

WINDOW = 1000
_QUOTED = re.compile(r"""(['"])((?:(?!\1)[^\\\n]|\\.)*)(\1|$)""")
_ROUTE_CALL = re.compile(
    r"(?:\b(?:path|url|generateUrl|redirectToRoute|generate)|->\s*generate)\s*\(\s*$"
)
_NAME = re.compile(r"[\w.:\-]*")
_NAME_OR_PATH = re.compile(r"[\w@!./:\-]*")


@dataclass(frozen=True, slots=True)
class Ref:
    kind: str  # "route" | "template"
    name: str  # the whole string between the quotes
    begin: int  # column of the first character inside the quotes
    end: int  # column after the last one


def _strings_at(line: str, col: int) -> list[re.Match[str]]:
    """The quoted strings that contain column ``col``, innermost first (a Twig expression
    sits inside an HTML attribute's quotes: ``href="{{ path('home') }}"``)."""
    found: list[re.Match[str]] = []
    for i, ch in enumerate(line[: col + 1]):
        if ch in "'\"":
            m = _QUOTED.match(line, i)
            if m is not None and m.start(2) <= col <= m.end(2):
                found.append(m)
    return sorted(found, key=lambda m: m.end(2) - m.start(2))


def ref_at(line: str, col: int) -> Ref | None:
    """The reference whose string contains column ``col`` (only a window of the line around
    the caret is read)."""
    a = max(0, col - WINDOW)
    found = _ref_at(line[a : col + WINDOW], col - a)
    return None if found is None else Ref(found.kind, found.name, found.begin + a, found.end + a)


def _ref_at(line: str, col: int) -> Ref | None:
    """The reference whose string contains column ``col`` (the quotes' inner edges count)."""
    for m in _strings_at(line, col):
        text = m.group(2)
        if not m.group(3) or not _NAME_OR_PATH.fullmatch(text):
            continue
        if text.endswith(".twig"):
            return Ref("template", text, m.start(2), m.end(2))
        if _ROUTE_CALL.search(line[: m.start()]) and _NAME.fullmatch(text):
            return Ref("route", text, m.start(2), m.end(2))
    return None


def completion_at(line: str, col: int) -> Ref | None:
    """Like :func:`ref_at` (the same window)."""
    a = max(0, col - WINDOW)
    found = _completion_at(line[a : col + WINDOW], col - a)
    return None if found is None else Ref(found.kind, found.name, found.begin + a, found.end + a)


def _completion_at(line: str, col: int) -> Ref | None:
    """Like :func:`ref_at` for a string that is still being typed: a route name after a
    route call, a template name after ``render(`` / ``extends`` / ``include`` …"""
    for m in _strings_at(line, col):
        text = m.group(2)
        if not _NAME_OR_PATH.fullmatch(text):
            continue
        before = line[: m.start()]
        if _ROUTE_CALL.search(before):
            return Ref("route", text, m.start(2), m.end(2))
        if _template_context(before) or text.endswith(".twig"):
            return Ref("template", text, m.start(2), m.end(2))
    return None


_TEMPLATE_CALL = re.compile(
    r"(?:\b(?:render|renderView|renderBlock|renderForm|include|source|Template)\s*\(\s*"
    r"|\{%-?\s*(?:extends|include|embed|import|from|use)\s+)$"
)


def _template_context(before: str) -> bool:
    return _TEMPLATE_CALL.search(before) is not None
