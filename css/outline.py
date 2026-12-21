"""The outline of a CSS, SCSS or Less file without a language server.

What the Outline pane shows: the rules (a selector is a ``class`` entry, nested rules below
it), ``@media`` / ``@supports`` / ``@container`` / ``@layer`` groups (``module``),
``@keyframes`` and ``@font-face`` (``class``), SCSS ``@mixin`` (``method``) and ``@function``
(``function``) with their parameters as the detail, ``%placeholder`` rules, Less mixins
(``.name(@a) { }``, ``method``), and variables: ``$name`` (SCSS), ``@name`` (Less) and custom
properties ``--name`` (``variable``), inside the rule that declares them.

Blocks that only group code (``@if``, ``@each``, ``@include x { }``, ``@at-root``, nested
properties) show nothing themselves; what is inside them is listed in their place. A language
server's own outline (the ``css`` server answers symbols) comes first; this one is the
fallback, and it works before the server is installed.

Built on :mod:`css.scan`, so it is linear in the text and never raises on broken code. Offsets
are **character** offsets. Nothing here imports the editor; ``features.py`` turns :class:`Node`
into ``api.OutlineItem``.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field

from . import scan

__all__ = ["MAX_ITEMS", "Node", "outline"]

MAX_ITEMS = 20_000
NAME_MAX = 80  # characters of a header shown as a name
DETAIL_MAX = 60  # characters of a parameter list shown as the detail

_GROUPS = frozenset(
    {"media", "supports", "container", "layer", "scope", "document", "starting-style"}
)
_CLASSY = frozenset(
    {"font-face", "page", "property", "counter-style", "font-feature-values", "view-transition"}
)
_KEYFRAMES = re.compile(r"(?:-\w+-)?keyframes\Z")
_CALLABLE = re.compile(r"@(mixin|function)\s+([\w-]+)\s*(\([^)]*\)?)?")
_LESS_MIXIN = re.compile(r"([.#][\w-]+)\s*(\([^)]*\)?)")


@dataclass(slots=True)
class Node:
    """One outline entry; the pack turns it into ``api.OutlineItem``."""

    name: str
    kind: str
    start: int
    end: int
    name_start: int
    name_end: int
    detail: str = ""
    children: list[Node] = field(default_factory=list)


def _squash(text: str, limit: int) -> str:
    one = " ".join(text.split())
    return one if len(one) <= limit else one[: limit - 1] + "…"


def _node_of(b: scan.Block) -> Node | None:
    """The entry of a block, or None when it only groups what is inside."""
    head = b.original
    if b.kind == "rule":
        less = _LESS_MIXIN.match(head)
        if less is not None and less.end() == len(head.rstrip()):
            args = _squash(less.group(2), DETAIL_MAX)
            return Node(
                less.group(1),
                "method",
                b.head_start,
                b.end,
                b.head_start,
                b.head_start + len(less.group(1)),
                args,
            )
        return Node(_squash(head, NAME_MAX), "class", b.head_start, b.end, b.head_start, b.head_end)
    if b.kind != "at":
        return None
    name = b.at_name
    if name in ("mixin", "function"):
        m = _CALLABLE.match(head)
        if m is None:
            return None
        a = b.head_start + m.start(2)
        return Node(
            m.group(2),
            "method" if name == "mixin" else "function",
            b.head_start,
            b.end,
            a,
            a + len(m.group(2)),
            _squash(m.group(3) or "", DETAIL_MAX),
        )
    if name in _GROUPS:
        kind = "module"
    elif _KEYFRAMES.match(name) or name in _CLASSY:
        kind = "class"
    else:
        return None
    return Node(_squash(head, NAME_MAX), kind, b.head_start, b.end, b.head_start, b.head_end)


def outline(
    text: str, *, line_comments: bool = True, check: Callable[[], None] | None = None
) -> list[Node]:
    """The outline of a stylesheet (``line_comments`` False for plain CSS)."""
    sheet = scan.parse(text, line_comments=line_comments, check=check)
    count = 0

    def walk(items: list[scan.Block | scan.Decl]) -> list[Node]:
        nonlocal count
        out: list[Node] = []
        for it in items:
            if count >= MAX_ITEMS:
                break
            if isinstance(it, scan.Decl):
                count += 1
                out.append(Node(it.name, "variable", it.start, it.end, it.name_start, it.name_end))
                continue
            node = _node_of(it)
            if node is None:  # a grouping block: its content takes its place
                out.extend(walk(it.items))
                continue
            count += 1
            # the steps of @keyframes (``from``, ``50%``) are no rules worth listing
            node.children = [] if _KEYFRAMES.match(it.at_name) else walk(it.items)
            out.append(node)
        return out

    return walk(sheet.items)
