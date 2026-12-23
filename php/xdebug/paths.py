"""Paths between the editor and the script: ``file://`` URIs, path mappings (a container, a
VM, a remote host) and the check that decides which files a stack frame may open.

Xdebug names files with ``file:///`` URIs: ``file:///srv/app/a.php`` on Linux,
``file:///C:/app/a.php`` on Windows (the drive letter in either case), ``file://host/share/a.php``
for a network path, percent-encoded UTF-8 for spaces and non-ASCII characters. "Remote paths"
below are such paths with forward slashes and without the URI around them.
"""

from __future__ import annotations

import os
import re
from collections.abc import Iterable
from dataclasses import dataclass
from urllib.parse import quote, unquote, urlsplit

_DRIVE = re.compile(r"^[A-Za-z]:(?:/|$)")


def is_windows_path(path: str) -> bool:
    """``C:\\x``, ``c:/x`` or a UNC path (``\\\\host\\share``, ``//host/share``)."""
    p = path.replace("\\", "/")
    return bool(_DRIVE.match(p)) or (p.startswith("//") and not p.startswith("///"))


def normalize(path: str) -> str:
    """Forward slashes, no trailing slash (a root stays ``/`` or ``C:/``), a Windows drive
    letter in upper case. No ``.`` / ``..`` resolving (see :func:`clean`)."""
    p = path.replace("\\", "/")
    if _DRIVE.match(p):
        p = p[0].upper() + p[1:]
    if len(p) > 1 and not re.fullmatch(r"[A-Za-z]:/", p):
        p = p.rstrip("/") or "/"
    return p


def clean(path: str) -> str:
    """:func:`normalize` and resolve ``.`` / ``..`` (lexically: nothing is touched on disk)."""
    p = normalize(path)
    prefix = ""
    rest = p
    if _DRIVE.match(p):
        prefix, rest = p[:2], p[2:]
    elif p.startswith("//") and not p.startswith("///"):
        parts = p[2:].split("/", 2)
        prefix = "//" + "/".join(parts[:2])
        rest = "/" + parts[2] if len(parts) > 2 else ""
    out: list[str] = []
    for part in rest.split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            if out:
                out.pop()
            continue
        out.append(part)
    absolute = rest.startswith("/") or bool(prefix)
    return prefix + ("/" if absolute else "") + "/".join(out) if (out or prefix) else "/"


def path_to_uri(path: str) -> str:
    """``/srv/app/a.php`` -> ``file:///srv/app/a.php``; ``C:\\app\\a.php`` ->
    ``file:///C:/app/a.php``; ``\\\\host\\share\\a.php`` -> ``file://host/share/a.php``."""
    p = path.replace("\\", "/")
    if _DRIVE.match(p):
        return "file:///" + p[:2] + quote(p[2:])
    if p.startswith("//") and not p.startswith("///"):
        return "file:" + quote(p)
    return "file://" + quote(p)


def uri_to_path(uri: str) -> str:
    """The remote path of a ``file://`` URI (forward slashes; a Windows drive without the
    leading slash); other URIs (``dbgp://``, ``xdebug://``) unchanged."""
    try:
        parts = urlsplit(uri)
    except ValueError:  # "file://[::1": not a URI at all
        return uri
    if parts.scheme.lower() != "file":
        return uri
    path = unquote(parts.path)
    if parts.netloc and parts.netloc.lower() != "localhost":
        return f"//{parts.netloc}{path}"
    if re.match(r"^/[A-Za-z]:", path):
        return path[1:]
    return path


def native(path: str) -> str:
    """``path`` the way this machine writes it (backslashes on Windows)."""
    return path.replace("/", "\\") if os.sep == "\\" else path


def _fold(path: str) -> str:
    return path.lower() if is_windows_path(path) or os.sep == "\\" else path


def contains(root: str, path: str) -> bool:
    """``path`` is ``root`` or lies inside it (both :func:`clean`; case ignored for Windows
    paths and on a Windows machine)."""
    a, b = _fold(path), _fold(root)
    return a == b or a.startswith(b if b.endswith("/") else b + "/")


@dataclass(frozen=True, slots=True)
class PathMap:
    """Where the debuggee's folders are on this machine: ``pairs`` are ``(remote root, local
    root)``, the longest matching root wins."""

    pairs: tuple[tuple[str, str], ...] = ()

    @staticmethod
    def from_launch(value: object) -> PathMap:
        """``{remote: local}`` (as in VS Code's PHP Debug) or ``[{"localRoot": ...,
        "remoteRoot": ...}]`` (as for Python); anything else maps nothing."""
        pairs: list[tuple[str, str]] = []
        if isinstance(value, dict):
            pairs = [(str(r), str(lo)) for r, lo in value.items() if r and lo]
        elif isinstance(value, list):
            for m in value:
                if isinstance(m, dict) and m.get("localRoot") and m.get("remoteRoot"):
                    pairs.append((str(m["remoteRoot"]), str(m["localRoot"])))
        cleaned = [(clean(r), clean(lo)) for r, lo in pairs]
        return PathMap(tuple(sorted(cleaned, key=lambda p: -len(p[0]))))

    @property
    def local_roots(self) -> tuple[str, ...]:
        return tuple(lo for _, lo in self.pairs)

    def to_local(self, remote: str) -> str:
        """The local file of a path the script reported (``..`` resolved: a script cannot
        climb out of a mapped root)."""
        r = clean(remote)
        for remote_root, local_root in self.pairs:
            if contains(remote_root, r):
                return native(clean(local_root + r[len(remote_root) :]))
        return native(r) if is_windows_path(r) else r

    def to_remote(self, local: str) -> str:
        """The path the script knows a local file by."""
        lo = clean(local)
        for remote_root, local_root in sorted(self.pairs, key=lambda p: -len(p[1])):
            if contains(local_root, lo):
                return remote_root + lo[len(local_root) :]
        return lo


def is_inside(path: str, roots: Iterable[str]) -> bool:
    """Is the local ``path`` inside one of ``roots`` (the project, the working folder, the
    script's folder, the mapped local folders)? What the debuggee names is opened as a tab
    only then; with no root at all nothing is."""
    p = clean(path)
    return any(contains(clean(r), p) for r in roots if r)
