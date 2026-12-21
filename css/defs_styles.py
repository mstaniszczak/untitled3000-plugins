"""Go to definition in CSS, SCSS and Less without a language server.

From a stylesheet:

* ``$variable`` (also ``vars.$variable``), ``@include name``, ``name(…)`` (a SCSS
  ``@function``), ``@extend %placeholder``, ``@extend .class``, ``var(--x)`` and a Less
  ``@variable``, ``.mixin()`` → the definition (``$variable:``, ``@mixin name``, ``@function
  name``, ``%placeholder {``, ``--x:``, ``@variable:``, ``.mixin {``);
* ``@use`` / ``@forward`` / ``@import`` / ``url(…)`` → the file.

A name is searched in the open file, then in the files it ``@use``\\ s, ``@forward``\\ s or
``@import``\\ s (partials ``_name.scss``, ``index`` files, ``~package`` and ``package`` in
``node_modules``), then in the project's stylesheets; the first place that has it answers.
``vars.$x`` looks only in the module ``vars`` stands for. A name that is not defined anywhere
(a built-in such as ``rgba(…)`` or ``map.get``) gives no answer. Sass treats ``-`` and ``_``
in names as the same; so does the search.

Files are read through :class:`~css.defs_index.Index` only (the project, after links are
resolved), an import never leaves the project, and every read checks the lookup's budget.
Comments and strings never match (the text is searched blanked, offsets unchanged).
"""

from __future__ import annotations

import os
import re

from . import scan
from .defs_index import Index, Location, location, same_path, token_at

STYLE_EXTS = (".css", ".scss", ".less")
MAX_IMPORT_DEPTH = 12
MAX_CLOSURE_FILES = 200
MAX_IMPORTS_PER_FILE = 100
MAX_RESULTS = 60
MAX_WORD = 200  # a longer name is no name
SPEC_MAX = 300

_KEYWORD = re.compile(r"@(use|forward|import)\b")
_SPEC = re.compile(
    r"""\s+(?:\([^)\n]{0,100}\)\s*)?((?:(['"])[^'"\n]{1,300}\2\s*,?\s*){1,20})(?:as\s+([\w-]+\*?|\*))?"""
)
_QUOTED = re.compile(r"""(['"])([^'"\n]+)\1""")


def line_comments_of(path: str, syntax: str) -> bool:
    """Does ``//`` start a comment in this file? Not in plain CSS."""
    ext = os.path.splitext(path)[1].lower() if path else ""
    return ext != ".css" if ext in STYLE_EXTS else syntax != "css"


def _name_regex(name: str) -> str:
    """A regex for an identifier; ``-`` and ``_`` are the same in Sass names."""
    return "".join("[-_]" if ch in "-_" else re.escape(ch) for ch in name)


# -- the files of a lookup ----------------------------------------------------------------------
def _cleaned(index: Index, path: str, active: tuple[str, str]) -> tuple[str, str] | None:
    """``(text, cleaned text)`` of a stylesheet; the open tab's own text for the open file."""
    if same_path(path, active[0]):
        text = active[1]
        return text, scan.clean(text, line_comments=line_comments_of(path, "scss"))
    text = index.read(path)
    if text is None:
        return None
    flavor = line_comments_of(path, "scss")
    cleaned = index.memo("css-clean", path, lambda t: scan.clean(t, line_comments=flavor))
    return (text, cleaned) if cleaned is not None else None


def stylesheets(index: Index, near: str) -> list[str]:
    """The project's stylesheets (not minified ones), those next to ``near`` first."""
    files = [f for f in index.files(STYLE_EXTS) if not f.endswith(".min.css")]
    here = os.path.dirname(near)
    return sorted(files, key=lambda f: (os.path.dirname(f) != here, f))


def _imports(text: str, cleaned: str) -> list[tuple[str, str, str | None]]:
    """``(keyword, spec, namespace)`` of the ``@use`` / ``@forward`` / ``@import`` of a file;
    ``namespace`` is ``as x``, ``"*"`` for ``as *``, None when not given. Keywords inside
    comments and strings do not count (they are blank in ``cleaned``)."""
    out: list[tuple[str, str, str | None]] = []
    for m in _KEYWORD.finditer(cleaned):
        sm = _SPEC.match(text, m.end())
        if sm is None:
            continue
        alias = sm.group(3)
        for q in _QUOTED.finditer(sm.group(1)):
            out.append((m.group(1), q.group(2), alias))
        if len(out) >= MAX_IMPORTS_PER_FILE:
            break
    return out


