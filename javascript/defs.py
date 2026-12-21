"""Go to definition in JavaScript / TypeScript without a language server.

* a path in ``import … from './x'`` / ``require('./x')`` / ``import('./x')`` / ``export … from``:
  the file (extensions, ``index`` files and ``package.json`` entries tried; bare names through the
  ``node_modules`` folders from the file's folder up to the project's);
* a name bound by an import or ``require``: its declaration in the module (``export function``,
  ``export const``, ``export { a as b }``, ``export * from`` and ``exports.name =`` followed, a
  few modules deep), else the module's file;
* ``namespace.member`` of ``import * as namespace`` / ``const namespace = require(…)``;
* a name declared in the open file (function, class, ``const`` / ``let`` / ``var``, interface,
  type, enum, a method after ``this.``).

**Not guessed**: a name that none of this resolves gives no answer (no "similar" function of
another file). Pure and thread-safe (no editor import): the editor runs it in a worker thread.
A lookup reads the open file and the files the imports name, nothing else, only inside the
project folder, and stops at the next file once its budget is spent. Every pattern is anchored on
a literal and has no nested repetition, so the work grows linearly with the file (the tests check
hostile input).
"""

from __future__ import annotations

import dataclasses
import json
import logging
import os
import re
from dataclasses import dataclass

from .defs_index import (
    MAX_FILE_BYTES,
    NO_LIMIT,
    Budget,
    Cancelled,
    Index,
    Location,
    Snapshot,
    forget,
    location,
    token_at,
)

__all__ = ["SYNTAXES", "Location", "Request", "Snapshot", "find_definitions", "forget"]

log = logging.getLogger(__name__)

SYNTAXES = ("javascript",)  # the editor's one syntax: .js .mjs .cjs .jsx .ts .tsx
EXTS = (".js", ".mjs", ".cjs", ".jsx", ".ts", ".mts", ".cts", ".tsx", ".json")
TS_OF = {".js": (".ts", ".tsx"), ".mjs": (".mts",), ".cjs": (".cts",), ".jsx": (".tsx",)}
MAX_HOPS = 4  # modules followed one after another (re-exports)
MAX_RESULTS = 20
MAX_LOOKBACK = 2400  # how far before ``from 'x'`` the ``import`` keyword may stand
MAX_UP = 16  # folders searched upwards for node_modules
_IDENT = r"[A-Za-z_$][\w$]*"
_MODS = r"(?:(?:public|private|protected|static|async|override|readonly|get|set)[ \t]+)*"
_FROM = re.compile(r"\bfrom\s*(['\"])([^'\"\n]{1,500})\1")
_REQUIRE = re.compile(r"\brequire\s*\(\s*(['\"])([^'\"\n]{1,500})\1\s*\)")
_REQUIRE_HEAD = re.compile(
    rf"(?:const|let|var)\s+(\{{[^{{}}]{{0,1000}}\}}|{_IDENT})\s*=\s*(?:await\s+)?"
)
_SPEC_AT_CARET = re.compile(
    r"""(?:\bfrom\s*|\bimport\s*\(?\s*|\brequire\s*\(\s*)(['"])([^'"\n]*)$"""
)
_EXPORT_BRACES = re.compile(r"\bexport\s*(?:type\s*)?\{")
_AFTER_BRACES = re.compile(r"\s*from\s*(['\"])([^'\"\n]{1,500})\1")
_EXPORT_STAR = re.compile(
    rf"\bexport\s*\*\s*(?:as\s+{_IDENT}\s*)?from\s*(['\"])([^'\"\n]{{1,500}})\1"
)
_REQUIRE_TAIL = re.compile(r"\brequire\s*\(\s*(['\"])([^'\"\n]{1,500})\1\s*\)$")
_MODULE_EXPORTS_OBJECT = re.compile(r"\bmodule\.exports[ \t]*=[ \t]*\{")
_EXPORT_DEFAULT = re.compile(r"\bexport[ \t]+default\b|\bmodule\.exports[ \t]*=(?!=)")


