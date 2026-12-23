"""Go to definition in CSS, SCSS and Less without a language server.

From a stylesheet:

* ``$variable`` (also ``vars.$variable``, ``-$variable``), ``@include name``, ``name(…)`` (a
  SCSS ``@function``), ``@extend %placeholder``, ``@extend .class``, ``var(--x)`` and a Less
  ``@variable``, ``.mixin()`` → the definition (``$variable:``, ``@mixin name``, ``@function
  name``, ``%placeholder {``, ``--x:``, ``@variable:``, ``.mixin {``);
* ``@use`` / ``@forward`` / ``@import`` / ``url(…)`` → the file.

**Scope.** A variable is looked up like Sass does: the parameters of the enclosing ``@mixin``
/ ``@function`` / Less mixin, the variables of ``@each`` / ``@for`` and ``@include … using
($x)``, and the variables declared in the enclosing blocks come first and never fall through
to an unrelated global of the same name; then the file's own top-level variables; then the
files it can see; then the project's stylesheets.

**Which files an unqualified name sees:** the file, what it ``@import``\\ s or ``@use``\\ s
``as *``, and what those ``@forward`` / ``@import`` in turn (partials ``_name.scss``,
``index`` files, ``~package`` / ``package`` in ``node_modules``). A module that was
``@use``\\ d with a namespace is reached only as ``ns.$name``: ``vars.$x`` looks only in the
module ``vars`` stands for (and what it forwards). A ``@forward … as prefix-*`` is not
followed (not there yet).

A name that is defined nowhere (a built-in such as ``rgba(…)`` or ``map.get``) gives no
answer. Sass treats ``-`` and ``_`` in names as the same; so does the search.

Files are read through :class:`~css.defs_index.Index` only (the project, after links are
resolved), an import never leaves the project, and every read and every match checks the
lookup's budget. Comments and strings never match (the text is searched blanked, offsets
unchanged); line numbers come from one table of line starts per file.
"""

from __future__ import annotations

import bisect
import os
import re
import urllib.parse
from dataclasses import dataclass, field

from . import scan
from .defs_index import Index, Location, same_path, token_at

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
# a declaration starts the file, a line or follows ``;`` / ``{`` / ``}`` on the same line
_START = r"(?m)(?:^|(?<=[;{}]))[ \t]*"
_GLOBAL_FLAG = re.compile(r"[^;{}]{0,300}!global")


def line_comments_of(path: str, syntax: str) -> bool:
    """Does ``//`` start a comment in this file? Not in plain CSS."""
    ext = os.path.splitext(path)[1].lower() if path else ""
    return ext != ".css" if ext in STYLE_EXTS else syntax != "css"


def _name_regex(name: str) -> str:
    """A regex for an identifier; ``-`` and ``_`` are the same in Sass names."""
    return "".join("[-_]" if ch in "-_" else re.escape(ch) for ch in name)


class _Lines:
    """Line numbers of offsets of one text: a table of line starts, built on first use."""

    def __init__(self, text: str) -> None:
        self.text = text
        self.starts: list[int] | None = None

    def locate(self, path: str, offset: int, title: str = "") -> Location:
        if self.starts is None:
            self.starts = [m.start() for m in re.finditer("\n", self.text)]
        offset = max(0, min(offset, len(self.text)))
        line = bisect.bisect_left(self.starts, offset)
        bol = self.starts[line - 1] + 1 if line else 0
        return Location(path, line, offset - bol, title)


@dataclass
class _File:
    """A stylesheet of the lookup: its text, the text with comments and strings blanked, and
    the line table."""

    path: str
    text: str
    cleaned: str
    lines: _Lines = field(init=False)

    def __post_init__(self) -> None:
        self.lines = _Lines(self.text)


