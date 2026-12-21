"""PHP / Twig / dotenv language pack: activation.

Everything the pack offers on editor 0.10.0 is data in ``plugin.json`` (the languages, their
colours and the three language servers) plus the start hooks in ``hooks.py``; the editor
activates the pack when a file of one of its languages is opened, so the hooks are there
when a server starts. On editors with plugin API 1.9 (0.10.1) ``features.py`` adds the
outline and go to definition without a server.
"""

from __future__ import annotations

from untitled3000 import api

from . import features


def activate(ctx: api.PluginContext) -> None:
    """Register the providers the running editor supports (none on API 1.8)."""
    features.register(ctx)
