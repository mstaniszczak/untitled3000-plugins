"""Composer: where a class (or a function) lives, read from Composer's own files by path.

``vendor/`` is normally ignored by git, so it is not in the editor's file list; a class there
is found through ``composer.json`` and ``vendor/composer/autoload_psr4.php`` (PSR-4 folders),
``autoload_classmap.php`` (one line per class) and ``autoload_files.php`` (the files with
functions). Every path they give is checked to be inside the project folder (``vendor/``
included) before it is touched; an absolute folder or a ``..`` that leaves the project is
ignored. As a last resort a few PSR-4 folders of the class's own package are listed, bounded
(:data:`MAX_LISTED` entries, :data:`MAX_DEPTH` levels).
"""

from __future__ import annotations

import json
import os
import re

from .defs_index import Index, inside

MAX_LISTED = 4000  # directory entries looked at by one listing of a package
MAX_DEPTH = 6
MAX_AUTOLOAD_FILES = 300  # files of ``autoload_files.php`` that are searched for a function
MAX_MAP_BYTES = 12_000_000  # the class map of a big project is a few megabytes
CHUNK = 250_000  # characters one regex call looks at

_PSR4_LINE = re.compile(r"""^[ \t]*'((?:[^'\\]|\\.)*)'\s*=>\s*array\((.*)\),?[ \t\r]*$""", re.M)
_PATH_PART = re.compile(r"""\$(vendorDir|baseDir)\s*\.\s*'([^'\n]*)'""")
_FILES_LINE = re.compile(
    r"""^[ \t]*'[^']*'\s*=>\s*\$(vendorDir|baseDir)\s*\.\s*'([^'\n]*)'""", re.M
)


def _unescape(s: str) -> str:
    return s.replace("\\\\", "\\").replace("\\'", "'")


def _under(root: str, base: str, rest: str) -> str:
    """``$vendorDir . '/x'`` / ``$baseDir . '/x'`` as a normalised path."""
    head = os.path.join(root, "vendor") if base == "vendorDir" else root
    return os.path.normpath(head + _unescape(rest).replace("/", os.sep))


def _composer_json_psr4(root: str, text: str) -> list[tuple[str, list[str]]]:
    try:
        data = json.loads(text)
    except ValueError:
        return []
    if not isinstance(data, dict):
        return []
    out: list[tuple[str, list[str]]] = []
    for section in ("autoload", "autoload-dev"):
        block = data.get(section)
        psr4 = block.get("psr-4") if isinstance(block, dict) else None
        if not isinstance(psr4, dict):
            continue
        for prefix, dirs in psr4.items():
            names = (
                [dirs] if isinstance(dirs, str) else list(dirs) if isinstance(dirs, list) else []
            )
            out.append(
                (
                    str(prefix),
                    [os.path.normpath(os.path.join(root, d)) for d in names if isinstance(d, str)],
                )
            )
    return out


def _psr4_file(root: str, text: str) -> list[tuple[str, list[str]]]:
    return [
        (
            _unescape(m.group(1)),
            [_under(root, b, rest) for b, rest in _PATH_PART.findall(m.group(2))],
        )
        for m in _PSR4_LINE.finditer(text)
    ]


def psr4_map(index: Index) -> list[tuple[str, list[str]]]:
    """``(namespace prefix with trailing \\, [folders])``, longest prefix first."""
    root = index.root
    if root is None:
        return []
    pairs: list[tuple[str, list[str]]] = []
    cj = os.path.join(root, "composer.json")
    pairs += index.memo("composer-json", cj, lambda t: _composer_json_psr4(root, t)) or []
    af = os.path.join(root, "vendor", "composer", "autoload_psr4.php")
    pairs += index.memo("autoload-psr4", af, lambda t: _psr4_file(root, t)) or []
    return sorted(pairs, key=lambda p: -len(p[0]))