def resolve_import(
    index: Index, base_file: str, spec: str, line_comments: bool = True
) -> str | None:
    """The file of ``@use 'x'`` (``_x.scss``, ``x/_index.scss``, ``x.css``, ``~pkg/x`` or
    ``pkg/x`` in ``node_modules``), only when it is inside the project (links resolved)."""
    if (
        not spec
        or len(spec) > SPEC_MAX
        or "://" in spec
        or spec.startswith(("sass:", "//", "/", "\\", "url("))
        or os.path.isabs(spec)
        or re.match(r"[A-Za-z]:", spec)
    ):
        return None
    package = spec.startswith("~")
    spec = spec[1:] if package else spec
    bases: list[str] = [] if package or not base_file else [os.path.dirname(base_file)]
    if index.root is not None:
        bases += [os.path.join(index.root, "node_modules"), index.root]
    head, tail = os.path.split(spec)
    if not tail:
        return None
    if os.path.splitext(tail)[1].lower() in STYLE_EXTS:
        names = [tail, "_" + tail]
    else:
        exts = (".scss", ".css") if line_comments else (".css",)
        if line_comments and base_file.lower().endswith(".less"):
            exts = (".less", ".css")
        names = [p + tail + ext for ext in exts for p in ("", "_")]
        names += [os.path.join(tail, f"{p}index{ext}") for p in ("_", "") for ext in exts]
    for base in bases:
        for n in names:
            p = os.path.normpath(os.path.join(base, head, n))
            if os.path.isfile(p) and index.contains(p):
                return p
    return None


def closure(index: Index, path: str, text: str, active: tuple[str, str]) -> list[tuple[str, str]]:
    """``(path, text)`` of the files ``path`` imports, depth first, each once."""
    out: list[tuple[str, str]] = []
    seen = {os.path.normcase(path)}

    def walk(p: str, t: str, c: str, depth: int) -> None:
        if depth > MAX_IMPORT_DEPTH:
            return
        lc = line_comments_of(p, "scss")
        for _kw, spec, _ns in _imports(t, c):
            f = resolve_import(index, p, spec, lc)
            if f is None or os.path.normcase(f) in seen or len(out) >= MAX_CLOSURE_FILES:
                continue
            seen.add(os.path.normcase(f))
            got = _cleaned(index, f, active)
            if got is None:
                continue
            out.append((f, got[0]))
            walk(f, got[0], got[1], depth + 1)

    walk(path, text, scan.clean(text, line_comments=line_comments_of(path, "scss")), 0)
    return out


def _module_of(
    index: Index, path: str, text: str, namespace: str, active: tuple[str, str]
) -> str | None:
    """The file ``@use "x" as namespace`` (or ``@use "…/namespace"``) stands for."""
    cleaned = scan.clean(text, line_comments=line_comments_of(path, "scss"))
    for kw, spec, alias in _imports(text, cleaned):
        if kw != "use":
            continue
        base = re.sub(r"\.\w+\Z", "", spec.rstrip("/").rsplit("/", 1)[-1]).lstrip("_")
        ns = base if alias is None else alias
        if ns == namespace:
            return resolve_import(index, path, spec, line_comments_of(path, "scss"))
    return None


# -- searching ----------------------------------------------------------------------------------
def _find(
    path: str, text: str, cleaned: str, pattern: re.Pattern[str], title: str
) -> list[Location]:
    return [location(path, text, m.start(1), title) for m in pattern.finditer(cleaned)]


def _staged(
    index: Index,
    path: str,
    text: str,
    active: tuple[str, str],
    pattern: re.Pattern[str],
    title: str,
    probe: str,
) -> list[Location]:
    """Matches of ``pattern`` (group 1 = the name): the file, its imports, the project; the
    first place that has one answers."""
    own = _find(
        path, text, scan.clean(text, line_comments=line_comments_of(path, "scss")), pattern, title
    )
    if own:
        return own
    for f, _t in closure(index, path, text, active):
        got = _cleaned(index, f, active)
        if got is not None:
            found = _find(f, got[0], got[1], pattern, title)
            if found:
                return found
    out: list[Location] = []
    for f in stylesheets(index, path):
        if same_path(f, path):
            continue
        got = _cleaned(index, f, active)
        if got is None or probe not in got[0]:
            continue
        out += _find(f, got[0], got[1], pattern, title)
        if len(out) >= MAX_RESULTS:
            break
    return out[:MAX_RESULTS]