@dataclass(frozen=True, slots=True)
class Request:
    """``offset``: a *character* offset into ``text`` (the open tab's text, line breaks as they
    are in the tab); ``path``: the tab's file (None: an unsaved new tab)."""

    syntax: str
    text: str
    offset: int
    path: str | None = None


@dataclass(frozen=True, slots=True)
class Binding:
    """A name an import or ``require`` brings in: ``imported`` is the name in the module,
    ``"default"`` or ``"*"`` (the whole module)."""

    local: str
    imported: str
    spec: str
    pos: int  # offset of the local name in the text


# -- imports -----------------------------------------------------------------------------------
def _clause_bindings(clause: str, base: int, spec: str) -> list[Binding]:
    """The bindings of ``Default, { a, b as c }`` / ``* as ns`` (``base``: where ``clause``
    starts in the text)."""
    out: list[Binding] = []
    clause = re.sub(r"^\s*type\s+(?=[{\w$*])", " ", clause)
    brace = clause.find("{")
    head = clause if brace < 0 else clause[:brace]
    for m in re.finditer(rf"\*\s*as\s+({_IDENT})", head):
        out.append(Binding(m.group(1), "*", spec, base + m.start(1)))
    head = re.sub(rf"\*\s*as\s+{_IDENT}", " ", head)
    d = re.match(rf"\s*({_IDENT})\s*,?\s*$", head)
    if d:
        out.append(Binding(d.group(1), "default", spec, base + d.start(1)))
    if brace >= 0:
        close = clause.find("}", brace)
        inner = clause[brace + 1 : close if close >= 0 else len(clause)]
        offset = base + brace + 1
        for part in re.finditer(r"[^,]+", inner):
            s = re.match(rf"\s*(?:type\s+)?({_IDENT})(?:\s+as\s+({_IDENT}))?\s*$", part.group(0))
            if s:
                local = s.group(2) or s.group(1)
                start = part.start() + (s.start(2) if s.group(2) else s.start(1))
                imported = "default" if s.group(1) == "default" else s.group(1)
                out.append(Binding(local, imported, spec, offset + start))
    return out


def parse_bindings(text: str) -> tuple[Binding, ...]:
    """Every import / ``require`` binding of a file."""
    out: list[Binding] = []
    for m in _FROM.finditer(text):
        lo = max(0, m.start() - MAX_LOOKBACK)
        i = text.rfind("import", lo, m.start())
        if i < 0 or i < text.rfind("export", lo, m.start()):
            continue  # a re-export (export { a } from 'x') binds nothing here
        clause = text[i + 6 : m.start()]
        if any(c in clause for c in "'\";()"):
            continue
        out += _clause_bindings(clause, i + 6, m.group(2))
    for m in _REQUIRE.finditer(text):
        lo = max(0, m.start() - 1200)
        i = max(text.rfind(k, lo, m.start()) for k in ("const", "let", "var"))
        if i < 0:
            continue
        head = _REQUIRE_HEAD.fullmatch(text, i, m.start())
        if head is None:
            continue
        target = head.group(1)
        if target.startswith("{"):
            for part in re.finditer(rf"({_IDENT})\s*(?::\s*({_IDENT}))?", target):
                local = part.group(2) or part.group(1)
                pos = head.start(1) + (part.start(2) if part.group(2) else part.start(1))
                out.append(Binding(local, part.group(1), m.group(2), pos))
        else:
            out.append(Binding(target, "*", m.group(2), head.start(1)))
    return tuple(out)


# -- modules -----------------------------------------------------------------------------------
def _candidates(p: str) -> list[str]:
    out = [p]
    root, ext = os.path.splitext(p)
    if ext in TS_OF:  # TypeScript imports its own files with the .js extension
        out += [root + e for e in TS_OF[ext]]
    out += [p + e for e in EXTS]
    out += [os.path.join(p, "index" + e) for e in EXTS]
    return out


