"""DBGp, the protocol of Xdebug (https://xdebug.org/docs/dbgp), without any I/O: packet
framing, command lines and the value of a ``<property>``.

Xdebug connects to the IDE and sends ``<length> NUL <xml> NUL`` packets; the IDE answers with
command lines ``name -i <transaction> -a value ... [-- base64(data)] NUL``. Every command gets
one ``<response>`` with the same ``transaction_id`` - for ``run`` and the step commands only
when the script stops again.

Anything that can reach the port can send bytes, so the parser trusts nothing: a length
prefix is a short decimal number, a packet is at most :data:`MAX_PACKET_BYTES`, a packet with a
DTD is refused, and every violation raises :class:`ProtocolError` (the caller drops the
connection) instead of being buffered or guessed at.
"""

from __future__ import annotations

import base64
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass

_NS = re.compile(r"^\{[^}]*\}")
_PROLOG = re.compile(rb"^\s*<\?xml[^>]*\?>")

#: the largest packet taken from a peer. Measured with real Xdebug 3.5: ``context_get`` of 500
#: locals of 50 000 characters each, at ``max_data`` 8192, is 6.6 MB (ElementTree needs 2.4 x
#: that); packets of ordinary frames are a few KB. The adapter asks for ``max_data`` 2048, which
#: keeps even that case below the limit. Well under the 16 MB promised publicly.
MAX_PACKET_BYTES = 4 * 1024 * 1024
#: elements in one packet (ElementTree needs a few hundred bytes for each: 100 000 is ~30 MB)
MAX_ELEMENTS = 100_000
#: bytes buffered for all connections of a session together
MAX_BUFFERED_BYTES = 32 * 1024 * 1024
#: a length prefix is a short decimal number
MAX_LENGTH_DIGITS = 9


class DbgpError(Exception):
    """An ``<error>`` response."""

    def __init__(self, code: int, message: str) -> None:
        super().__init__(message or f"DBGp error {code}")
        self.code = code


class ProtocolError(Exception):
    """The peer does not speak DBGp (or sends more than allowed): drop the connection."""


class PacketTooLarge(ProtocolError):
    """The peer announced (or sent) more than :data:`MAX_PACKET_BYTES`."""


def _strip_namespaces(el: ET.Element) -> ET.Element:
    for node in el.iter():
        node.tag = _NS.sub("", node.tag)
        for key in [k for k in node.attrib if k.startswith("{")]:
            node.attrib[_NS.sub("", key)] = node.attrib.pop(key)
    return el


class Budget:
    """The bytes the parsers of all connections of a session hold at once."""

    def __init__(self, limit: int = MAX_BUFFERED_BYTES) -> None:
        self.limit = limit
        self.used = 0


class PacketParser:
    """Splits the byte stream from Xdebug into XML elements (namespaces removed). The buffer
    never holds more than one packet of at most :data:`MAX_PACKET_BYTES` plus its framing, and
    all parsers sharing a :class:`Budget` together no more than its limit."""

    def __init__(self, budget: Budget | None = None) -> None:
        self._buf = bytearray()
        self._budget = budget
        self._held = 0

    def feed(self, data: bytes) -> list[ET.Element]:
        self._buf += data
        try:
            self._account()
            return self._split()
        finally:
            self._account(force=True)

    def release(self) -> None:
        """The connection is over: give its bytes back to the budget."""
        self._buf.clear()
        self._account(force=True)

    def _account(self, force: bool = False) -> None:
        if self._budget is None:
            return
        self._budget.used += len(self._buf) - self._held
        self._held = len(self._buf)
        if not force and self._budget.used > self._budget.limit:
            self._fail(PacketTooLarge("too much data from Xdebug connections at once"))

    def _split(self) -> list[ET.Element]:
        out: list[ET.Element] = []
        while True:
            first = self._buf.find(b"\0")
            if first < 0:
                if len(self._buf) > MAX_LENGTH_DIGITS:  # no length prefix is this long
                    self._fail(ProtocolError("no packet length in the stream"))
                if not self._buf.isdigit() and self._buf:
                    self._fail(ProtocolError("a packet does not start with its length"))
                return out
            prefix = bytes(self._buf[:first])
            if not prefix.isdigit() or first > MAX_LENGTH_DIGITS:
                self._fail(ProtocolError("a packet does not start with its length"))
            length = int(prefix)
            if length > MAX_PACKET_BYTES:
                self._fail(PacketTooLarge(f"a packet of {length} bytes"))
            end = first + 1 + length
            if len(self._buf) < end + 1:
                return out
            if self._buf[end] != 0:
                self._fail(ProtocolError("a packet is not as long as it says"))
            body = bytes(self._buf[first + 1 : end])
            del self._buf[: end + 1]
            out.append(_parse(body))

    def _fail(self, error: ProtocolError) -> None:
        self._buf.clear()
        raise error


