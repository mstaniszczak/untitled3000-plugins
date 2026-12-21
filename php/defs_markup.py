"""HTML, Twig and the markup of PHP files: what an attribute value points at.

* ``class="btn btn-primary"`` (also ``:class``, ``className``, ``class:list``) → the CSS
  rule of that class, ``id="main"`` → ``#main``: the open file's ``<style>`` blocks first,
  then the project's stylesheets (``.css``, ``.scss``, ``.sass``, ``.less``; not minified
  files or ``public/build``). SCSS / Less nesting is followed, so ``.btn { &-primary {} }``
  defines ``.btn-primary``;
* ``onclick="save()"`` and any other ``on…`` attribute → the JavaScript function (``function
  name(``, ``const name = () =>``, ``name(…) {`` …): the open file first, then the project's
  scripts (``assets/`` first);
* ``<link href="…">`` / ``<script src="…">`` / ``<img src="…">`` with a relative path →
  the file.

Only the *targets* in stylesheets and scripts are found here; going from inside a stylesheet
or a script to its own definitions belongs to the packs of those languages.
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable
from itertools import islice

from .defs_index import Index, Location, blank, location, same_path, token_at

STYLE_EXTS = (".css", ".scss", ".sass", ".less")
SCRIPT_EXTS = (".js", ".mjs", ".cjs", ".jsx", ".ts", ".mts", ".cts", ".tsx", ".vue")
MAX_PARENT_SELECTORS = 40  # of a nested rule (a long selector list times its children)
MAX_RESULTS = 60
TAG_WINDOW = 4000  # characters of a tag looked at around the caret

_ATTR = re.compile(r"""([\w:@.\-]{1,60})\s{0,20}=\s{0,20}(?:"([^"]*)"|'([^']*)')""", re.S)
_CLASS_CHARS = r"\w\-:/@.\[\]%!"
_CLASS_ATTRS = frozenset(
    {"class", ":class", "classname", "class:list", "v-bind:class", "ngclass", "[ngclass]"}
)


def attribute_at(text: str, offset: int) -> tuple[str, int, int] | None:
    """``(attribute name, value start, value end)`` of the attribute value containing
    ``offset`` inside an HTML tag."""
    lt = text.rfind("<", max(0, offset - TAG_WINDOW), offset)
    if lt < 0:
        return None
    gt = text.rfind(">", lt, offset)
    # a ``>`` inside a Twig expression or an attribute value does not close the tag
    if gt >= 0 and not _inside_quotes(text, lt, gt):
        return None
    limit = min(len(text), offset + TAG_WINDOW)
    end = text.find(">", offset, limit)
    while end >= 0 and _inside_quotes(text, lt, end):
        end = text.find(">", end + 1, limit)
    if end < 0:
        end = limit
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


def _inside_element(text: str, offset: int, tag: str) -> bool:
    """Is ``offset`` in the content of a ``<tag>`` element?"""
    low = text[max(0, offset - 200_000) : offset].lower()
    open_at = low.rfind("<" + tag)
    if open_at < 0:
        return False
    close = low.find("</" + tag, open_at)
    gt = low.find(">", open_at)
    return close < 0 and gt >= 0


# -- the entry point ------------------------------------------------------------------------------
def definitions(
    index: Index, path: str, text: str, offset: int, syntax: str = "html"
) -> list[Location]:
    if _inside_element(text, offset, "style") or _inside_element(text, offset, "script"):
        return []
    attr = attribute_at(text, offset)
    if attr is None:
        return []
    name, va, vb = attr
    value = text[va:vb]
    rel = offset - va
    if name in _CLASS_ATTRS:
        tok = token_at(value, rel, _CLASS_CHARS)
        if tok is None:
            return []
        cls = value[tok[0] : tok[1]].strip(".:")
        if not cls or "{" in cls or "}" in cls:
            return []
        return class_definitions(index, path, text, cls)
    if name == "id":
        tok = token_at(value, rel, r"\w\-")
        return id_definitions(index, path, text, value[tok[0] : tok[1]]) if tok else []
    if (name.startswith("on") and len(name) > 2) or name.startswith(("@", "v-on:", "x-on:")):
        tok = token_at(value, rel, r"\w$")
        if tok is None:
            return []
        return function_definitions(index, path, text, value[tok[0] : tok[1]])
    if name in ("href", "src", "action", "data-src") and value and "{" not in value:
        return _file_reference(index, path, value)
    return []


