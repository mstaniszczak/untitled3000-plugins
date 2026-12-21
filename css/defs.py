"""Go to definition of CSS, SCSS and Less without a language server: the entry point.

Inside a stylesheet: variables, mixins, functions, placeholders, custom properties, Less
mixins and the files ``@use`` / ``@forward`` / ``@import`` / ``url()`` name (``defs_styles.py``).
Going from a class in HTML, Twig or JSX to its rule belongs to the packs of those languages.

Pure and thread-safe (no editor import): the editor runs it in a worker thread. A lookup
reads the files of a :class:`~css.defs_index.Snapshot` and nothing else, and stops at the
next file once its :class:`~css.defs_index.Budget` is spent.
"""

from __future__ import annotations

import dataclasses
import logging
import re
from dataclasses import dataclass

from . import defs_styles
from .defs_index import (
    MAX_FILE_BYTES,
    NO_LIMIT,
    Budget,
    Cancelled,
    Index,
    Location,
    Snapshot,
    forget,
)

__all__ = [
    "SYNTAXES",
    "Location",
    "Request",
    "Snapshot",
    "find_definitions",
    "forget",
]

log = logging.getLogger(__name__)

SYNTAXES = ("css", "scss", "less")


@dataclass(frozen=True, slots=True)
class Request:
    """``offset``: a *character* offset into ``text`` (the open tab's text, line breaks as
    they are in the tab); ``path``: the tab's file (None: an unsaved new tab)."""

    syntax: str
    text: str
    offset: int
    path: str | None = None


def find_definitions(
    req: Request, snap: Snapshot | None = None, budget: Budget = NO_LIMIT
) -> list[Location]:
    """The definitions of what is at ``req.offset`` (``[]``: nothing found, not code, or
    out of time)."""
    snap = snap or Snapshot()
    if req.syntax not in SYNTAXES:
        return []
    if len(req.text) > MAX_FILE_BYTES:  # as large as the files that are not read
        return []
    path = req.path or ""
    if path:  # the open tab's text beats the disk's
        snap = dataclasses.replace(snap, overrides={**snap.overrides, path: req.text})
    offset = max(0, min(req.offset, len(req.text)))
    try:
        index = Index(snap, budget)
        index.active = (path, req.text)
        return defs_styles.definitions(index, path, req.text, offset, req.syntax)
    except Cancelled:
        return []
    except (RecursionError, OSError, re.error):
        log.exception("stylesheet definition lookup failed")
        return []