def _in_module(
    index: Index,
    module: str,
    active: tuple[str, str],
    pattern: re.Pattern[str],
    title: str,
) -> list[Location]:
    """The module's file, then the files it ``@forward``\\ s."""
    got = _cleaned(index, module, active)
    if got is None:
        return []
    found = _find(module, got[0], got[1], pattern, title)
    if found:
        return found
    for f, _t in closure(index, module, got[0], active):
        g = _cleaned(index, f, active)
        if g is not None:
            found = _find(f, g[0], g[1], pattern, title)
            if found:
                return found
    return []


def _custom_property(
    index: Index, path: str, text: str, active: tuple[str, str], name: str
) -> list[Location]:
    """``--name:`` in the file, then in every other stylesheet of the project (a custom
    property is often set in several places)."""
    pattern = re.compile(r"(" + re.escape(name) + r")\s*:")
    out = _find(
        path, text, scan.clean(text, line_comments=line_comments_of(path, "scss")), pattern, name
    )
    for f in stylesheets(index, path):
        if same_path(f, path) or len(out) >= MAX_RESULTS:
            continue
        got = _cleaned(index, f, active)
        if got is not None and name in got[0]:
            out += _find(f, got[0], got[1], pattern, name)
    return _dedupe(out)[:MAX_RESULTS]


def _dedupe(locs: list[Location]) -> list[Location]:
    seen: set[tuple[str, int]] = set()
    out: list[Location] = []
    for loc in locs:
        key = (loc.path, loc.line)
        if key not in seen:
            seen.add(key)
            out.append(loc)
    return out


def _selector_pattern(sigil: str, name: str) -> re.Pattern[str]:
    """A selector that names ``.name`` / ``#name`` (a stylesheet escapes special characters:
    the class ``md:flex`` is written ``.md\\:flex``)."""
    escaped = re.sub(r"([^\w-])", r"\\\1", name)
    alt = re.escape(name) if escaped == name else f"(?:{re.escape(name)}|{re.escape(escaped)})"
    return re.compile(re.escape(sigil) + alt + r"(?![\w\-\\])")


def _point(raw: str, start: int, sigil: str, name: str) -> int:
    """The offset of ``.name`` inside a raw selector part, else of the ``&`` that builds it."""
    i = raw.find(sigil + name)
    if i >= 0:
        return start + i + 1
    j = raw.find("&")
    return start + j if j >= 0 else start


def class_definitions(
    index: Index, path: str, text: str, active: tuple[str, str], name: str
) -> list[Location]:
    """The rules whose selector names ``.name`` (nesting followed: ``.btn { &-primary {} }``
    defines ``.btn-primary``): the file, then the project's stylesheets."""
    has = _selector_pattern(".", name).search
    tail = re.split(r"[^\w-]", name)[-1]  # a cheap test before the regex (escapes aside)
    out: list[Location] = []

    def collect(p: str, t: str, rule_list: list[tuple[str, int, int]]) -> None:
        for sel, s, e in rule_list:
            if tail in sel and has(sel) is not None:
                at = _point(t[s:e], s, ".", name)
                out.append(location(p, t, at, f".{name} — {sel.strip()}"))

    collect(path, text, scan.rules(text, line_comments=line_comments_of(path, "scss")))
    for f in stylesheets(index, path):
        if same_path(f, path) or len(out) >= MAX_RESULTS:
            continue
        ft = index.read(f)
        if ft is None or name.split("-")[0] not in ft:
            continue
        flavor = line_comments_of(f, "scss")
        listed = index.memo("css-rules", f, lambda t, lc=flavor: scan.rules(t, line_comments=lc))
        collect(f, ft, listed or [])
    return _dedupe(out)[:MAX_RESULTS]


