"""What the pack adds on editors that have plugin API 1.9 (editor 0.10.1): the outline of
stylesheets and go to definition without a language server.

The pack runs on editor 0.10.0 (API 1.8) too, unchanged: every name that is new in 1.9 is
looked up at run time (``_api``), and :func:`register` does nothing there. The parsing and
searching live in modules that import nothing from the editor (``outline.py``, ``defs*.py``);
this module is the thin layer that takes what they need from the editor on the GUI thread and
hands it to a worker.
"""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from untitled3000 import api

from . import defs, defs_index, defs_styles, outline

# the 1.9 names are not in the API this pack is type-checked against (0.10.0)
_api: Any = api

#: the provider's timeout, and the deadline the search keeps below it (it stops at the next
#: file once the deadline has passed, so a slow disk answers with nothing, not with an error)
PROVIDER_TIMEOUT = 6.0
LOOKUP_DEADLINE = 4.5
MAX_TAB_CHARS = defs_index.MAX_FILE_BYTES  # an unsaved tab larger than this is not searched
MAX_TABS = 40
MAX_TABS_TOTAL = 2_000_000  # characters of unsaved tabs taken in all (the open tab first)


def supports_1_9(ctx: Any) -> bool:
    """Does this editor have what the pack's 1.9 features use (outline providers, the
    project file list, fallback definition providers: all came in API 1.9.0)?"""
    return (
        hasattr(ctx, "outline_provider")
        and hasattr(ctx, "project_files")
        and hasattr(_api, "OutlineItem")
    )


# -- the outline ------------------------------------------------------------------------------
def to_items(nodes: Sequence[outline.Node]) -> list[Any]:
    """:class:`outline.Node` → ``api.OutlineItem`` (API 1.9)."""
    item = _api.OutlineItem
    return [
        item(
            n.name,
            n.kind,
            n.start,
            n.end,
            n.name_start,
            n.name_end,
            detail=n.detail,
            children=to_items(n.children),
        )
        for n in nodes
    ]


def outline_of(source: Any) -> list[Any]:
    """The outline provider: runs in a worker thread, touches nothing but the text."""
    if len(source.text) > MAX_TAB_CHARS:  # as large as the files that are not read
        return []
    lines = defs_styles.line_comments_of(str(source.path or ""), source.syntax)
    return to_items(outline.outline(source.text, line_comments=lines))


# -- go to definition -----------------------------------------------------------------------------
class Definitions:
    """The definition provider of one plugin context."""

    def __init__(self, ctx: Any) -> None:
        self.ctx = ctx
        self.roots: set[str] = set()  # projects a lookup read (forgotten when no window has them)

    def enabled(self) -> bool:
        return bool(self.ctx.settings.get_own("builtin_definitions", True))

    def snapshot(self, view: api.View, root: Path | None) -> defs.Snapshot:
        """The project as it is now: the editor's file list and the unsaved tabs. GUI thread
        only."""
        self.forget_closed()
        files = self.ctx.project_files(root) if root is not None else None
        overrides: dict[str, str] = {}
        window = view.window
        views = window.views() if window is not None else []
        total = view.length()  # the tab being searched counts first
        for other in views:
            if len(overrides) >= MAX_TABS:
                break
            path = other.path
            if other.id == view.id or path is None or not other.is_dirty:
                continue
            size = other.length()
            if size <= MAX_TAB_CHARS and total + size <= MAX_TABS_TOTAL:
                overrides[str(path)] = other.text()
                total += size
        if files is None:
            return defs.Snapshot(None, (), 0, overrides)
        self.roots.add(str(files.root))
        return defs.Snapshot(str(files.root), files.paths, files.version, overrides)

    def provide(self, view: api.View, pos: int) -> Any:
        """``definition_provider`` callback (GUI thread): read what the search needs, hand
        it to a coroutine that runs the search in a worker thread."""
        syntax = view.syntax
        if syntax not in defs.SYNTAXES or not self.enabled():
            return None
        if view.length() > MAX_TAB_CHARS:  # ask the size first: text() copies the whole tab
            return None
        path = view.path
        request = defs.Request(syntax, view.text(), pos, str(path) if path else None)
        snap = self.snapshot(view, view.project_root)
        return self.lookup(request, snap)

    async def lookup(self, request: defs.Request, snap: defs.Snapshot) -> list[Any]:
        """Run the search in a thread; it stops when the editor cancels this coroutine (a
        timeout, the caret moved) or the deadline passes."""
        budget = defs_index.Budget(time.monotonic() + LOOKUP_DEADLINE, threading.Event())
        try:
            found = await asyncio.to_thread(defs.find_definitions, request, snap, budget)
        finally:
            budget.cancel.set()
        return [
            api.Location(Path(loc.path), loc.line, loc.col, loc.title or None)
            for loc in found
            if loc.path
        ]

    def forget_closed(self) -> None:
        """Forget what is kept of a project no window has open any more (GUI thread; the
        editor says so by ``project_files`` returning None). Asked at every lookup: there is
        no event for a closed project."""
        for root in list(self.roots):
            if self.ctx.project_files(Path(root)) is None:
                self.roots.discard(root)
                defs.forget(root)


def register(ctx: api.PluginContext) -> None:
    """Register what the running editor supports; nothing on API 1.8."""
    if not supports_1_9(ctx):
        return
    c: Any = ctx
    # not prefer: the language server's symbols come first when there is a server
    c.outline_provider(outline_of, syntaxes=list(defs.SYNTAXES))
    provider = Definitions(ctx)
    # fallback=True: only when the language server and every other provider found nothing,
    # so the guesses of this search never sit next to a server's exact answer
    c.definition_provider(
        provider.provide, syntaxes=list(defs.SYNTAXES), timeout=PROVIDER_TIMEOUT, fallback=True
    )
    ctx.on_dispose(defs.forget)