def _read_big(index: Index, path: str) -> str | None:
    """A Composer map (kept nowhere: it can be megabytes); the project's rules apply."""
    index.budget.check()
    if not inside(index.root, path):
        return None
    try:
        if os.stat(path).st_size > MAX_MAP_BYTES:
            return None
        with open(path, "rb") as f:
            return f.read(MAX_MAP_BYTES).decode("utf-8", "replace")
    except OSError:
        return None


def _classmap_entry(index: Index, fqcn: str) -> str | None:
    """The file ``autoload_classmap.php`` gives for ``fqcn`` (None: no such line)."""
    root = index.root
    if root is None:
        return None
    if "classmap" not in index.local:  # once per lookup
        path = os.path.join(root, "vendor", "composer", "autoload_classmap.php")
        index.local["classmap"] = _read_big(index, path)
    text = index.local["classmap"]
    if not isinstance(text, str) or not text:
        return None
    key = fqcn.replace("\\", "\\\\")
    line = re.compile(
        r"^[ \t]*'" + re.escape(key) + r"'\s*=>\s*\$(vendorDir|baseDir)\s*\.\s*'([^'\n]*)'",
        re.M | re.I,
    )
    start = 0
    while start < len(text):  # bounded chunks, cut at line ends: the GIL changes hands
        index.budget.check()
        end = min(len(text), start + CHUNK)
        if end < len(text):
            nl = text.find("\n", end)
            end = len(text) if nl < 0 else nl + 1
        m = line.search(text, start, end)
        if m is not None:
            return _under(root, m.group(1), m.group(2))
        start = end
    return None


def _candidates(index: Index, fqcn: str) -> list[str]:
    fqcn = fqcn.strip("\\")
    out: list[str] = []
    for prefix, dirs in psr4_map(index):
        if prefix and not fqcn.lower().startswith(prefix.lower()):
            continue
        rest = fqcn[len(prefix) :].replace("\\", os.sep) + ".php"
        out += [os.path.normpath(os.path.join(d, rest)) for d in dirs]
    return out


def class_file(index: Index, fqcn: str) -> str | None:
    """The file declaring the class ``fqcn``: PSR-4, then the class map; None if unknown."""
    for p in _candidates(index, fqcn):
        index.budget.check()
        if inside(index.root, p) and os.path.isfile(p):
            return p
    hit = _classmap_entry(index, fqcn.strip("\\"))
    if hit is not None and inside(index.root, hit) and os.path.isfile(hit):
        return hit
    return None


def listed_class_file(index: Index, fqcn: str) -> str | None:
    """Last resort: the PSR-4 folders of the class's own package, listed (bounded), for a
    file named like the class whose path does not follow the namespace."""
    short = fqcn.strip("\\").rsplit("\\", 1)[-1].lower() + ".php"
    seen = 0
    for prefix, dirs in psr4_map(index):
        if prefix and not fqcn.lower().strip("\\").startswith(prefix.lower()):
            continue
        for d in dirs:
            stack = [(d, 0)]
            while stack:
                index.budget.check()
                folder, depth = stack.pop()
                if not inside(index.root, folder):
                    continue
                try:
                    with os.scandir(folder) as it:
                        for entry in it:
                            seen += 1
                            if seen > MAX_LISTED:
                                return None
                            if entry.name.lower() == short and entry.is_file():
                                return entry.path
                            if depth < MAX_DEPTH and entry.is_dir(follow_symlinks=False):
                                stack.append((entry.path, depth + 1))
                except OSError:
                    continue
    return None


def function_files(index: Index) -> list[str]:
    """The files Composer loads on every request (``autoload_files.php``: the packages'
    helper functions), inside the project, at most :data:`MAX_AUTOLOAD_FILES`."""
    root = index.root
    if root is None:
        return []
    path = os.path.join(root, "vendor", "composer", "autoload_files.php")
    text = index.read(path)
    if text is None:
        return []
    out = [_under(root, b, rest) for b, rest in _FILES_LINE.findall(text)]
    return [p for p in out if inside(root, p)][:MAX_AUTOLOAD_FILES]