def _package_entry(index: Index, folder: str) -> str | None:
    pkg = os.path.join(folder, "package.json")
    text = index.read(pkg) if index.is_file(pkg) else None
    if text is None:
        return None
    try:
        data = json.loads(text)
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    entries: list[object] = []
    exports = data.get("exports")
    if isinstance(exports, dict):
        exports = exports.get(".", exports)
    for _ in range(4):  # conditions: {"import": {"default": "./x.js"}}
        if isinstance(exports, dict):
            exports = next(
                (exports[k] for k in ("import", "default", "require", "node") if k in exports), None
            )
    entries += [exports, data.get("module"), data.get("main")]
    for entry in entries:
        if isinstance(entry, str):
            target = os.path.normpath(os.path.join(folder, entry))
            for cand in _candidates(target):
                if index.is_file(cand):
                    return cand
    return None


def resolve_module(index: Index, base_file: str, spec: str) -> str | None:
    """The file an import of ``spec`` in ``base_file`` names; None when there is none (or it is
    outside the project)."""
    if not spec or spec.startswith(("node:", "#", "data:", "http:", "https:")):
        return None
    base_dir = os.path.dirname(base_file)
    if spec.startswith((".", "/")) or (os.name == "nt" and re.match(r"^[A-Za-z]:[\\/]", spec)):
        target = os.path.normpath(os.path.join(base_dir, spec))
        for cand in _candidates(target):
            if index.is_file(cand):
                return cand
        if index.is_file(os.path.join(target, "package.json")):
            return _package_entry(index, target)
        return None
    folder = base_dir
    for _ in range(MAX_UP):
        if not index.contains(folder):
            break
        pkg = os.path.normpath(os.path.join(folder, "node_modules", spec))
        for cand in _candidates(pkg)[1:] if os.path.isdir(pkg) else _candidates(pkg):
            if index.is_file(cand):
                return cand
        if os.path.isdir(pkg):
            entry = _package_entry(index, pkg)
            if entry:
                return entry
        parent = os.path.dirname(folder)
        if parent == folder:
            break
        folder = parent
    return None


# -- declarations ---------------------------------------------------------------------------------
def _declaration_patterns(name: str) -> list[re.Pattern[str]]:
    n = re.escape(name)
    return [
        re.compile(
            rf"\b(?:function|class|interface|enum|namespace|type)(?:[ \t]+|[ \t]*\*[ \t]*)({n})\b"
        ),
        re.compile(rf"\b(?:const|let|var)[ \t]+({n})\b"),
        re.compile(
            rf"(?m)^[ \t]*{_MODS}(?:\*[ \t]*|#)?({n})[ \t]*(?:<[^>\n]{{0,100}}>)?"
            r"\([^)\n]{0,300}\)[ \t]*(?::[^{;\n]{0,200})?\{"
        ),
        re.compile(
            rf"\b({n})[ \t]*:[ \t]*(?:async[ \t]+)?(?:function\b|\([^)\n]{{0,300}}\)[ \t]*=>)"
        ),
        re.compile(rf"\b(?:exports|module\.exports|window|globalThis)\.({n})[ \t]*="),
        re.compile(rf"\.prototype\.({n})[ \t]*="),
    ]


_COMMENT = re.compile(r"//|/\*|\*[ /]")


def _in_comment(text: str, pos: int) -> bool:
    """Does the line of ``pos`` start (after blanks) like a comment? A cheap test: a name in a
    comment is not a declaration."""
    i = text.rfind("\n", 0, pos) + 1
    while i < pos and text[i] in " \t":
        i += 1
    return _COMMENT.match(text, i) is not None


def _locations(path: str, text: str, starts: list[int], title: str) -> list[Location]:
    """The locations of the offsets ``starts`` (any order) in one pass over the text: a line
    count per match would be quadratic with many equal names."""
    out: list[Location] = []
    line = 0
    seen = 0  # offset up to which the lines are counted
    bol = 0  # start of the line ``seen`` is on
    for start in sorted(set(starts))[:MAX_RESULTS]:
        start = max(0, min(start, len(text)))
        line += text.count("\n", seen, start)
        found = text.rfind("\n", seen, start)
        if found >= 0:
            bol = found + 1
        seen = start
        out.append(Location(path, line, start - bol, title))
    return out


