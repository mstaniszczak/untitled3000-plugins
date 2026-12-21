"""Stimulus: from the markup to the controller.

* ``data-controller="hello"`` / ``stimulus_controller('hello')`` →
  ``assets/controllers/hello_controller.js`` (``users--list`` →
  ``users/list_controller.js``, ``my-widget`` → ``my_widget_controller.js``; ``.ts`` too);
* ``data-action="click->hello#greet"`` / ``stimulus_action('hello', 'greet')`` → the
  controller or its ``greet()`` method;
* ``data-hello-target="name"`` → the controller's ``static targets``.
"""

from __future__ import annotations

import os
import re

from .index import Location, ProjectIndex, location, token_at

_ATTR = re.compile(r"""([\w:@.\-]+)\s*=\s*(?:"([^"]*)"|'([^']*)')""", re.S)
TAG_WINDOW = 4000
MAX_CONTROLLERS = 20
_FOLDERS = ("assets/controllers", "assets/js/controllers", "assets/scripts/controllers")


def attribute_at(text: str, offset: int) -> tuple[str, int, int] | None:
    """``(attribute name, value start, value end)`` of the attribute value containing
    ``offset`` inside an HTML tag."""
    lt = text.rfind("<", max(0, offset - TAG_WINDOW), offset)
    if lt < 0:
        return None
    text = text[: offset + TAG_WINDOW]  # a tag longer than this is not one worth reading
    gt = text.rfind(">", lt, offset)
    # a ``>`` inside a Twig expression or an attribute value does not close the tag
    if gt >= 0 and not _inside_quotes(text, lt, gt):
        return None
    end = text.find(">", offset)
    while end >= 0 and _inside_quotes(text, lt, end):
        end = text.find(">", end + 1)
    if end < 0:
        end = len(text)
    for m in _ATTR.finditer(text, lt, end):
        g = 2 if m.group(2) is not None else 3
        if m.start(g) <= offset <= m.end(g):
            return m.group(1).lower(), m.start(g), m.end(g)
    return None


def _inside_quotes(text: str, a: int, i: int) -> bool:
    quote = ""
    for ch in text[a:i]:
        if quote:
            if ch == quote:
                quote = ""
        elif ch in "\"'":
            quote = ch
    return quote != ""


def files(index: ProjectIndex, name: str) -> list[str]:
    """The files of the controller ``name``."""
    if index.root is None or not name:
        return []
    parts = name.split("--")
    stem = parts[-1]
    folders = parts[:-1]
    out = []
    for base in _FOLDERS:
        for s in dict.fromkeys((stem.replace("-", "_"), stem)):
            for ext in (".js", ".ts", ".mjs", ".jsx", ".tsx"):
                p = os.path.join(index.root, *base.split("/"), *folders, f"{s}_controller{ext}")
                if index.is_file(p):
                    out.append(os.path.normpath(p))
    if not out:  # a UX package's controller (symfony--ux-…) or another layout
        want = (stem.replace("-", "_") + "_controller.").lower()
        alt = (stem + "_controller.").lower()
        for f in index.files((".js", ".ts")):
            if os.path.basename(f).lower().startswith((want, alt)):
                out.append(f)
                if len(out) >= MAX_CONTROLLERS:
                    break
    return out


def controller(index: ProjectIndex, name: str) -> list[Location]:
    return [Location(f, 0, 0, f"Stimulus controller {name}") for f in files(index, name)]


def method(index: ProjectIndex, name: str, method_name: str) -> list[Location]:
    out = []
    pattern = re.compile(
        r"^[ \t]*(?:async\s+)?(" + re.escape(method_name) + r")\s*\([^)]*\)\s*\{", re.M
    )
    for f in files(index, name):
        text = index.read(f) or ""
        for m in pattern.finditer(text):
            out.append(location(f, text, m.start(1), m.end(1), f"{name}#{method_name}"))
    return out or controller(index, name)


def target(index: ProjectIndex, name: str, target_name: str) -> list[Location]:
    out = []
    for f in files(index, name):
        text = index.read(f) or ""
        m = re.search(r"static\s+targets\s*=\s*\[([^\]]*)\]", text)
        if m is not None:
            t = re.search(r"(['\"])(" + re.escape(target_name) + r")\1", m.group(1))
            if t is not None:
                at = m.start(1) + t.start(2)
                out.append(location(f, text, at, at + len(target_name), f"target {target_name}"))
                continue
        out.append(Location(f, 0, 0, f"Stimulus controller {name}"))
    return out


def _action(index: ProjectIndex, value: str, rel: int) -> list[Location]:
    """``click->hello#greet:prevent`` with the caret at ``rel`` within the value."""
    for m in re.finditer(r"(?:[\w.:\-@]+->)?([\w\-]+)#([\w]+)", value):
        if m.start() <= rel <= m.end():
            if rel <= m.end(1):
                return controller(index, m.group(1))
            return method(index, m.group(1), m.group(2))
    return []


def definitions(index: ProjectIndex, text: str, offset: int) -> list[Location]:
    """What the ``data-controller`` / ``data-action`` / ``data-…-target`` attribute value
    at ``offset`` points at (``[]``: not one of them)."""
    attr = attribute_at(text, offset)
    if attr is None:
        return []
    name, va, vb = attr
    value = text[va:vb]
    rel = offset - va
    if name == "data-controller":
        tok = token_at(value, rel, r"\w\-")
        return controller(index, value[tok[0] : tok[1]]) if tok else []
    if name == "data-action":
        return _action(index, value, rel)
    m = re.fullmatch(r"data-([\w\-]+)-target", name)
    if m is not None:
        tok = token_at(value, rel, r"\w")
        return target(index, m.group(1), value[tok[0] : tok[1]]) if tok else []
    return []
