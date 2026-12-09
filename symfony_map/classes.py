"""Where a PHP class and one of its methods are declared: Composer's autoloading (the
project's ``composer.json``, ``vendor/composer/autoload_psr4.php`` and the class map) and
the ``extends`` / ``use Trait`` chain. Used to follow a Twig extension's callable
(``[SomeRuntime::class, 'method']``) to the method.

Pure: reads through a :class:`~.index.ProjectIndex`."""

from __future__ import annotations

import json
import os
import re

from . import php
from .index import Location, ProjectIndex, location, path_key

MAX_PARENTS = 10
_PSR4_LINE = re.compile(r"""^\s*'((?:[^'\\]|\\.)*)'\s*=>\s*array\((.*)\),?\s*$""", re.M)
_PATH_PART = re.compile(r"""\$(vendorDir|baseDir)\s*\.\s*'([^']*)'""")
_CLASSMAP_LINE = re.compile(
    r"""^\s*'((?:[^'\\]|\\.)*)'\s*=>\s*\$(vendorDir|baseDir)\s*\.\s*'([^']*)'""", re.M
)
_EXTENDS = re.compile(r"\bclass\s+\w+\s+extends\s+(\\?[\w\\]+)")
_TRAITS = re.compile(r"^\s{1,8}use\s+([\w\\,\s]+?)\s*[;{]", re.M)


def _unescape(s: str) -> str:
    return s.replace("\\\\", "\\").replace("\\'", "'")


def _composer_json(root: str, text: str) -> list[tuple[str, list[str]]]:
    try:
        data = json.loads(text)
    except ValueError:
        return []
    out: list[tuple[str, list[str]]] = []
    for section in ("autoload", "autoload-dev"):
        mapping = (data.get(section) or {}).get("psr-4") if isinstance(data, dict) else None
        if not isinstance(mapping, dict):
            continue
        for prefix, dirs in mapping.items():
            dirs = [dirs] if isinstance(dirs, str) else list(dirs or [])
            out.append((prefix, [os.path.join(root, d) for d in dirs if isinstance(d, str)]))
    return out


def _psr4_file(root: str, text: str) -> list[tuple[str, list[str]]]:
    vendor = os.path.join(root, "vendor")
    out = []
    for m in _PSR4_LINE.finditer(text):
        dirs = [
            (vendor if base == "vendorDir" else root) + _unescape(rest)
            for base, rest in _PATH_PART.findall(m.group(2))
        ]
        out.append((_unescape(m.group(1)), dirs))
    return out


def _classmap_file(root: str, text: str) -> dict[str, str]:
    vendor = os.path.join(root, "vendor")
    return {
        _unescape(m.group(1)).lower(): (vendor if m.group(2) == "vendorDir" else root)
        + _unescape(m.group(3))
        for m in _CLASSMAP_LINE.finditer(text)
    }


def _inside(root: str, path: str) -> bool:
    """Is ``path`` in the project folder (``vendor/`` included)? ``composer.json`` and the
    autoload files belong to the project: an absolute folder or ``../..`` in them must not
    make a click read files elsewhere on the disk."""
    r = path_key(root).rstrip("\\/")
    p = path_key(path)
    return p == r or p.startswith((r + os.sep, r + "/"))


def class_file(index: ProjectIndex, fqcn: str) -> str | None:
    """The file declaring the class ``fqcn`` (PSR-4, then the class map); None if unknown."""
    root = index.root
    if root is None:
        return None
    fqcn = fqcn.strip("\\")
    pairs: list[tuple[str, list[str]]] = []
    cj = os.path.join(root, "composer.json")
    pairs += index.memo("composer-json", cj, lambda t: _composer_json(root, t)) or []
    af = os.path.join(root, "vendor", "composer", "autoload_psr4.php")
    pairs += index.memo("autoload-psr4", af, lambda t: _psr4_file(root, t)) or []
    for prefix, dirs in sorted(pairs, key=lambda p: -len(p[0])):
        if prefix and not fqcn.lower().startswith(prefix.lower()):
            continue
        rest = fqcn[len(prefix) :].replace("\\", os.sep) + ".php"
        for d in dirs:
            p = os.path.normpath(os.path.join(d, rest))
            if _inside(root, p) and os.path.isfile(p):
                return p
    cm = os.path.join(root, "vendor", "composer", "autoload_classmap.php")
    mapping = index.memo("autoload-classmap", cm, lambda t: _classmap_file(root, t))
    hit = mapping.get(fqcn.lower()) if mapping else None
    if hit is not None and _inside(root, hit) and os.path.isfile(hit):
        return os.path.normpath(hit)
    return None


def resolve(text: str, name: str) -> str:
    """The fully qualified name of the class name ``name`` written in the file ``text``."""
    if name.startswith("\\"):
        return name[1:]
    head, _, rest = name.partition("\\")
    full = php.uses_of(text).get(head)
    if full is not None:
        return f"{full}\\{rest}" if rest else full
    ns = php.namespace_of(text)
    return f"{ns}\\{name}" if ns else name


def method_in(path: str, text: str, method: str) -> Location | None:
    m = re.search(r"\bfunction\s+&?(" + re.escape(method) + r")\s*\(", text, re.I)
    return location(path, text, m.start(1), m.end(1), f"{method}()") if m else None


def find_method(index: ProjectIndex, fqcn: str, method: str) -> Location | None:
    """``fqcn::method``: in the class, else in its traits and parent classes."""
    todo = [fqcn]
    seen: set[str] = set()
    while todo and len(seen) < MAX_PARENTS:
        name = todo.pop(0).strip("\\")
        if name.lower() in seen:
            continue
        seen.add(name.lower())
        path = class_file(index, name)
        text = index.read(path) if path is not None else None
        if path is None or text is None:
            continue
        hit = method_in(path, text, method)
        if hit is not None:
            return hit
        todo += inherited(text)
    return None


def inherited(text: str) -> list[str]:
    """The traits and the parent class of the (first) class of ``text``, fully qualified."""
    out: list[str] = []
    cls = re.search(r"^\s*(?:(?:abstract|final|readonly)\s+)*class\s+\w+", text, re.M)
    if cls is None:
        return out
    for m in _TRAITS.finditer(text, cls.end()):
        out += [resolve(text, p.strip()) for p in m.group(1).split(",") if p.strip()]
    m = _EXTENDS.search(text, cls.start())
    if m is not None:
        out.append(resolve(text, m.group(1)))
    return out
