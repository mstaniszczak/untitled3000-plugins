"""A forgiving scanner for CSS, SCSS and Less: the block structure of a stylesheet.

One pass over the text, linear in its size and never raising: comments, strings and ``#{…}``
interpolations are blanked first (same length, same line breaks, so every offset is an offset
into the original text), then ``{``, ``}`` and ``;`` split what is left into

* :class:`Block` — a ``selector { … }`` rule, an at-rule block (``@media``, ``@mixin`` …) or a
  plain block (a nested property ``font: {``, a Less detached ruleset), with its children;
* :class:`Decl` — a variable or custom property declaration (``$gap: 1rem;``, ``@color: red;``,
  ``--space: 4px;``).

The outline (``outline.py``) and go to definition (``defs_styles.py``) both read this tree.
Broken code still gives a tree: an unclosed block runs to the end of the text, a stray ``}`` is
ignored. Blocks nested deeper than :data:`MAX_DEPTH` are balanced but not attached, so no
walk of the tree recurses deeper than that. Nothing here imports the editor.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field

__all__ = [
    "MAX_DEPTH",
    "MAX_RULES",
    "Block",
    "Decl",
    "Sheet",
    "clean",
    "parse",
    "rules",
]

MAX_DEPTH = 40  # nested blocks that are kept in the tree
MAX_RULES = 20_000  # selectors :func:`rules` lists
MAX_PARTS = 100  # comma separated selectors of one rule that are used
MAX_PARENTS = 40  # of a nested rule: (a long selector list times its children)
MAX_JOINED = 400  # characters of a nested selector that are kept
CHECK_EVERY = 2048  # steps between two calls of the ``check`` hook

# ``{0,n}`` limits keep an unclosed ``#{`` / ``@{`` from costing a scan to the line end each.
# ``url(`` takes the rest of the line when it has no ``)``, so it never rescans: an unquoted
# (data) URI of any length is one value, its ``//`` and ``;`` start no comment and end no
# declaration.
_LEXEMES = re.compile(
    r"""/\*.*?(?:\*/|\Z)                         # a block comment
      | (?P<line>//[^\n]*)                       # a line comment (SCSS, Less)
      | url\(\s*+(?!['"])[^)\n]*+\)?            # an unquoted url(//host/x;y) is a value
      | "(?:[^"\\\n]|\\.)*"? | '(?:[^'\\\n]|\\.)*'?   # strings
      | [\#@]\{[^{}\n]{0,500}\}                  # interpolation #{..} / Less @{..}: no rule
    """,
    re.S | re.X,
)
_PUNCT = re.compile(r"[{};()]")
_DECL = re.compile(r"\s*(\$[\w-]+|--[\w-]+|@[\w-]+)\s*:")


def _blank(m: re.Match[str]) -> str:
    return re.sub(r"[^\n]", " ", m.group(0))


def clean(text: str, *, line_comments: bool = True, keep_strings: bool = False) -> str:
    """Comments, strings and interpolations blanked (same length, same line breaks) so that
    braces, semicolons and commas inside them do not count. ``line_comments`` False for plain
    CSS, where ``//`` is not a comment. ``keep_strings`` blanks only the comments."""

    def repl(m: re.Match[str]) -> str:
        if m.group("line") is not None and not line_comments:
            return "//" + clean(m.group(0)[2:], line_comments=False, keep_strings=keep_strings)
        if keep_strings and not (m.group("line") is not None or m.group(0).startswith("/*")):
            return m.group(0)  # only comments are blanked
        return _blank(m)

    return _LEXEMES.sub(repl, text)


@dataclass(slots=True)
class Decl:
    """``$name: …;`` / ``@name: …;`` / ``--name: …;`` — ``name`` with its sigil, the name's
    range and the declaration's range (the ``;`` included)."""

    name: str
    name_start: int
    name_end: int
    start: int
    end: int


@dataclass(slots=True)
class Block:
    """A ``{ … }`` block. ``head`` is the text before the ``{`` (cleaned: strings and
    interpolations blank) at ``head_start``; ``original`` is the same range as written (strings
    and interpolations kept; it is what names and details show). ``kind`` is ``"rule"`` (a
    selector, also one that starts with an interpolation), ``"at"`` (``at_name`` is the word
    after the ``@``, lower case) or ``"plain"`` (an empty head, a nested property ``font:``).
    ``end`` is after the closing ``}`` (the end of the text when it is missing)."""

    head: str
    head_start: int
    kind: str
    at_name: str
    end: int = 0
    original: str = ""
    items: list[Block | Decl] = field(default_factory=list)

    @property
    def head_end(self) -> int:
        return self.head_start + len(self.original)


@dataclass(slots=True)
class Sheet:
    """The result of :func:`parse`: ``text`` is the cleaned text."""

    text: str
    items: list[Block | Decl]


def _new_block(cleaned: str, shown: str, seg: int, i: int) -> Block:
    raw = shown[seg:i]  # comments blanked, strings and interpolations as written
    original = raw.strip()
    start = seg + (len(raw) - len(raw.lstrip()))
    head = cleaned[start : start + len(original)]  # same length; strings / interpolations blank
    probe = head.strip()
    if not original or probe.endswith(":"):
        return Block(head, start, "plain", "", original=original)
    if not probe:  # an interpolation as the whole selector: ``#{$sel} {``
        return Block(head, start, "rule", "", original=original)
    if probe.startswith("@"):
        m = re.match(r"@([\w-]+)", probe)
        return Block(head, start, "at", m.group(1).lower() if m else "", original=original)
    return Block(head, start, "rule", "", original=original)


def _decl(cleaned: str, seg: int, end: int, stop: int) -> Decl | None:
    d = _DECL.match(cleaned, seg, end)
    if d is None:
        return None
    name = d.group(1)
    a = d.start(1)
    return Decl(name, a, a + len(name), a, stop)


def parse(
    text: str, *, line_comments: bool = True, check: Callable[[], None] | None = None
) -> Sheet:
    """The block tree of ``text``. ``check`` (called every few thousand steps) may raise to
    stop a parse that was cancelled or ran out of time."""
    cleaned = clean(text, line_comments=line_comments)
    shown = clean(text, line_comments=line_comments, keep_strings=True)
    top: list[Block | Decl] = []
    # the open blocks; ``None`` stands for one that is too deep to keep (kept only to balance)
    stack: list[Block | None] = []
    seg = 0
    depth = 0  # open parentheses in the current statement: a ``;`` inside (Less ``.m(@a; @b)``)
    # separates arguments, it ends nothing
    for steps, m in enumerate(_PUNCT.finditer(cleaned), 1):
        if check is not None and steps % CHECK_EVERY == 0:
            check()
        i, ch = m.start(), m.group()
        if ch == "(":
            depth += 1
            continue
        if ch == ")":
            depth = max(0, depth - 1)
            continue
        if ch == ";" and depth:
            continue
        depth = 0
        parent = stack[-1] if stack else None
        container = top if not stack else (parent.items if parent is not None else None)
        if ch == ";":
            d = _decl(cleaned, seg, i, i + 1)
            if d is not None and container is not None:
                container.append(d)
        elif ch == "{":
            block = _new_block(cleaned, shown, seg, i)
            block.end = len(cleaned)
            if container is not None and len(stack) < MAX_DEPTH:
                container.append(block)
                stack.append(block)
            else:
                stack.append(None)
        else:  # "}"
            d = _decl(cleaned, seg, i, i)  # the last declaration of a block needs no ``;``
            if d is not None and container is not None:
                container.append(d)
            if stack:
                closed = stack.pop()
                if closed is not None:
                    closed.end = i + 1
        seg = i + 1
    last = _decl(cleaned, seg, len(cleaned), len(cleaned))
    if last is not None and (not stack or stack[-1] is not None):
        (stack[-1].items if stack and stack[-1] is not None else top).append(last)
    return Sheet(cleaned, top)


def _split_selectors(sel: str) -> list[tuple[str, int]]:
    """Top-level comma-separated parts with their offsets in ``sel`` (at most
    :data:`MAX_PARTS`)."""
    parts: list[tuple[str, int]] = []
    depth = start = 0
    for i, ch in enumerate(sel):
        if ch in "([":
            depth += 1
        elif ch in ")]":
            depth = max(0, depth - 1)
        elif ch == "," and depth == 0:
            parts.append((sel[start:i], start))
            start = i + 1
            if len(parts) >= MAX_PARTS:
                return parts
    parts.append((sel[start:], start))
    return parts


def rules(
    text: str, *, line_comments: bool = True, check: Callable[[], None] | None = None
) -> list[tuple[str, int, int]]:
    """Every rule of a stylesheet: ``(full selector, start, end of the part in the text)``;
    nested selectors are joined with their parents (``&`` replaced). At most
    :data:`MAX_RULES` entries."""
    sheet = parse(text, line_comments=line_comments, check=check)
    out: list[tuple[str, int, int]] = []

    def walk(items: list[Block | Decl], parents: list[str]) -> None:
        for b in items:
            if len(out) >= MAX_RULES:
                return
            if not isinstance(b, Block):
                continue
            inner = parents
            if b.kind == "rule":
                full: list[str] = []
                for part, off in _split_selectors(b.head):
                    shown = b.original[off : off + len(part)]
                    p = shown.strip()
                    if not p:
                        continue
                    at = b.head_start + off + (len(shown) - len(shown.lstrip()))
                    for parent in parents[:MAX_PARENTS]:
                        joined = p.replace("&", parent) if "&" in p else f"{parent} {p}".strip()
                        if len(joined) > MAX_JOINED or len(out) >= MAX_RULES:
                            continue
                        full.append(joined)
                        out.append((joined, at, at + len(p)))
                inner = full or parents
            walk(b.items, inner)

    walk(sheet.items, [""])
    return out
