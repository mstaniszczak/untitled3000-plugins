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

_ATTR = re.compile(r"""(?<![\w:@.\-])([\w:@.\-]+)\s*=\s*(?:"([^"]*)"|'([^']*)')""", re.S)
TAG_WINDOW = 4000
MAX_CONTROLLERS = 20
_FOLDERS = ("assets/controllers", "assets/js/controllers", "assets/scripts/controllers")


def attribute_at(text: str, offset: int) -> tuple[str, int, int] | None:
    """``(attribute name, value start, value end)`` of the attribute value containing
    ``offset`` inside an HTML tag. Looks :data:`TAG_WINDOW` characters around the caret, in
    one pass over them (a ``>`` inside an attribute's quotes does not close the tag)."""
    lo = max(0, offset - TAG_WINDOW)
    lt = text.rfind("<", lo, offset)
    if lt < 0:
        return None
    limit = min(len(text), offset + TAG_WINDOW)
    quote = ""
    end = limit
    for i in range(lt + 1, limit):
        ch = text[i]
        if quote:
            if ch == quote:
                quote = ""
        elif ch in "\"'":
            quote = ch
        elif ch == ">":
            end = i
            break
    if end < offset:
        return None  # the tag closed before the caret
    for m in _ATTR.finditer(text, lt, end):
        g = 2 if m.group(2) is not None else 3
        if m.start(g) <= offset <= m.end(g):
            return m.group(1).lower(), m.start(g), m.end(g)
    return None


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


_METHOD = "^[ \\t]*(?:async\\s+)?({})\\s*\\([^)]{{0,300}}\\)\\s*\\{{"
_ACTION = re.compile(r"(?<![\w.:\-@])(?:[\w.:\-@]+->)?([\w\-]+)#([\w]+)")
_TARGETS = re.compile(r"static\s+targets\s*=\s*\[([^\]]{0,500})\]")


def methods_in(text: str, method_name: str) -> list[tuple[int, int]]:
    """``(start, end)`` of the name of ``method_name() {`` declarations in a controller."""
    pattern = re.compile(_METHOD.format(re.escape(method_name)), re.M)
    return [(m.start(1), m.end(1)) for m in pattern.finditer(text)]


def targets_in(text: str, target_name: str) -> tuple[int, int] | None:
    """Where ``target_name`` is in the controller's ``static targets = [...]``."""
    m = _TARGETS.search(text)
    if m is None:
        return None
    t = re.search(r"(['\"])(" + re.escape(target_name) + r")\1", m.group(1))
    return None if t is None else (m.start(1) + t.start(2), m.start(1) + t.end(2))


def method(index: ProjectIndex, name: str, method_name: str) -> list[Location]:
    out = []
    for f in files(index, name):
        text = index.read(f) or ""
        for a, b in methods_in(text, method_name):
            out.append(location(f, text, a, b, f"{name}#{method_name}"))
    return out or controller(index, name)


def target(index: ProjectIndex, name: str, target_name: str) -> list[Location]:
    out = []
    for f in files(index, name):
        text = index.read(f) or ""
        hit = targets_in(text, target_name)
        if hit is not None:
            out.append(location(f, text, hit[0], hit[1], f"target {target_name}"))
        else:
            out.append(Location(f, 0, 0, f"Stimulus controller {name}"))
    return out


def _action(index: ProjectIndex, value: str, rel: int) -> list[Location]:
    """``click->hello#greet:prevent`` with the caret at ``rel`` within the value."""
    for m in _ACTION.finditer(value):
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
