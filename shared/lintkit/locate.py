"""Where a finding is: the 1-based line and column of a report (JavaScript's: columns count
UTF-16 units) as character offsets of the text, and the same place after the text was edited."""

from __future__ import annotations

import bisect
import re

_WORD = re.compile(r"[\w$-]+")


class Lines:
    """The line starts of one text. ``breaks``: a pattern of what the tool takes for the end
    of a line."""

    def __init__(self, text: str, breaks: re.Pattern[str]) -> None:
        self.text = text
        self.starts = [0]
        self.ends: list[int] = []  # of each line, without its break
        for m in breaks.finditer(text):
            self.ends.append(m.start())
            self.starts.append(m.end())
        self.ends.append(len(text))
        self._ascii = text.isascii()

    def offset(self, line: int, column: int) -> int:
        """The offset of a 1-based ``line`` and ``column`` (clamped to the text)."""
        if line > len(self.starts):
            return len(self.text)
        start, end = self.starts[line - 1], self.ends[line - 1]
        units = max(column - 1, 0)
        if self._ascii:
            return min(start + units, end)
        pos = start
        while pos < end and units > 0:
            units -= 2 if ord(self.text[pos]) > 0xFFFF else 1
            pos += 1
        return pos

    def span(
        self, line: int, column: int, end_line: int | None, end_column: int | None
    ) -> tuple[int, int] | None:
        """What to underline: the reported range, cut at the end of its first line (a rule
        about a whole function marks where it starts, not the function); the word or the
        character at the place when there is no range. None: nothing there to underline."""
        start = self.offset(line, column)
        stop = self.ends[bisect.bisect_right(self.starts, start) - 1]
        if end_line is not None and end_column is not None:
            end = min(self.offset(end_line, end_column), stop)
            if end > start:
                return start, end
        if start < stop:
            word = _WORD.match(self.text, start, stop)
            return start, word.end() if word else start + 1
        first = self.starts[bisect.bisect_right(self.starts, start) - 1]
        return (start - 1, start) if start > first else None


def _common(a: str, b: str, limit: int, *, end: bool) -> int:
    """How many characters the two texts share at their start (``end``: at their end), at most
    ``limit``: a binary search of slice comparisons, quick for a big text."""
    low, high = 0, limit
    while low < high:
        mid = (low + high + 1) // 2
        if end:
            same = a[len(a) - mid : len(a) - low] == b[len(b) - mid : len(b) - low]
        else:
            same = a[low:mid] == b[low:mid]
        low, high = (mid, high) if same else (low, mid - 1)
    return low


class Shift:
    """Offsets of the ``old`` text in the ``new`` one: the edits since then are taken as one
    changed stretch."""

    def __init__(self, old: str, new: str) -> None:
        self.same = old == new
        self.delta = len(new) - len(old)
        if self.same:
            return
        shorter = min(len(old), len(new))
        self.head = _common(old, new, shorter, end=False)
        self.tail = len(old) - _common(old, new, shorter - self.head, end=True)

    def __call__(self, start: int, end: int) -> tuple[int, int] | None:
        """The range in the new text; None when the edits touched it."""
        if self.same or end <= self.head:
            return start, end
        if start >= self.tail:
            return start + self.delta, end + self.delta
        return None
