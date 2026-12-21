"""Files and the script URLs of the inspector (``file:///C:/dir/a%20b.js``)."""

from __future__ import annotations

import os
import re
from urllib.parse import quote, unquote, urlsplit

_PLAIN = re.compile(r"[A-Za-z0-9_./-]")


def file_url(path: str) -> str:
    """The URL Node gives a script at ``path``."""
    p = path.replace("\\", "/")
    if re.match(r"^[A-Za-z]:/", p):
        return "file:///" + p[:2] + quote(p[2:])
    if p.startswith("//"):  # UNC
        return "file:" + quote(p)
    return "file://" + quote(p) if p.startswith("/") else path


def _piece(char: str) -> str:
    """A regex for one character of a path inside a URL: itself, or its percent-encoded UTF-8
    (Node leaves ``( ) ! '`` alone and encodes a space, ``#``, ``%`` and non-ASCII; the hex
    digits come in either case)."""
    if _PLAIN.match(char):
        return re.escape(char)
    encoded = "".join(
        "%" + "".join(f"[{h.lower()}{h.upper()}]" if h.isalpha() else h for h in f"{b:02X}")
        for b in char.encode("utf-8")
    )
    return f"(?:{re.escape(char)}|{encoded})"


def url_pattern(path: str) -> str:
    """A regex (JavaScript syntax) matching the URLs of the script at ``path`` however Node
    spelled them; on Windows the case of the letters is free (Node keeps the case the script was
    started with)."""
    url = file_url(path)
    windows = re.match(r"^file:///[A-Za-z]:", url) is not None
    if windows:
        drive = url[8]
        body = "".join(
            f"[{c.lower()}{c.upper()}]" if c.isascii() and c.isalpha() else _piece(c)
            for c in unquote(url[10:])
        )
        return f"^file:///[{drive.lower()}{drive.upper()}]:{body}$"
    prefix = "file://"
    body = "".join(_piece(c) for c in unquote(url[len(prefix) :]))
    return "^" + re.escape(prefix) + body + "$"


def url_to_path(url: str) -> str | None:
    """The file of a script URL (``None``: Node's own modules, ``eval`` …)."""
    parts = urlsplit(url)
    if parts.scheme != "file":
        return url if os.path.isabs(url) else None
    path = unquote(parts.path)
    if re.match(r"^/[A-Za-z]:", path):
        return path[1:].replace("/", "\\")
    return path