def _file_reference(index: Index, path: str, value: str) -> list[Location]:
    if re.match(r"^[a-z][\w+.-]*:|^#|^//", value):
        return []
    clean = value.split("?", 1)[0].split("#", 1)[0]
    bases = [os.path.dirname(path)] if path else []
    if index.root is not None:
        bases += [os.path.join(index.root, "public"), index.root]
    for base in bases:
        p = os.path.normpath(
            os.path.join(base, clean.lstrip("/") if clean.startswith("/") else clean)
        )
        if index.contains(p) and os.path.isfile(p):
            return [Location(p, 0, 0, value)]
    return []


# -- stylesheets: the rules of a class / an id --------------------------------------------------
_LEXEMES = re.compile(
    r"""/\*.*?(?:\*/|\Z)                       # a block comment
      | (?P<line>//[^\n]*)                       # a line comment (SCSS, Less)
      | url\(\s{0,20}[^'")\s][^)\n]*\)           # an unquoted url(//host/x;y) is a value
      | "(?:[^"\\\n]|\\.)*"? | '(?:[^'\\\n]|\\.)*'?   # strings
      | \#\{[^{}\n]*\}                           # interpolation: its braces open no rule
    """,
    re.S | re.X,
)


def _clean(text: str, *, line_comments: bool = True) -> str:
    """Comments, strings and ``#{…}`` blanked — same length, same line breaks — so that
    braces, semicolons and commas inside them do not count. ``line_comments`` False for
    plain CSS, where ``//`` is not a comment."""

    def repl(m: re.Match[str]) -> str:
        if m.group("line") is not None and not line_comments:
            return "//" + _clean(m.group(0)[2:], line_comments=False)
        return blank(m)

    return _LEXEMES.sub(repl, text)


def _split_selectors(sel: str) -> list[tuple[str, int]]:
    """Top-level comma-separated parts with their offsets in ``sel``."""
    parts, depth, start = [], 0, 0
    for i, ch in enumerate(sel):
        if ch in "([":
            depth += 1
        elif ch in ")]":
            depth -= 1
        elif ch == "," and depth == 0:
            parts.append((sel[start:i], start))
            start = i + 1
    parts.append((sel[start:], start))
    return parts


_PUNCT = re.compile(r"[{};]")


def rules(text: str, *, line_comments: bool = True) -> list[tuple[str, int, int]]:
    """Every rule of a stylesheet: ``(full selector, offset of the part in the text, end)``;
    nested selectors are joined with their parents (``&`` replaced)."""
    clean = _clean(text, line_comments=line_comments)
    out: list[tuple[str, int, int]] = []
    stack: list[list[str] | None] = []  # selector lists; None for an at-rule block
    seg_start = 0
    for m in _PUNCT.finditer(clean):
        i, ch = m.start(), m.group()
        if ch == "{":
            raw = clean[seg_start:i]
            stripped = raw.strip()
            parents = next((s for s in reversed(stack) if s is not None), [""])
            if not stripped or stripped.startswith("@") or stripped.endswith(":"):
                stack.append(None)  # an at-rule (@media …) or a nested property (font: {)
            else:
                full: list[str] = []
                for part, off in _split_selectors(raw):
                    p = part.strip()
                    if not p:
                        continue
                    at = seg_start + off + (len(part) - len(part.lstrip()))
                    for parent in parents[:MAX_PARENT_SELECTORS]:
                        joined = p.replace("&", parent) if "&" in p else f"{parent} {p}".strip()
                        full.append(joined)
                        out.append((joined, at, at + len(p)))
                stack.append(full[:MAX_PARENT_SELECTORS] or None)
        elif ch == "}" and stack:
            stack.pop()
        seg_start = i + 1
    return out


