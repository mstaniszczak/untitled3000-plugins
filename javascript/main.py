"""JavaScript language pack: activation.

The debugger is data in ``plugin.json`` plus the start hook in ``debug.py``; the editor activates
the pack when a JavaScript file is opened or a debug session starts. ``eslint.py`` shows what the
project's ESLint finds as problems. On editors with plugin API 1.9
(0.10.1) ``features.py`` adds go to definition without a language server.
"""

from __future__ import annotations

from untitled3000 import api

from . import features
from .eslint import LINTER
from .lintkit.checker import Checker


def activate(ctx: api.PluginContext) -> None:
    """Register the providers the running editor supports (none on API 1.8)."""
    Checker(ctx, "javascript", LINTER).activate()  # diagnostics: API 1.3, trust: 1.4
    features.register(ctx)