def declarations(
    path: str, text: str, name: str, *, skip: int = -1, methods_only: bool = False
) -> list[Location]:
    """Where ``name`` is declared in ``text`` (``skip``: the offset of the use being resolved,
    never an answer)."""
    found: set[int] = set()
    patterns = _declaration_patterns(name)
    for p in patterns[2:4] if methods_only else patterns:
        for m in p.finditer(text):
            start = m.start(1)
            if start == skip or start in found or _in_comment(text, start):
                continue
            found.add(start)
            if len(found) >= MAX_RESULTS:
                return _locations(path, text, list(found), name)
    return _locations(path, text, list(found), name)


def _split_names(inner: str) -> list[tuple[str, str]]:
    """``a, b as c, type d`` -> ``[(local, exported), …]``."""
    out: list[tuple[str, str]] = []
    for part in inner.split(","):
        words = [w for w in re.split(r"\s+", part.strip()) if w]
        if words and words[0] == "type" and len(words) > 1:
            words = words[1:]
        if len(words) == 1:
            out.append((words[0], words[0]))
        elif len(words) == 3 and words[1] == "as":
            out.append((words[0], words[2]))
    return out


def find_export(
    index: Index, module: str, name: str, hops: int = 0, seen: frozenset[str] = frozenset()
) -> list[Location]:
    """The declaration of what ``module`` exports as ``name`` (``"default"``: its default
    export)."""
    key = os.path.normcase(module)
    if hops > MAX_HOPS or key in seen:
        return []
    seen = seen | {key}
    text = index.read(module)
    if text is None:
        return []
    if name == "default":
        m = _EXPORT_DEFAULT.search(text)
        if m is None:
            return []
        tail = re.match(
            rf"\s*(?:abstract\s+)?(?:async\s+)?(?:function\s*\*?|class)?\s*({_IDENT})?",
            text[m.end() : m.end() + 200],
        )
        if (
            tail
            and tail.group(1)
            and not text[m.end() : m.end() + 200].lstrip().startswith(("=", "{"))
        ):
            decl = declarations(module, text, tail.group(1))
            if decl:
                return decl
        return [location(module, text, m.start(), "default")]
    n = re.escape(name)
    direct = re.compile(
        r"\bexport[ \t]+(?:declare[ \t]+)?(?:abstract[ \t]+)?(?:async[ \t]+)?"
        rf"(?:function(?:[ \t]+|[ \t]*\*[ \t]*)|class[ \t]+|interface[ \t]+|type[ \t]+|enum[ \t]+"
        rf"|namespace[ \t]+|const[ \t]+|let[ \t]+|var[ \t]+)({n})\b"
    )
    starts: list[int] = []
    for m in direct.finditer(text):
        if not _in_comment(text, m.start()):
            starts.append(m.start(1))
            if len(starts) >= MAX_RESULTS:
                break
    if starts:
        return _locations(module, text, starts, name)
    for m in re.finditer(rf"\b(?:module\.)?exports\.({n})[ \t]*=", text):
        if not _in_comment(text, m.start()):
            return [location(module, text, m.start(1), name)]
    for m in _MODULE_EXPORTS_OBJECT.finditer(text):
        end = text.find("}", m.end(), m.end() + 2000)
        if end < 0:
            continue
        entry = re.search(rf"(?:^|[,{{\s])({n})\s*(?=[:,}}(]|$)", text[m.end() : end])
        if entry:
            at = m.end() + entry.start(1)
            own = declarations(module, text, name)  # the shorthand ``{ name }``
            return own or [location(module, text, at, name)]
    for m in _EXPORT_BRACES.finditer(text):
        end = text.find("}", m.end(), m.end() + 2000)
        if end < 0:
            continue
        for local, exported in _split_names(text[m.end() : end]):
            if exported != name:
                continue
            via = _AFTER_BRACES.match(text, end + 1)
            if via:  # export { a as name } from './other'
                other = resolve_module(index, module, via.group(2))
                got = find_export(index, other, local, hops + 1, seen) if other else []
                if got:
                    return got
                continue
            own = declarations(module, text, local)
            if own:
                return own
            for b in index.memo("bindings", module, parse_bindings) or ():
                if b.local == local:
                    return follow(index, module, b, hops + 1, seen)
    for m in _EXPORT_STAR.finditer(text):
        other = resolve_module(index, module, m.group(2))
        got = find_export(index, other, name, hops + 1, seen) if other else []
        if got:
            return got
    return []


