"""What the pack adds on editors that have plugin API 1.9 (editor 0.10.1): the outline of
PHP files and go to definition without a language server.

The pack runs on editor 0.10.0 (API 1.8) too, unchanged: every name that is new in 1.9 is
looked up at run time (``_api``), and :func:`register` does nothing there. The parsing lives
in modules that import nothing from the editor (``outline.py``).
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from untitled3000 import api

from . import outline

# the 1.9 names are not in the API this pack is type-checked against (0.10.0)
_api: Any = api


def supports_outline(ctx: api.PluginContext) -> bool:
    """Does this editor take outline providers (API 1.9.0)?"""
    return hasattr(ctx, "outline_provider") and hasattr(_api, "OutlineItem")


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
            visibility=n.visibility,
            children=to_items(n.children),
        )
        for n in nodes
    ]


def outline_of(source: Any) -> list[Any]:
    """The outline provider: runs in a worker thread, touches nothing but the text."""
    return to_items(outline.outline(source.text))


def register(ctx: api.PluginContext) -> None:
    """Register what the running editor supports; nothing on API 1.8."""
    if supports_outline(ctx):
        # prefer=True: before the language servers, which report neither visibility nor
        # signatures
        _api_ctx: Any = ctx
        _api_ctx.outline_provider(outline_of, syntaxes=["php"], prefer=True)