class _Ctx:
    """One lookup: the index, the open file (``self.own``: unsaved text included)."""

    def __init__(self, index: Index, path: str, text: str, syntax: str) -> None:
        self.index = index
        self.syntax = syntax
        self.path = path
        lc = line_comments_of(path, syntax)
        self.own = _File(path, text, scan.clean(text, line_comments=lc))
        self.lc = lc
        self._sheet: scan.Sheet | None = None
        self.hidden: set[str] = set()  # files a bare name must not reach (prefixed forwards)

    @property
    def sheet(self) -> scan.Sheet:
        if self._sheet is None:
            self._sheet = scan.parse(
                self.own.text, line_comments=self.lc, check=self.index.budget.check
            )
        return self._sheet

    def file(self, path: str) -> _File | None:
        """Another stylesheet (the open file itself when ``path`` is its path)."""
        if same_path(path, self.path):
            return self.own
        text = self.index.read(path)
        if text is None:
            return None
        flavor = line_comments_of(path, self.syntax)
        cleaned = self.index.memo("css-clean", path, lambda t: scan.clean(t, line_comments=flavor))
        return _File(path, text, cleaned) if cleaned is not None else None

    def top_ranges(self, f: _File) -> list[tuple[int, int]]:
        """Ranges of the top-level blocks of a file: a variable inside one is not global."""
        flavor = line_comments_of(f.path, self.syntax)

        def build(t: str) -> list[tuple[int, int]]:
            sheet = scan.parse(t, line_comments=flavor, check=self.index.budget.check)
            return [(b.head_start, b.end) for b in sheet.items if isinstance(b, scan.Block)]

        if same_path(f.path, self.path):
            return [(b.head_start, b.end) for b in self.sheet.items if isinstance(b, scan.Block)]
        return self.index.memo("css-top", f.path, build) or []


def stylesheets(index: Index, near: str) -> list[str]:
    """The project's stylesheets (not minified ones), those next to ``near`` first."""
    files = [f for f in index.files(STYLE_EXTS) if not f.endswith(".min.css")]
    here = os.path.dirname(near)
    return sorted(files, key=lambda f: (os.path.dirname(f) != here, f))


def _imports(text: str, cleaned: str) -> list[tuple[str, str, str | None]]:
    """``(keyword, spec, alias)`` of the ``@use`` / ``@forward`` / ``@import`` of a file;
    ``alias`` is what follows ``as`` (``"x"``, ``"*"``, ``"x-*"``), None when not given.
    Keywords inside comments and strings do not count (they are blank in ``cleaned``)."""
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


def _followed(kw: str, alias: str | None, depth: int, module: bool) -> bool:
    """Does an unqualified name see through this import? ``module``: the walk started in a
    module reached by ``ns.``: it sees what that module forwards (and imports)."""
    prefixed = alias is not None and alias != "*" and alias.endswith("*")
    if depth == 0 and not module:
        return kw == "import" or (kw == "use" and alias == "*")
    return kw in ("forward", "import") and not prefixed


def closure(ctx: _Ctx, f: _File, *, module: bool = False) -> list[_File]:
    """The files ``f`` makes visible, depth first, each once: from the open file what it
    ``@import``\\ s or ``@use``\\ s ``as *``, from those (and from a module) what they
    ``@forward`` / ``@import``."""
    out: list[_File] = []
    seen = {os.path.normcase(f.path)}

    def walk(cur: _File, depth: int) -> None:
        if depth > MAX_IMPORT_DEPTH:
            return
        lc = line_comments_of(cur.path, ctx.syntax)
        for kw, spec, alias in _imports(cur.text, cur.cleaned):
            if not _followed(kw, alias, depth, module):
                if kw == "forward" and alias and alias != "*" and alias.endswith("*"):
                    # its members are visible under a prefix only: never as the bare name
                    prefixed = resolve_import(ctx.index, cur.path, spec, lc)
                    if prefixed is not None:
                        ctx.hidden.add(os.path.normcase(prefixed))
                continue
            found = resolve_import(ctx.index, cur.path, spec, lc)
            if found is None or os.path.normcase(found) in seen or len(out) >= MAX_CLOSURE_FILES:
                continue
            seen.add(os.path.normcase(found))
            nxt = ctx.file(found)
            if nxt is None:
                continue
            out.append(nxt)
            walk(nxt, depth + 1)

    walk(f, 0)
    return out


