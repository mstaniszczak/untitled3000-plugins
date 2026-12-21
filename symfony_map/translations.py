"""Symfony translations: where a message key is defined.

``{{ 'module.invites.dates'|trans }}``, ``$translator->trans('module.invites.dates')``,
``t('…')``, ``new TranslatableMessage('…')`` — and any other string that is a key of a
translation file (a form ``'label' => 'user.name'``) — open the key in the project's
translation files: every folder named ``translations`` (the default ``translations/``,
bundles' ``Resources/translations``), files ``<domain>.<locale>.<ext>``:

* YAML — nested keys (``module:`` / ``invites:`` / ``dates:``), flat dotted keys
  (``module.invites.dates:``) and any mix of the two (``module.invites:`` / ``dates:``);
* XLIFF 1.2 / 2.0 — ``<trans-unit resname="…">`` / ``id``, ``<unit name="…">``,
  ``<source>…</source>``;
* PHP (``return ['module' => ['invites' => […]]]``) and JSON — nested or flat.

One location per file that has the key (one per locale and domain): several → the editor
shows a list titled ``messages.pl — the text``. A domain given in the call
(``|trans({}, 'admin')``, ``trans('k', [], 'admin')``, ``{% trans_default_domain %}``)
puts that domain's files first.
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable

from . import php
from .index import Location, ProjectIndex, location

EXTS = (".yaml", ".yml", ".xlf", ".xliff", ".php", ".json")
TITLE_MAX = 60
CONTEXT = 200  # characters before / after a string that decide what it is
MAX_DEPTH = 64  # nesting of a PHP / JSON translation file that is read
_KEY_LIKE = re.compile(r"[\w\-]+(?:\.[\w\-]+)+")

#: ``(offset of the key in the file, end, the text when it is on the same line)``
type Keys = dict[str, tuple[int, int, str]]


def looks_like_key(value: str) -> bool:
    """A dotted identifier (``user.form.name``): worth a look in the translation files
    even without ``trans`` next to it."""
    return _KEY_LIKE.fullmatch(value) is not None


# -- YAML -----------------------------------------------------------------------------------------
def _yaml_key(line: str) -> tuple[str, int, str] | None:
    """``(key, column of the key, value)`` of a ``key: value`` line (None: not one). A plain
    pass over the line: a pattern with a lazy run before ``:`` is quadratic on spaces."""
    i = len(line) - len(line.lstrip(" "))
    rest = line[i:]
    if not rest:
        return None
    first = rest[0]
    if first in "'\"":
        end = rest.find(first, 1)
        if end < 0:
            return None
        key, col, after = rest[1:end], i + 1, rest[end + 1 :].lstrip(" \t")
        if not after.startswith(":"):
            return None
        tail = after[1:]
    else:
        if first in " \t'\"#-:&*!|>{[" or first.isspace():
            return None
        stop = min((k for k in (rest.find(":"), rest.find("#")) if k >= 0), default=-1)
        if stop < 0 or rest[stop] == "#":
            return None
        key, col, tail = rest[:stop].strip(), i, rest[stop + 1 :]
    if tail and tail[0] not in " \t":
        return None
    return key, col, tail.lstrip(" \t")


def _closes(text: str, quote: str) -> bool:
    """Does the quoted scalar opened with ``quote`` end in ``text``? (``''`` and ``\\"``
    are escapes, not the end)"""
    i = 0
    while i < len(text):
        ch = text[i]
        if quote == '"' and ch == "\\":
            i += 2
            continue
        if ch == quote:
            if quote == "'" and text[i + 1 : i + 2] == "'":
                i += 2
                continue
            return True
        i += 1
    return False


def yaml_keys(text: str) -> Keys:
    """Every key path of a YAML mapping, parents joined with ``.``."""
    out: Keys = {}
    stack: list[tuple[int, str]] = []  # (indent, key path so far)
    block_indent: int | None = None  # inside a ``|`` / ``>`` block scalar deeper than this
    quote = ""  # inside a quoted value that goes on over several lines
    pos = 0
    for n, raw in enumerate(text.split("\n")):
        line = raw.rstrip("\r")
        start = pos
        pos += len(raw) + 1
        if n == 0 and line.startswith("\ufeff"):  # a byte order mark (Windows editors)
            line = " " + line[1:]  # keeps the offsets; no key is indented at the top
            if _yaml_key(line[1:]) is not None:
                line = line[1:]
                start += 1
        if quote:
            if _closes(line, quote):
                quote = ""
            continue
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        indent = len(line) - len(line.lstrip(" "))
        if block_indent is not None:
            if indent > block_indent:
                continue
            block_indent = None
        found = _yaml_key(line)
        if found is None:
            continue
        key, col, raw_value = found
        while stack and stack[-1][0] >= indent:
            stack.pop()
        path = f"{stack[-1][1]}.{key}" if stack else key
        value = raw_value.strip()
        if value[:1] in ("|", ">"):
            block_indent = indent
            value = ""
        if not value or value.startswith("#"):
            stack.append((indent, path))
            value = ""
        elif value[0] in "'\"" and not _closes(value[1:], value[0]):
            quote = value[0]
        a = start + col
        out.setdefault(path, (a, a + len(key), value.strip("'\"")))
    return out


# -- PHP arrays, JSON -----------------------------------------------------------------------------
_NEXT = re.compile(r"""['"\[{\]})(:/#=a]""")


def nested_keys(text: str) -> Keys:
    """Key paths of nested PHP arrays (``'a' => ['b' => 'x']``) or JSON objects. One pass: a
    string or a comment that is not closed runs to the end of the text (no pattern is tried
    again from every quote)."""
    out: Keys = {}
    stack: list[str | None] = []  # the key each open bracket belongs to (None: not a key's)
    pending: tuple[str, int, int] | None = None  # a string that may turn out to be a key
    key: tuple[str, int, int] | None = None  # the key whose value comes next

    def path_of(name: str) -> str:
        return ".".join([s for s in stack if s] + [name])

    n = len(text)
    last_close = text.rfind("*/")
    i = 0
    while i < n:
        m = _NEXT.search(text, i)
        if m is None:
            break
        i = m.start()
        c = text[i]
        if c in "'\"":
            end = php.string_end(text, i)
            if end < 0:
                break
            raw = text[i + 1 : end - 1]
            if key is not None:  # a string value: 'key' => 'text'
                out.setdefault(path_of(key[0]), (key[1], key[2], raw))
                key = None
            pending = (raw, i + 1, end - 1)
            i = end
        elif c == "/":
            if text.startswith("/*", i):
                if last_close < i + 2:
                    break
                i = text.find("*/", i + 2) + 2
            elif text.startswith("//", i):
                nl = text.find("\n", i)
                i = n if nl < 0 else nl
            else:
                i += 1
        elif c == "#":
            nl = text.find("\n", i)
            i = n if nl < 0 else nl
        elif c == "=":
            if text.startswith("=>", i):
                key, pending = pending, None
                i += 2
            else:
                i += 1
        elif c == ":":
            key, pending = pending, None
            i += 1
        elif c == "a":
            word = text.startswith("array", i) and (
                i == 0 or not (text[i - 1].isalnum() or text[i - 1] == "_")
            )
            j = i + 5
            while word and j < n and text[j] in " \t\r\n":
                j += 1
            if word and j < n and text[j] == "(":
                if len(stack) >= MAX_DEPTH:
                    return out
                if key is not None:
                    out.setdefault(path_of(key[0]), (key[1], key[2], ""))
                    stack.append(key[0])
                else:
                    stack.append(None)
                key = pending = None
                i = j + 1
            else:
                i += 1
        elif c in "[{":
            if len(stack) >= MAX_DEPTH:
                return out  # not a translation file
            if key is not None:
                out.setdefault(path_of(key[0]), (key[1], key[2], ""))
                stack.append(key[0])
            else:
                stack.append(None)
            key = pending = None
            i += 1
        elif c == "(":
            stack.append(None)  # a call's parentheses close with ``)`` too
            key = pending = None
            i += 1
            if len(stack) > MAX_DEPTH:
                return out
        else:  # a closing bracket
            if stack:
                stack.pop()
            key = pending = None
            i += 1
    return out


# -- XLIFF ----------------------------------------------------------------------------------------
_XLIFF_OPEN = re.compile(r"<(trans-unit|unit)\b")
UNIT_ATTRS_MAX = 2000
UNIT_BODY_MAX = 4000  # a unit longer than this is not read
_XLIFF_ATTR = re.compile(r"""(?<![\w-])(resname|name|id)\s*=\s*(['"])([^'"]*?)\2""")
_XLIFF_SOURCE = re.compile(r"<source\b[^>]{0,200}>(.*?)</source>", re.S)
_XLIFF_TARGET = re.compile(r"<target\b[^>]{0,200}>(.*?)</target>", re.S)


def _unxml(s: str) -> str:
    for a, b in (("&lt;", "<"), ("&gt;", ">"), ("&quot;", '"'), ("&apos;", "'"), ("&amp;", "&")):
        s = s.replace(a, b)
    return s


def _units(text: str) -> list[tuple[int, str, int, str]]:
    """``(start of the attributes, attributes, start of the body, body)`` of each unit.
    Bounded searches: a unit that does not close in :data:`UNIT_BODY_MAX` characters, or has
    no end of tag in :data:`UNIT_ATTRS_MAX`, is skipped, and the text goes on after its tag."""
    out = []
    ends = {"trans-unit": text.rfind("</trans-unit>"), "unit": text.rfind("</unit>")}
    pos = 0
    while (m := _XLIFF_OPEN.search(text, pos)) is not None:
        pos = m.end()
        tag = m.group(1)
        if ends[tag] < pos:
            continue
        gt = text.find(">", pos, pos + UNIT_ATTRS_MAX)
        if gt < 0:
            continue
        close = text.find(f"</{tag}>", gt + 1, gt + 1 + UNIT_BODY_MAX)
        if close < 0:
            continue
        out.append((pos, text[pos:gt], gt + 1, text[gt + 1 : close]))
        pos = close
    return out


def xliff_keys(text: str) -> Keys:
    out: Keys = {}
    for attrs_at, attrs_text, body_at, body in _units(text):
        target = _XLIFF_TARGET.search(body)
        value = " ".join(_unxml(target.group(1)).split()) if target else ""
        names: list[tuple[str, int, int]] = []
        attrs = {a.group(1): a for a in _XLIFF_ATTR.finditer(attrs_text)}
        for attr in ("resname", "name", "id"):  # the key: resname / name, else the id
            a = attrs.get(attr)
            if a is not None:
                at = attrs_at + a.start(3)
                names.append((_unxml(a.group(3)), at, at + len(a.group(3))))
        src = _XLIFF_SOURCE.search(body)
        if src is not None:
            at = body_at + src.start(1)
            names.append((_unxml(src.group(1)).strip(), at, at + len(src.group(1))))
        for name, a, b in names:
            out.setdefault(name, (a, b, value))
    return out


# -- files ----------------------------------------------------------------------------------------
def _parser(path: str) -> Callable[[str], Keys]:
    low = path.lower()
    if low.endswith((".yaml", ".yml")):
        return yaml_keys
    if low.endswith((".xlf", ".xliff")):
        return xliff_keys
    return nested_keys


def translation_files(index: ProjectIndex) -> list[str]:
    """Files in a folder named ``translations`` (anywhere in the project, not ``vendor``)."""
    out = []
    for f in index.files(EXTS):
        parts = f.replace("\\", "/").split("/")
        if "translations" in parts[:-1] or "Translations" in parts[:-1]:
            out.append(f)
    return out


def _domain_locale(path: str) -> tuple[str, str]:
    """``messages+intl-icu.pl.yaml`` → ("messages", "pl")."""
    parts = os.path.basename(path).split(".")
    if len(parts) >= 3:
        return ".".join(parts[:-2]).split("+")[0], parts[-2]
    return parts[0], ""


def key_definitions(index: ProjectIndex, key: str, domain: str | None = None) -> list[Location]:
    """Where the message ``key`` is defined: one location per translation file that has it
    (the files of ``domain`` first, then by domain and locale)."""
    key = key.strip()
    if not key:
        return []
    last = key.rsplit(".", 1)[-1]
    found: list[tuple[tuple[int, str, str], Location]] = []
    for f in translation_files(index):
        text = index.read(f)
        if text is None or last not in text:
            continue
        keys = index.memo("translation-keys", f, _parser(f)) or {}
        hit = keys.get(key)
        if hit is None:
            continue
        a, b, value = hit
        dom, locale = _domain_locale(f)
        label = f"{dom}.{locale}" if locale else dom
        if value:
            shown = value if len(value) <= TITLE_MAX else value[: TITLE_MAX - 1] + "…"
            label = f"{label} — {shown}"
        order = (0 if domain and dom == domain else 1, dom, locale)
        found.append((order, location(f, text, a, b, label)))
    found.sort(key=lambda item: item[0])
    return [loc for _, loc in found]


# -- the call around a string ---------------------------------------------------------------------
_TWIG_TRANS_AFTER = re.compile(r"""\s*\|\s*trans\b(?:\s*\(\s*(?P<args>[^)]*)\))?""")
_TRANS_CALL_BEFORE = re.compile(
    r"(?:->\s*trans|\bt|\btrans|\bTranslatableMessage|\b__|\b_)\s*\(\s*$"
)
_DEFAULT_DOMAIN = re.compile(r"""\{%-?\s*trans_default_domain\s+(['"])([^'"]+)\1""")
_STRING = re.compile(r"""(['"])((?:(?!\1)[^\\\n]|\\.)*)\1""")


def is_trans_call(before: str) -> bool:
    """``before`` (the text up to a string's opening quote) ends in ``->trans(``, ``t(``,
    ``new TranslatableMessage(``."""
    return _TRANS_CALL_BEFORE.search(before[-CONTEXT:]) is not None


def twig_domain(text: str, after: str) -> str | None:
    """The domain of ``'key'|trans({…}, 'domain')`` (``after``: the text following the
    string's closing quote), else the template's ``{% trans_default_domain %}``."""
    m = _TWIG_TRANS_AFTER.match(after)
    if m is not None and m.group("args"):
        args = re.sub(r"\{[^{}]*\}", "{}", m.group("args"))  # the parameters map
        parts = [p.strip() for p in args.split(",")]
        if len(parts) >= 2:
            s = _STRING.fullmatch(parts[1])
            if s is not None:
                return s.group(2)
    d = _DEFAULT_DOMAIN.search(text)
    return d.group(2) if d is not None else None


def is_twig_trans(after: str) -> bool:
    return _TWIG_TRANS_AFTER.match(after) is not None


def php_domain(after: str) -> str | None:
    """The third argument of ``trans('key', [...], 'domain')`` (``after``: the text
    following the key's closing quote)."""
    m = re.match(r"""\s*,\s*(?:\[[^\]]*\]|array\([^)]*\)|\$\w+)\s*,\s*(['"])([^'"]+)\1""", after)
    return m.group(2) if m is not None else None
