"""JSON with comments (``//``, ``/* */``) and trailing commas — the format of the editor's
``.untitled/project.json``. Standard library only."""

from __future__ import annotations

import json
from typing import Any


def _scan(text: str, *, drop_comments: bool, drop_trailing_commas: bool) -> str:
    out: list[str] = []
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c == '"':  # a string: copied verbatim, escapes included
            j = i + 1
            while j < n and text[j] != '"':
                j += 2 if text[j] == "\\" else 1
            out.append(text[i : j + 1])
            i = j + 1
            continue
        if drop_comments and text.startswith("//", i):
            j = text.find("\n", i)
            i = n if j < 0 else j
            continue
        if drop_comments and text.startswith("/*", i):
            j = text.find("*/", i + 2)
            i = n if j < 0 else j + 2
            out.append(" ")
            continue
        if drop_trailing_commas and c == ",":
            j = i + 1
            while j < n and text[j] in " \t\r\n":
                j += 1
            if j < n and text[j] in "]}":
                i += 1
                continue
        out.append(c)
        i += 1
    return "".join(out)


def loads(text: str) -> Any:
    """Parse JSONC; raises ``ValueError`` (``json.JSONDecodeError``) when broken."""
    text = text.removeprefix("﻿")
    text = _scan(text, drop_comments=True, drop_trailing_commas=False)
    text = _scan(text, drop_comments=False, drop_trailing_commas=True)
    return json.loads(text)