def _module_of(ctx: _Ctx, namespace: str) -> str | None:
    """The file ``@use "x" as namespace`` (or ``@use "…/namespace"``) stands for."""
    own = ctx.own
    for kw, spec, alias in _imports(own.text, own.cleaned):
        if kw != "use":
            continue
        base = re.sub(r"\.\w+\Z", "", spec.rstrip("/").rsplit("/", 1)[-1]).lstrip("_")
        ns = base if alias is None else alias
        if ns == namespace:
            return resolve_import(ctx.index, ctx.path, spec, ctx.lc)
    return None


# -- searching ----------------------------------------------------------------------------------
def _find(
    ctx: _Ctx,
    f: _File,
    pattern: re.Pattern[str],
    title: str,
    *,
    only_global: bool = False,
    limit: int = MAX_RESULTS,
) -> list[Location]:
    """Matches of ``pattern`` (group 1 = the name) in a file, at most ``limit``; with
    ``only_global`` a match inside a top-level block (a local variable) does not count."""
    out: list[Location] = []
    ranges: list[tuple[int, int]] | None = None
    starts: list[int] = []
    for m in pattern.finditer(f.cleaned):
        ctx.index.budget.check()
        if only_global:
            if ranges is None:
                ranges = ctx.top_ranges(f)
                starts = [r[0] for r in ranges]
            at = m.start(1)
            i = bisect.bisect_right(starts, at) - 1
            if i >= 0 and at < ranges[i][1] and _GLOBAL_FLAG.match(f.cleaned, m.end()) is None:
                continue
        out.append(f.lines.locate(f.path, m.start(1), title))
        if len(out) >= limit:
            break
    return out


def _namespaced_modules(ctx: _Ctx) -> set[str]:
    """The files the open file ``@use``\\ s with a namespace: their members are written
    ``ns.$x``, so a bare name never resolves into them."""
    out: set[str] = set()
    for kw, spec, alias in _imports(ctx.own.text, ctx.own.cleaned):
        if kw == "use" and alias != "*":
            found = resolve_import(ctx.index, ctx.path, spec, ctx.lc)
            if found is not None:
                out.add(os.path.normcase(found))
    return out


def _staged(
    ctx: _Ctx,
    pattern: re.Pattern[str],
    title: str,
    probe: str,
    *,
    only_global: bool = False,
    namespaced: bool = False,
) -> list[Location]:
    """Matches of ``pattern``: the file, the files it sees, the project; the first place that
    has one answers."""
    own = _find(ctx, ctx.own, pattern, title, only_global=only_global)
    if own:
        return own
    for f in closure(ctx, ctx.own):
        found = _find(ctx, f, pattern, title, only_global=only_global)
        if found:
            return found
    out: list[Location] = []
    hidden = ctx.hidden if namespaced else ctx.hidden | _namespaced_modules(ctx)
    for path in stylesheets(ctx.index, ctx.path):
        if same_path(path, ctx.path) or os.path.normcase(path) in hidden:
            continue
        f = ctx.file(path)
        if f is None or probe not in f.text:
            continue
        out += _find(ctx, f, pattern, title, only_global=only_global, limit=MAX_RESULTS - len(out))
        if len(out) >= MAX_RESULTS:
            break
    return out


def _in_module(
    ctx: _Ctx, module: str, pattern: re.Pattern[str], title: str, *, only_global: bool = False
) -> list[Location]:
    """The module's file, then the files it ``@forward``\\ s."""
    f = ctx.file(module)
    if f is None:
        return []
    found = _find(ctx, f, pattern, title, only_global=only_global)
    if found:
        return found
    for g in closure(ctx, f, module=True):
        found = _find(ctx, g, pattern, title, only_global=only_global)
        if found:
            return found
    return []


def _custom_property(ctx: _Ctx, name: str) -> list[Location]:
    """``--name:`` in the file, then in every other stylesheet of the project (a custom
    property is often set in several places)."""
    pattern = re.compile(r"(?<![\w-])(" + re.escape(name) + r")\s*:")
    out = _find(ctx, ctx.own, pattern, name)
    for path in stylesheets(ctx.index, ctx.path):
        if len(out) >= MAX_RESULTS:
            break
        if same_path(path, ctx.path):
            continue
        f = ctx.file(path)
        if f is not None and name in f.text:
            out += _find(ctx, f, pattern, name, limit=MAX_RESULTS - len(out))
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


