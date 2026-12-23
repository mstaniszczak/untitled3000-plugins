"""PHP / Twig / dotenv language pack: activation.

Everything the pack offers on editor 0.10.0 is data in ``plugin.json`` (the languages, their
colours, the three language servers and the PHP CS Fixer formatter) plus the start hooks in
``hooks.py``; ``phpstan_checker.py`` shows PHPStan's findings as diagnostics; the editor
activates the pack when a file of one of its languages is opened, so the hooks are there
when a server starts. On editors with plugin API 1.9 (0.10.1) ``features.py`` adds the
outline and go to definition without a server.
"""

from __future__ import annotations

from untitled3000 import api

from . import features, phpstan_checker


def activate(ctx: api.PluginContext) -> None:
    """Register the providers the running editor supports (none on API 1.8)."""
    phpstan_checker.register(ctx)  # diagnostics: plugin API 1.3, trust: 1.4
    features.register(ctx)
