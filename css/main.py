"""CSS / SCSS / Less language pack: activation.

Everything the pack offers on editor 0.10.0 is data in ``plugin.json`` (the languages SCSS and
Less, their colours and the CSS language server) plus the start hook in ``hooks.py``; the
editor activates the pack when a file of one of its languages is opened, so the hook is there
when the server starts. ``stylelint.py`` shows what the project's Stylelint finds as
problems. On editors with plugin API 1.9 (0.10.1) ``features.py`` adds the
outline and go to definition without a server.
"""

from __future__ import annotations

from untitled3000 import api

from . import features
from .lintkit.checker import Checker
from .stylelint import LINTER


def activate(ctx: api.PluginContext) -> None:
    """Register the providers the running editor supports (none on API 1.8)."""
    Checker(ctx, "css", LINTER).activate()  # diagnostics: API 1.3, trust: 1.4
    features.register(ctx)
