"""Minimal edits: the changed line hunks between two texts, and positions mapped through them.

A formatter returns the whole file; replacing the whole buffer would move every caret to
the start, drop bookmarks and repaint everything. Instead :func:`line_hunks` finds the
changed runs of lines (``difflib`` on lines, after trimming the common head and tail), the
caller replaces only those (last first, so earlier offsets stay valid) and moves the
selections with :func:`map_offset`. Inside a changed hunk a position follows a character
diff of the hunk, so a caret on a line that only got re-spaced stays next to the same
character.

Offsets are character offsets (Python string indices), like ``untitled3000.api``. Line
breaks are ``\\n``, ``\\r\\n`` and ``\\r`` (what the editor's text widget counts as lines).
Pure functions, no editor objects.
"""

from __future__ import annotations

import difflib
import re
from collections.abc import Sequence
from dataclasses import dataclass

#: A hunk with more old + new characters than this maps positions by line and column
#: instead of a character diff (``difflib`` is quadratic in the worst case).
CHAR_DIFF_LIMIT = 5000

_LINE = re.compile(r"[^\r\n]*(?:\r\n|\r|\n)|[^\r\n]+\Z")
_EOL = re.compile(r"\r\n|\r|\n")


@dataclass(frozen=True, slots=True)
class Hunk:
    """Replace ``old_text[start:end]`` (that is :attr:`old`) with :attr:`text`."""

    start: int
    end: int
    text: str
    old: str


def split_lines(text: str) -> list[str]:
    """The lines of ``text`` with their line breaks; ``"".join(...) == text``."""
    return _LINE.findall(text)


def line_hunks(old: str, new: str) -> list[Hunk]:
    """The changed runs of whole lines turning ``old`` into ``new``, in text order."""
    if old == new:
        return []
    a, b = split_lines(old), split_lines(new)
    head = 0
    while head < len(a) and head < len(b) and a[head] == b[head]:
        head += 1
    tail = 0
    while tail < len(a) - head and tail < len(b) - head and a[-1 - tail] == b[-1 - tail]:
        tail += 1
    mid_a, mid_b = a[head : len(a) - tail], b[head : len(b) - tail]
    offsets = [0]
    for line in a:
        offsets.append(offsets[-1] + len(line))
    hunks: list[Hunk] = []
    matcher = difflib.SequenceMatcher(None, mid_a, mid_b, autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        start, end = offsets[head + i1], offsets[head + i2]
        hunks.append(Hunk(start, end, "".join(mid_b[j1:j2]), old[start:end]))
    return hunks


def apply_hunks(old: str, hunks: Sequence[Hunk]) -> str:
    """``old`` with ``hunks`` applied (what the editor does with ``view.replace``)."""
    out: list[str] = []
    pos = 0
    for h in hunks:
        out.append(old[pos : h.start])
        out.append(h.text)
        pos = h.end
    out.append(old[pos:])
    return "".join(out)


def map_offset(pos: int, hunks: Sequence[Hunk]) -> int:
    """Where offset ``pos`` of the old text is in the new one.

    Before a hunk: shifted by the earlier hunks. Inside a replaced hunk: mapped through a
    character diff of the hunk. At the start of a pure insertion (new lines inserted above
    the line ``pos`` is on): after the inserted lines, so the caret stays on its line.
    """
    shift = 0
    for h in hunks:
        if pos < h.start:
            break
        if h.start == h.end:  # pure insertion at pos's line start or earlier
            shift += len(h.text)
            continue
        if pos < h.end:
            return h.start + shift + _map_in_hunk(pos - h.start, h.old, h.text)
        shift += len(h.text) - (h.end - h.start)
    return pos + shift


def map_selections(
    selections: Sequence[tuple[int, int]], hunks: Sequence[Hunk]
) -> list[tuple[int, int]]:
    """Every ``(anchor, caret)`` pair mapped with :func:`map_offset`."""
    return [(map_offset(a, hunks), map_offset(b, hunks)) for a, b in selections]


def _map_in_hunk(rel: int, old: str, new: str) -> int:
    if not new:
        return 0
    if len(old) + len(new) > CHAR_DIFF_LIMIT:
        return _map_by_line(rel, old, new)
    matcher = difflib.SequenceMatcher(None, old, new, autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if i1 <= rel < i2:
            if tag == "equal":
                return j1 + rel - i1
            if tag == "replace":
                return j1 + min(rel - i1, j2 - j1)
            return j1  # delete
    return len(new)


def _map_by_line(rel: int, old: str, new: str) -> int:
    """Same line number (clamped to the new hunk), same column (clamped to the line)."""
    old_lines, new_lines = split_lines(old), split_lines(new)
    offset = 0
    index, column = 0, rel
    for i, line in enumerate(old_lines):
        if rel < offset + len(line):
            index, column = i, rel - offset
            break
        offset += len(line)
    index = min(index, len(new_lines) - 1)
    start = sum(len(line) for line in new_lines[:index])
    body = new_lines[index].rstrip("\r\n")
    return start + min(column, len(body))


# -- line breaks ------------------------------------------------------------------------------
def detect_eol(text: str) -> str:
    """The first line break of ``text`` (``\\n`` when it has none) — like black, which
    writes the whole file with the first line's ending."""
    m = _EOL.search(text)
    return m.group() if m else "\n"


def to_lf(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def with_eol(text: str, eol: str) -> str:
    """``text`` with every line break replaced by ``eol``."""
    lf = to_lf(text)
    return lf if eol == "\n" else lf.replace("\n", eol)