def follow(
    index: Index, base: str, b: Binding, hops: int = 0, seen: frozenset[str] = frozenset()
) -> list[Location]:
    """Where an import binding leads: the declaration in the module, else the module's file."""
    module = resolve_module(index, base, b.spec)
    if module is None:
        return []
    if b.imported not in ("*",):
        got = find_export(index, module, b.imported, hops, seen)
        if got:
            return got
    return [Location(module, 0, 0, b.spec)]


# -- the lookup ------------------------------------------------------------------------------------
def definitions(index: Index, path: str, text: str, offset: int) -> list[Location]:
    line_start = text.rfind("\n", 0, offset) + 1
    head = text[max(line_start, offset - 600) : offset]
    m = _SPEC_AT_CARET.search(head)
    if m is not None:  # the caret is in the path of an import
        rest = re.match(r"""[^'"\n]*""", text[offset : offset + 500])
        spec = m.group(2) + (rest.group(0) if rest else "")
        target = resolve_module(index, path, spec)
        return [Location(target, 0, 0, spec)] if target else []
    tok = token_at(text, offset, r"\w$")
    if tok is None:
        return []
    a, b = tok
    name = text[a:b]
    if re.match(r"\d", name):
        return []
    bindings = index.memo("bindings", path, parse_bindings) or ()
    if a > 0 and text[a - 1] == ".":
        # member access: this.method, or namespace.member
        before = token_at(text, a - 1, r"\w$")
        obj = text[before[0] : before[1]] if before and before[1] == a - 1 else ""
        if obj == "this":
            return declarations(path, text, name, skip=a, methods_only=True)
        call = _REQUIRE_TAIL.search(text, max(0, a - 520), a - 1)
        if call is not None:  # require('./x').name
            module = resolve_module(index, path, call.group(2))
            return find_export(index, module, name) if module else []
        for bind in bindings:
            if bind.local == obj and bind.imported in ("*", "default"):
                module = resolve_module(index, path, bind.spec)
                return find_export(index, module, name) if module else []
        return []
    for bind in bindings:
        if bind.local == name:
            return follow(index, path, bind)
    for bind in bindings:  # the original name of ``import { name as other }``
        if bind.imported == name and re.match(r"\s+as\s", text[b : b + 6]):
            return follow(index, path, bind)
    return declarations(path, text, name, skip=a)


def find_definitions(
    req: Request, snap: Snapshot | None = None, budget: Budget = NO_LIMIT
) -> list[Location]:
    """The definitions of what is at ``req.offset`` (``[]``: nothing found, not code, or out of
    time)."""
    snap = snap or Snapshot()
    if req.syntax not in SYNTAXES or len(req.text) > MAX_FILE_BYTES:
        return []
    path = req.path or ""
    if not path:  # an unsaved tab has no folder to resolve imports against
        return []
    snap = dataclasses.replace(snap, overrides={**snap.overrides, path: req.text})
    offset = max(0, min(req.offset, len(req.text)))
    try:
        index = Index(snap, budget, base=os.path.dirname(path))
        if not index.contains(path):
            return []
        return definitions(index, path, req.text, offset)
    except Cancelled:
        return []
    except (RecursionError, OSError, re.error):
        log.exception("built-in definition lookup failed")
        return []