def class_definitions(ctx: _Ctx, name: str) -> list[Location]:
    """The rules whose selector names ``.name`` (nesting followed: ``.btn { &-primary {} }``
    defines ``.btn-primary``): the file, then the project's stylesheets."""
    has = _selector_pattern(".", name).search
    tail = re.split(r"[^\w-]", name)[-1]  # a cheap test before the regex (escapes aside)
    out: list[Location] = []

    def collect(f: _File, rule_list: list[tuple[str, int, int]]) -> None:
        taken = 0
        for n, (sel, s, e) in enumerate(rule_list):
            if n % 64 == 0:
                ctx.index.budget.check()
            if tail in sel and has(sel) is not None:
                at = _point(f.text[s:e], s, ".", name)
                out.append(f.lines.locate(f.path, at, f".{name} — {sel.strip()}"))
                taken += 1
                if taken >= MAX_RESULTS:
                    return

    check = ctx.index.budget.check
    collect(ctx.own, scan.rules(ctx.own.text, line_comments=ctx.lc, check=check))
    for path in stylesheets(ctx.index, ctx.path):
        if same_path(path, ctx.path) or len(out) >= MAX_RESULTS:
            continue
        f = ctx.file(path)
        if f is None or name.split("-")[0] not in f.text:
            continue
        flavor = line_comments_of(path, ctx.syntax)
        listed = ctx.index.memo(
            "css-rules", path, lambda t, lc=flavor: scan.rules(t, line_comments=lc, check=check)
        )
        collect(f, listed or [])
    return _dedupe(out)[:MAX_RESULTS]


# -- scope --------------------------------------------------------------------------------------
def _binder(block: scan.Block, var: re.Pattern[str]) -> int | None:
    """The offset where the head of ``block`` binds the variable (a parameter, the variable of
    ``@each`` / ``@for``, the ``using ($x)`` of an ``@include``), None when it does not."""
    head = block.head
    base = 0
    if block.kind == "at":
        kind = block.at_name
        if kind in ("each", "for"):
            cut = re.search(r"\s(?:in|from)\s", head)
            head = head[: cut.start()] if cut else head
        elif kind == "include":
            m = re.search(r"\busing\b", head)
            if m is None:
                return None
            base, head = m.end(), head[m.end() :]
        elif kind not in ("mixin", "function"):
            return None
    elif block.kind != "rule" or "(" not in head:  # a Less mixin ``.m(@a; @b)``
        return None
    m = var.search(head)
    return block.head_start + base + m.start() if m else None


def _local(ctx: _Ctx, offset: int, sigil: str, name: str) -> list[Location] | None:
    """The binding of ``sigil + name`` in the blocks around ``offset``, innermost first: a
    parameter or loop variable of the block's head, or the last variable declared in it before
    ``offset``. None when no enclosing block binds it."""
    var = re.compile(re.escape(sigil) + _name_regex(name) + r"(?![\w-])")
    decl = re.compile(re.escape(sigil) + _name_regex(name) + r"\Z")
    chain: list[scan.Block] = []
    items = ctx.sheet.items
    while True:
        inner = next(
            (
                b
                for b in items
                if isinstance(b, scan.Block)
                and b.head_start <= offset < max(b.end, b.head_start + 1)
            ),
            None,
        )
        if inner is None:
            break
        chain.append(inner)
        items = inner.items
    for block in reversed(chain):
        ctx.index.budget.check()
        mine = [
            d
            for d in block.items
            if isinstance(d, scan.Decl) and d.start <= offset and decl.match(d.name)
        ]
        if mine:
            d = mine[-1]
            return [ctx.own.lines.locate(ctx.path, d.name_start, d.name)]
        at = _binder(block, var)
        if at is not None:
            return [ctx.own.lines.locate(ctx.path, at, sigil + name)]
    return None


