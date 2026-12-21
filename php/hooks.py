"""The start hooks of the PHP pack (plugin API 1.8.0). They run in worker threads of the
editor, get everything in their argument and never touch the GUI parts of the API.

* :func:`intelephense_start` — intelephense's ``settings`` from the pack's
  ``php.intelephense.*`` settings (the PHP version, the largest file indexed). Whatever the
  user put into ``lsp.servers.intelephense.settings`` wins. The licence key (the user's
  ``initialization_options``) is passed on untouched and never written to a note.
* :func:`twiggy_start` — twiggy's ``twiggy.*`` settings from the pack's ``php.twiggy.*``
  settings, and ``framework: "ignore"`` in a folder that is not trusted: twiggy learns a
  Symfony app's routes, functions and globals by running the project's ``bin/console``,
  which is PHP code of the project.

The program of each server is found by the editor (a bare name: ``PATH`` with ``PATHEXT`` on
Windows, so npm's ``intelephense.cmd`` / ``twiggy-language-server.cmd`` shims and Composer's
``phpactor.bat`` are found; ``node_modules/.bin`` and ``vendor/bin`` of the project only in
a trusted folder), so nothing here looks for programs.
"""

from __future__ import annotations

import copy
from typing import Any

from untitled3000 import api


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _fill(tree: dict[str, Any], path: tuple[str, ...], value: Any) -> None:
    """Set ``tree[path…] = value`` unless the tree has a value there already (the user's) or
    something that is not an object on the way (left alone)."""
    node = tree
    for key in path[:-1]:
        child = node.setdefault(key, {})
        if not isinstance(child, dict):
            return
        node = child
    node.setdefault(path[-1], value)


def _launch(start: api.ServerStart, tree: dict[str, Any], notes: tuple[str, ...] = ()) -> Any:
    """``start.launch`` with ``tree`` as the settings; None when nothing changed."""
    if tree == dict(start.settings) and not notes:
        return None
    return start.launch(settings=tree, notes=notes)


def intelephense_start(start: api.ServerStart) -> api.ServerLaunch | None:
    """Fill intelephense's settings from ``php.intelephense.*``, below what the user's own
    ``lsp.servers.intelephense.settings`` say."""
    tree = copy.deepcopy(dict(start.settings))
    version = _text(start.pack_settings.get("intelephense.php_version"))
    if version:
        _fill(tree, ("intelephense", "environment", "phpVersion"), version)
    size = start.pack_settings.get("intelephense.max_file_size")
    if isinstance(size, int) and not isinstance(size, bool) and size > 0:
        _fill(tree, ("intelephense", "files", "maxSize"), size)
    return _launch(start, tree)


#: pack setting → twiggy's own key; the values are passed on as written (paths too: relative
#: ones are twiggy's to resolve against the project)
_TWIGGY_KEYS = {
    "twiggy.framework": "framework",
    "twiggy.php_executable": "phpExecutable",
    "twiggy.symfony_console_path": "symfonyConsolePath",
    "twiggy.vanilla_twig_environment_path": "vanillaTwigEnvironmentPath",
}


def twiggy_start(start: api.ServerStart) -> api.ServerLaunch | None:
    """Fill twiggy's settings from ``php.twiggy.*`` (below the user's own
    ``lsp.servers.twiggy.settings``); in an untrusted folder ``framework`` is ``"ignore"``
    whatever any setting says, so twiggy never runs the project's PHP there."""
    tree = copy.deepcopy(dict(start.settings))
    for pack_key, key in _TWIGGY_KEYS.items():
        value = _text(start.pack_settings.get(pack_key))
        if value:
            _fill(tree, ("twiggy", key), value)
    notes: tuple[str, ...] = ()
    if not start.trusted:
        section = tree.get("twiggy")
        if not isinstance(section, dict):
            section = tree["twiggy"] = {}  # a foreign shape is replaced: ignore is a safety
        if section.get("framework") != "ignore":
            notes = ("twiggy.framework: ignore (the folder is not trusted: no bin/console)",)
        section["framework"] = "ignore"
    return _launch(start, tree, notes)