def _parse(body: bytes) -> ET.Element:
    # Xdebug never sends a DTD; entity declarations are how XML bombs are made
    if b"<!DOCTYPE" in body or b"<!ENTITY" in body:
        raise ProtocolError("a packet with a DTD")
    if body.count(b"<") > MAX_ELEMENTS:
        raise PacketTooLarge("a packet with too many elements")
    # the prolog says iso-8859-1, but PHP's strings (messages, values) arrive as UTF-8:
    # drop the declaration and read the bytes as UTF-8 (invalid bytes become U+FFFD)
    body = _PROLOG.sub(b"", body, count=1).decode("utf-8", "replace").encode("utf-8")
    try:
        return _strip_namespaces(ET.fromstring(body))
    except ET.ParseError:
        raise ProtocolError("a packet that is not XML") from None


def _arg(value: object) -> str:
    text = str(value)
    if text and not re.search(r'[\s"\\\0]', text):
        return text
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"').replace("\0", "\\0") + '"'


def command(
    name: str, transaction: int, args: dict[str, object] | None = None, data: str = ""
) -> bytes:
    """One command line: ``args`` maps a flag letter to its value (``None`` values are left
    out), ``data`` goes base64 encoded after ``--``."""
    parts = [name, "-i", str(transaction)]
    for flag, value in (args or {}).items():
        if value is not None:
            parts += [f"-{flag}", _arg(value)]
    line = " ".join(parts)
    if data:
        line += " -- " + base64.b64encode(data.encode("utf-8")).decode("ascii")
    return line.encode("utf-8") + b"\0"


def check(response: ET.Element) -> ET.Element:
    """``response``, or :class:`DbgpError` when it carries an ``<error>``."""
    err = response.find("error")
    if err is not None:
        try:
            code = int(err.get("code", "0") or 0)
        except ValueError:
            code = 0
        raise DbgpError(code, (err.findtext("message") or "").strip())
    return response


def text_of(el: ET.Element) -> str:
    """The text of an element, decoded when ``encoding="base64"``."""
    raw = el.text or ""
    if el.get("encoding") == "base64":
        try:
            return base64.b64decode(raw).decode("utf-8", "replace")
        except ValueError:
            return raw
    return raw


def _int(value: str | None) -> int:
    try:
        return int(value or "0")
    except ValueError:
        return 0


@dataclass(frozen=True, slots=True)
class Property:
    """A PHP value as the debugger shows it."""

    name: str
    fullname: str
    type: str  # the DAP "type": int, string, array, the class name ...
    value: str
    children: int  # how many child properties it has (0: a scalar)
    inline: tuple[Property, ...] = ()  # the children Xdebug already sent
    page_size: int = 0


def _child_text(el: ET.Element, tag: str) -> str | None:
    child = el.find(tag)
    return text_of(child) if child is not None else None


#: nesting deeper than this is cut (Xdebug sends ``max_depth`` levels, 1 by default)
MAX_NESTING = 32


def parse_property(el: ET.Element, _depth: int = 0) -> Property:
    """A ``<property>`` (also in Xdebug's extended form, with name / value as child tags)."""
    name = el.get("name") or _child_text(el, "name") or ""
    fullname = el.get("fullname") or _child_text(el, "fullname") or name
    kind = el.get("type", "")
    classname = el.get("classname") or _child_text(el, "classname") or ""
    count = _int(el.get("numchildren")) if el.get("children") == "1" else 0
    value_el = el.find("value")
    raw = text_of(value_el) if value_el is not None else text_of(el)
    if kind == "string":
        value = '"' + raw.replace("\\", "\\\\").replace('"', '\\"') + '"'
    elif kind == "bool":
        value = "true" if raw == "1" else "false"
    elif kind == "null":
        value = "null"
    elif kind == "uninitialized":
        value = "uninitialized"
    elif kind == "array":
        value = f"array({el.get('numchildren', '0')})"
    elif kind == "object":
        value = classname or "object"
    elif kind == "resource":
        value = raw or "resource"
    else:
        value = raw
    inline = (
        tuple(parse_property(c, _depth + 1) for c in el.findall("property"))
        if _depth < MAX_NESTING
        else ()
    )
    return Property(
        name=name,
        fullname=fullname,
        type=classname if kind == "object" and classname else kind,
        value=value,
        children=count,
        inline=inline,
        page_size=_int(el.get("pagesize")),
    )