# -- the entry point ----------------------------------------------------------------------------
def definitions(index: Index, path: str, text: str, offset: int, syntax: str) -> list[Location]:
    """The definitions of what is at ``offset`` of the stylesheet ``text`` (``syntax``:
    ``css``, ``scss`` or ``less``); ``[]`` when there is none."""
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
            return _url_target(index, path, spec)
        found = resolve_import(index, path, spec, line_comments_of(path, syntax))
        return [Location(found, 0, 0, spec)] if found else []

    tok = token_at(text, offset, r"\w\-$@%.#")
    if tok is None:
        return []
    a, b = tok
    if b - a > MAX_WORD:
        return []
    word = text[a:b]
    if len(word) > 1 and word[0] == "-" and word[1] in "$@":  # a negated variable: -$gap
        a += 1
        word = word[1:]
    namespace = ""
    if "." in word and not word.startswith("."):  # namespaced: ``vars.$gap``, ``mixins.button``
        ns, _, rest = word.rpartition(".")
        if re.fullmatch(r"[\w-]+", ns) and rest:
            namespace = ns
            a += len(ns) + 1
            word = rest
    before = text[line_start:a]
    after = text[b : b + 80]
    ctx = _Ctx(index, path, text, syntax)

    def search(
        pattern: str,
        title: str,
        probe: str,
        *,
        only_global: bool = False,
        namespaced: bool = False,
    ) -> list[Location]:
        compiled = re.compile(pattern)
        if namespace:
            module = _module_of(ctx, namespace)
            if not module:
                return []
            return _in_module(ctx, module, compiled, title, only_global=only_global)
        return _staged(ctx, compiled, title, probe, only_global=only_global, namespaced=namespaced)

    def probe_of(name: str) -> str:
        return re.split(r"[-_]", name)[0]

    if word.startswith("--"):
        return _custom_property(ctx, word)
    if word.startswith("$") and len(word) > 1 and syntax != "css":
        name = word[1:]
        if not namespace:
            local = _local(ctx, offset, "$", name)
            if local is not None:
                return local
        return search(
            _START + r"(\$" + _name_regex(name) + r")\s*:",
            f"${name}",
            probe_of(name),
            only_global=True,
        )
    if word.startswith("@") and syntax == "less" and len(word) > 1:
        name = word[1:].lstrip("@")
        if not namespace:
            local = _local(ctx, offset, "@", name)
            if local is not None:
                return local
        return search(
            _START + r"(@" + re.escape(name) + r")\s*:", f"@{name}", name, only_global=True
        )
    if word.startswith("%") and len(word) > 1:
        name = word[1:]
        return search(
            _START + r"(%" + _name_regex(name) + r")(?![\w-])",
            f"%{name}",
            probe_of(name),
            namespaced=True,  # @extend reaches every module loaded, namespace or not
        )
    extending = re.search(r"@extend\s+(?:[.#%\w\-]+\s*,\s*)*$", before) is not None
    if (
        word.startswith(".")
        and len(word) > 1
        and (extending or (syntax == "less" and not namespace))
    ):
        # ``@extend .btn`` and a Less mixin call ``.btn();``: the rule that defines the class
        if syntax == "less" and not extending and not re.match(r"\s*(?:\(|;|!important|\Z)", after):
            return []  # a plain selector of a rule is not a call
        return class_definitions(ctx, word[1:])
    word = word.lstrip("@.#%")
    if not word or syntax == "css":
        return []
    if re.search(r"@include\s+(?:[\w\-]+\.)?$", before):
        return search(
            r"(?m)@mixin\s+(" + _name_regex(word) + r")(?![\w-])",
            f"@mixin {word}",
            probe_of(word),
        )
    if sass and after.startswith("("):
        return search(
            r"@function\s+(" + _name_regex(word) + r")\s*\(", f"@function {word}", probe_of(word)
        )
    return []


def _url_target(index: Index, path: str, spec: str) -> list[Location]:
    """The file ``url(spec)`` names, relative to the stylesheet; only inside the project."""
    bare = re.split(r"[?#]", spec, maxsplit=1)[0]
    if not bare or "://" in bare or os.path.isabs(bare) or not path or bare.startswith("data:"):
        return []
    for candidate in (bare, urllib.parse.unquote(bare)):  # ``my%20file.png`` is ``my file.png``
        target = os.path.normpath(os.path.join(os.path.dirname(path), candidate))
        if os.path.isfile(target) and index.contains(target):
            return [Location(target, 0, 0, spec)]
    return []
