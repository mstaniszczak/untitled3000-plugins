"""The start hook of the CSS pack (plugin API 1.8.0). It runs in a worker thread of the editor,
gets everything in its argument and never touches the GUI parts of the API.

:func:`css_start` — the CSS language server (``vscode-css-language-server``) asks for its
settings per language (``workspace/configuration`` with the section ``css`` / ``scss`` /
``less``) and is also sent them as ``workspace/didChangeConfiguration``; it does not need
all of them, but it is sent the whole tree so the server never depends on its own idea of a
default and a user sees what can be changed. The tree comes from three layers, the later
winning: the manifest's defaults, the pack's settings (``css.validate``, ``css.lint.*``), and
whatever the user put into ``lsp.servers.css.settings``. ``initializationOptions`` (the
server formats only when ``provideFormatter`` is true) follow the same rule.

A pack setting of the wrong type is ignored with a note (shown in the Language Servers tab),
never sent to the server: it validates nothing itself.
"""

from __future__ import annotations

import copy
from collections.abc import Mapping
from typing import Any

from untitled3000 import api

LANGUAGES = ("css", "scss", "less")
LEVELS = ("ignore", "warning", "error")

#: the server's own defaults (vscode-css-languageservice 6.x), complete: every lint rule
LINT_DEFAULTS: dict[str, Any] = {
    "compatibleVendorPrefixes": "ignore",
    "vendorPrefix": "warning",
    "duplicateProperties": "ignore",
    "emptyRules": "warning",
    "importStatement": "ignore",
    "boxModel": "ignore",
    "universalSelector": "ignore",
    "zeroUnits": "ignore",
    "fontFaceProperties": "warning",
    "hexColorLength": "error",
    "argumentsInColorFunction": "error",
    "unknownProperties": "warning",
    "validProperties": [],
    "ieHack": "ignore",
    "unknownVendorSpecificProperties": "ignore",
    "propertyIgnoredDueToDisplay": "warning",
    "important": "ignore",
    "float": "ignore",
    "idSelector": "ignore",
    "unknownAtRules": "warning",
}
#: pack setting → the server's lint rule
LINT_KEYS: dict[str, str] = {
    "lint.unknown_properties": "unknownProperties",
    "lint.unknown_at_rules": "unknownAtRules",
    "lint.empty_rules": "emptyRules",
    "lint.duplicate_properties": "duplicateProperties",
    "lint.vendor_prefix": "vendorPrefix",
    "lint.important": "important",
    "lint.id_selector": "idSelector",
    "lint.zero_units": "zeroUnits",
}


def section_defaults() -> dict[str, Any]:
    """The complete settings of one language (what the server reads of ``css`` / ``scss`` /
    ``less``)."""
    return {
        "validate": True,
        "lint": copy.deepcopy(LINT_DEFAULTS),
        "completion": {
            "triggerPropertyValueCompletion": True,
            "completePropertyWithSemicolon": True,
        },
        "hover": {"documentation": True, "references": True},
        "importAliases": {},
    }


def _merge(base: dict[str, Any], over: Mapping[str, Any], notes: list[str], where: str) -> None:
    """``over`` laid over ``base`` key by key (objects merge, anything else replaces); a value
    that is not an object where the server expects one (``lint``, ``hover`` …) is ignored with
    a note, so the server is never sent a section of the wrong shape."""
    for key, value in over.items():
        have = base.get(key)
        if isinstance(have, dict):
            if isinstance(value, Mapping):
                _merge(have, value, notes, f"{where}.{key}")
            else:
                notes.append(f"{where}.{key} must be an object: ignored")
        else:
            base[key] = copy.deepcopy(value)


def _pack_layer(pack: Mapping[str, Any], notes: list[str]) -> dict[str, Any]:
    """The settings the pack's own keys stand for (only those that are set and valid)."""
    layer: dict[str, Any] = {}
    validate = pack.get("validate")
    if validate is not None:
        if isinstance(validate, bool):
            layer["validate"] = validate
        else:
            notes.append("css.validate must be true or false: ignored")
    lint: dict[str, str] = {}
    for key, rule in LINT_KEYS.items():
        value = pack.get(key)
        if value is None:
            continue
        if isinstance(value, str) and value.strip().lower() in LEVELS:
            lint[rule] = value.strip().lower()
        else:
            notes.append(f"css.{key} must be one of {', '.join(LEVELS)}: ignored")
    if lint:
        layer["lint"] = lint
    return layer


def css_start(start: api.ServerStart) -> api.ServerLaunch | None:
    """Send the CSS server its complete settings and initialization options."""
    notes: list[str] = []
    layer = _pack_layer(start.pack_settings, notes)
    tree: dict[str, Any] = {}
    user = dict(start.settings)
    for language in LANGUAGES:
        section = section_defaults()
        _merge(section, layer, notes, language)
        mine = user.get(language)
        if isinstance(mine, Mapping):
            _merge(section, mine, notes, f"lsp.servers.css.settings.{language}")
        elif mine is not None:
            notes.append(f"lsp.servers.css.settings.{language} must be an object: ignored")
        tree[language] = section
    for key, value in user.items():  # sections the server does not know are passed on
        if key not in tree:
            tree[key] = copy.deepcopy(value)

    options: dict[str, Any] = {"provideFormatter": True, "handledSchemas": ["file"]}
    formatter = start.pack_settings.get("provide_formatter")
    if isinstance(formatter, bool):
        options["provideFormatter"] = formatter
    elif formatter is not None:
        notes.append("css.provide_formatter must be true or false: ignored")
    given = start.initialization_options
    if isinstance(given, Mapping):
        _merge(options, given, notes, "initialization_options")
    if tree == dict(start.settings) and options == given and not notes:
        return None
    return start.launch(settings=tree, initialization_options=options, notes=tuple(notes))