def _sass_rules(text: str) -> list[tuple[str, int, int]]:
    """Indented Sass: selectors are lines without ``:`` declarations (no nesting joins)."""
    out = []
    pos = 0
    for line in text.split("\n"):
        s = line.strip()
        if (
            s
            and not s.startswith(("@", "$", "//", "+", "="))
            and (":" not in s or s.startswith(("&", ".", "#")))
        ):
            at = pos + line.index(s)
            out.append((s, at, at + len(s)))
        pos += len(line) + 1
    return out


def _selector_pattern(sigil: str, name: str) -> re.Pattern[str]:
    """Matches a selector that names ``.name`` / ``#name`` (a stylesheet escapes special
    characters: the class ``md:flex`` is written ``.md\\:flex``)."""
    escaped = re.sub(r"([^\w-])", r"\\\1", name)
    alt = re.escape(name) if escaped == name else f"(?:{re.escape(name)}|{re.escape(escaped)})"
    return re.compile(re.escape(sigil) + alt + r"(?![\w\-\\])")


def _point(text: str, start: int, end: int, sigil: str, name: str) -> tuple[int, int]:
    """The ``.name`` inside a raw selector part, else the ``&`` that builds it."""
    raw = text[start:end]
    i = raw.find(sigil + name)
    if i >= 0:
        return start + i + 1, start + i + 1 + len(name)
    j = raw.find("&")
    if j >= 0:
        k = j + 1
        while k < len(raw) and re.match(r"[\w\-]", raw[k]):
            k += 1
        return start + j, start + k
    return start, end


def _style_blocks(text: str) -> list[tuple[int, int]]:
    return [
        (m.start(1), m.end(1))
        for m in re.finditer(r"<style\b[^>]{0,2000}>(.*?)(?:</style|\Z)", text, re.S | re.I)
    ]


def _stylesheets(index: Index) -> list[str]:
    files = [f for f in index.files(STYLE_EXTS) if not f.endswith((".min.css", ".map"))]
    if index.root is None:
        return files
    assets = os.path.join(index.root, "assets") + os.sep
    return sorted(files, key=lambda f: (not f.startswith(assets), f))


def _build_rules(path: str) -> Callable[[str], list[tuple[str, int, int]]]:
    low = path.lower()
    if low.endswith(".sass"):
        return _sass_rules
    if low.endswith(".css"):
        return lambda text: rules(text, line_comments=False)
    return rules


def _rules_of(index: Index, path: str) -> list[tuple[str, int, int]]:
    return index.memo("css-rules", path, _build_rules(path)) or []


def _selector_definitions(
    index: Index, path: str, text: str, sigil: str, name: str
) -> list[Location]:
    out: list[Location] = []
    label = f"{sigil}{name}"
    has = _selector_pattern(sigil, name).search
    tail = re.split(r"[^\w-]", name)[-1]  # a cheap test before the regex (escapes aside)
    own_ext = os.path.splitext(path)[1].lower() if path else ""
    blocks = [(0, len(text))] if own_ext in STYLE_EXTS else _style_blocks(text)
    for a, b in blocks:
        chunk = text[a:b]
        own_rules = (
            _build_rules(path)(chunk)
            if own_ext in STYLE_EXTS
            else rules(chunk, line_comments=False)
        )
        for sel, s, e in own_rules:
            if tail in sel and has(sel) is not None:
                p, _q = _point(chunk, s, e, sigil, name)
                out.append(location(path, text, a + p, f"{label} — {sel.strip()}"))
                if len(out) >= MAX_RESULTS:
                    return _dedupe(out)
    for f in _stylesheets(index):
        if path and same_path(f, path):
            continue
        ftext = index.read(f)
        if ftext is None:
            continue
        probe = name.split("-")[0] if sigil == "." else name
        if probe not in ftext and "&" not in ftext:
            continue
        for sel, s, e in _rules_of(index, f):
            if tail in sel and has(sel) is not None:
                p, _q = _point(ftext, s, e, sigil, name)
                out.append(location(f, ftext, p, f"{label} — {sel.strip()}"))
                if len(out) >= MAX_RESULTS:
                    return _dedupe(out)
    return _dedupe(out)