# -- the entry point ----------------------------------------------------------------------------
def definitions(index: Index, path: str, text: str, offset: int, syntax: str) -> list[Location]:
    """The definitions of what is at ``offset`` of the stylesheet ``text`` (``syntax``:
    ``css``, ``scss`` or ``less``); ``[]`` when there is none."""
    active = (path, text)
    sass = syntax == "scss"
    line_start = text.rfind("\n", max(0, offset - 600), offset) + 1
    if line_start == 0 and offset > 600:
        line_start = offset - 600  # a very long line: only what is near the caret counts
    # an @use / @import target or a url(…): the file
    sm = re.search(
        r"""(?:url\(\s*|@(?:use|forward|import)\s+(?:\([^)\n]{0,100}\)\s*)?)(['"]?)([^'")\s]{0,300})$""",
        text[line_start:offset],
    )
    if sm is not None and (sm.group(1) or "url(" in sm.group(0)):
        tail = re.match(r"""[^'")\s]{0,300}""", text[offset : offset + 300])
        spec = sm.group(2) + (tail.group(0) if tail else "")
        if not spec:
            return []
        if "url(" in sm.group(0):
            bare = re.split(r"[?#]", spec, maxsplit=1)[0]
            if not bare or "://" in bare or os.path.isabs(bare) or not path:
                return []
            target = os.path.normpath(os.path.join(os.path.dirname(path), bare))
            ok = os.path.isfile(target) and index.contains(target)
            return [Location(target, 0, 0, spec)] if ok else []
        found = resolve_import(index, path, spec, line_comments_of(path, syntax))
        return [Location(found, 0, 0, spec)] if found else []

    tok = token_at(text, offset, r"\w\-$@%.#")
    if tok is None:
        return []
    a, b = tok
    if b - a > MAX_WORD:
        return []
    word = text[a:b]
    namespace = ""
    if "." in word and not word.startswith("."):  # namespaced: ``vars.$gap``, ``mixins.button``
        ns, _, rest = word.rpartition(".")
        if re.fullmatch(r"[\w-]+", ns) and rest:
            namespace = ns
            a += len(ns) + 1
            word = rest
    before = text[line_start:a]
    after = text[b : b + 80]

    def search(pattern: str, title: str, probe: str) -> list[Location]:
        compiled = re.compile(pattern)
        if namespace:
            module = _module_of(index, path, text, namespace, active)
            return _in_module(index, module, active, compiled, title) if module else []
        return _staged(index, path, text, active, compiled, title, probe)

    def probe_of(name: str) -> str:
        return re.split(r"[-_]", name)[0]

    if word.startswith("--"):
        return _custom_property(index, path, text, active, word)
    if word.startswith("$") and len(word) > 1 and syntax != "css":
        name = word[1:]
        return search(r"(?m)^[ \t]*(\$" + _name_regex(name) + r")\s*:", f"${name}", probe_of(name))
    if word.startswith("@") and syntax == "less" and len(word) > 1:
        name = word[1:].lstrip("@")
        return search(r"(?m)^[ \t]*(@" + re.escape(name) + r")\s*:", f"@{name}", name)
    if word.startswith("%") and len(word) > 1:
        name = word[1:]
        return search(
            r"(?m)^[ \t]*(%" + _name_regex(name) + r")(?![\w-])", f"%{name}", probe_of(name)
        )
    if (
        word.startswith(".")
        and len(word) > 1
        and (re.search(r"@extend\s+$", before) or (syntax == "less" and not namespace))
    ):
        # ``@extend .btn`` and a Less mixin call ``.btn();``: the rule that defines the class
        if (
            syntax == "less"
            and not re.search(r"@extend\s+$", before)
            and not re.match(r"\s*(?:\(|;|!important|\Z)", after)
        ):
            return []  # a plain selector of a rule is not a call
        return class_definitions(index, path, text, active, word[1:])
    word = word.lstrip("@.#%")
    if not word or syntax == "css":
        return []
    if re.search(r"@include\s+(?:[\w\-]+\.)?$", before):
        return search(
            r"(?m)@mixin\s+(" + _name_regex(word) + r")(?![\w-])", f"@mixin {word}", probe_of(word)
        )
    if sass and after.startswith("("):
        return search(
            r"@function\s+(" + _name_regex(word) + r")\s*\(", f"@function {word}", probe_of(word)
        )
    return []
