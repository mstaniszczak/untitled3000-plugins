"""PHP / Twig / dotenv language pack: activation.

Everything the pack offers is data in ``plugin.json`` (the languages, their colours and the
three language servers) plus the start hooks in ``hooks.py``; the editor activates the pack
when a file of one of its languages is opened, so the hooks are there when a server starts.
"""

from __future__ import annotations

from untitled3000 import api


def activate(ctx: api.PluginContext) -> None:
    """Nothing to set up: the pack contributes data and hooks only."""
