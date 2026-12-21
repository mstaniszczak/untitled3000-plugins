"""Go to definition of PHP and Twig without a language server: the entry point.

* ``php``: classes (Composer PSR-4 / class map), methods, properties, constants, variables,
  functions (``defs_php.py``);
* ``twig`` (also the markup of PHP files): CSS classes / ids → the stylesheet rule, ``on…``
  handlers → the JavaScript function, ``href`` / ``src`` files (``defs_markup.py``).

What belongs to a framework (Symfony's routes, Twig extensions, templates, translation
keys, Stimulus controllers) is not here: the Symfony Map plugin answers it.

Pure and thread-safe (no editor import): the editor runs it in a worker thread. A lookup
reads the files of a :class:`~php.defs_index.Snapshot` and Composer's files by path, nothing
else, and stops at the next file once its :class:`~php.defs_index.Budget` is spent.
"""

from __future__ import annotations

import dataclasses
import logging
import re
from dataclasses import dataclass

from . import defs_markup, defs_php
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

SYNTAXES = ("php", "twig")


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
        if req.syntax == "php":
            return defs_php.definitions(index, path, req.text, offset)
        return defs_markup.definitions(index, path, req.text, offset, req.syntax)
    except Cancelled:
        return []
    except (RecursionError, OSError, re.error):
        log.exception("built-in definition lookup failed")
        return []
