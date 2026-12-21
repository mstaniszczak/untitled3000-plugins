"""JavaScript language pack: activation.

The debugger is data in ``plugin.json`` plus the start hook in ``debug.py``; the editor activates
the pack when a JavaScript file is opened or a debug session starts. On editors with plugin API 1.9
(0.10.1) ``features.py`` adds go to definition without a language server.
"""

from __future__ import annotations

from untitled3000 import api

from . import features


def activate(ctx: api.PluginContext) -> None:
    """Register the providers the running editor supports (none on API 1.8)."""
    features.register(ctx)