def _dedupe(locs: list[Location]) -> list[Location]:
    seen: set[tuple[str, int]] = set()
    out: list[Location] = []
    for loc in locs:
        key = (loc.path, loc.line)
        if key not in seen:
            seen.add(key)
            out.append(loc)
    return out


def class_definitions(index: Index, path: str, text: str, name: str) -> list[Location]:
    return _selector_definitions(index, path, text, ".", name)


def id_definitions(index: Index, path: str, text: str, name: str) -> list[Location]:
    return _selector_definitions(index, path, text, "#", name)


# -- scripts: a function by name ------------------------------------------------------------------
_NOT_METHODS = frozenset(
    ("if", "for", "while", "switch", "catch", "function", "return", "typeof", "new", "else", "do")
)


def _patterns(name: str) -> list[re.Pattern[str]]:
    n = re.escape(name)
    return [
        re.compile(r"\bfunction\s{0,10}\*?\s{0,10}(" + n + r")\s{0,10}[(<]"),
        re.compile(
            r"\b(?:const|let|var)\s{1,10}(" + n + r")\s{0,10}(?::[^=\n]{1,100})?=\s{0,10}"
            r"(?:async\s{1,10})?(?:function\b|\([^)\n]{0,200}\)\s{0,10}(?::\s{0,10}[^=\n]{1,100})?=>"
            r"|[\w$]{1,100}\s{0,10}=>)"
        ),
        re.compile(
            r"(?m)^[ \t]*(?:(?:public|private|protected|static|async|get|set|override)[ \t]+){0,4}("
            + n
            + r")[ \t]{0,10}\([^)\n]{0,200}\)[ \t]{0,10}(?::[^{\n]{1,100})?\{"
        ),
        re.compile(
            r"\b("
            + n
            + r")\s{0,10}:\s{0,10}(?:async\s{1,10})?(?:function\b|\([^)\n]{0,200}\)\s{0,10}=>)"
        ),
        re.compile(r"\b(?:window|globalThis|self|exports|module\.exports)\.(" + n + r")\s{0,10}="),
        re.compile(r"\.prototype\.(" + n + r")\s{0,10}="),
        re.compile(r"\bclass\s{1,10}(" + n + r")\b"),
    ]


def _matches(path: str, text: str, name: str) -> list[Location]:
    out = []
    for p in _patterns(name):
        for m in islice(p.finditer(text), MAX_RESULTS):  # each costs a walk over the text
            out.append(location(path, text, m.start(1), f"{name}()"))
    out.sort(key=lambda loc: (loc.line, loc.col))
    return out[:MAX_RESULTS]


def _scripts(index: Index) -> list[str]:
    files = [f for f in index.files(SCRIPT_EXTS) if not re.search(r"[.-]min\.js$|\.d\.ts$", f)]
    if index.root is None:
        return files
    assets = os.path.join(index.root, "assets") + os.sep
    return sorted(files, key=lambda f: (not f.startswith(assets), f))


def function_definitions(index: Index, path: str, text: str, name: str) -> list[Location]:
    if not name or name in _NOT_METHODS:
        return []
    own = _matches(path, text, name)
    if own:
        return own
    out: list[Location] = []
    for f in _scripts(index):
        if same_path(f, path):
            continue
        t = index.read(f)
        if t is None or name not in t:
            continue
        out += _matches(f, t, name)
        if len(out) >= 40:
            break
    return out
