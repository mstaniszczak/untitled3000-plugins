"""PHP: go to the definition of the name under the caret without a language server.

* class / interface / trait / enum names (``use`` lines, ``new Foo``, type hints,
  ``Foo::class``, attributes): resolved with the file's ``namespace`` and ``use`` imports,
  then found through Composer (PSR-4, the class map; ``defs_composer.py``), or a search of
  the project's files;
* members: ``$this->method()``, ``$this->property``, ``self::CONST``, ``static::create()``,
  ``parent::__construct()``, ``Foo::bar()``, ``$repo->find()`` when the type of ``$repo``
  is known (a parameter's type, ``= new Foo``, ``/** @var Foo $repo */``, a typed
  property, a method's return type in a chain ``$this->a()->b()``); looked up in the class,
  its parents and traits; an unknown receiver: every method of that name in the project;
* variables: the first place the variable appears in its function (a parameter, the first
  assignment) — what JetBrains calls the declaration;
* functions: ``foo()`` declared in the project or loaded by Composer (``autoload_files``);
* strings that are a class name (``'App\\\\Entity\\\\Post'``): the class.

Declarations come from the outline parser (``outline.py``); text is searched with regular
expressions that have no overlapping quantifiers and bounded runs, so no file can make a
lookup crawl. What a framework adds to strings (Symfony's route names, templates, message
keys) is another plugin's business: its definition provider is asked first.

Markup outside ``<?php … ?>`` is HTML (``defs_markup.py``).
"""

from __future__ import annotations

import os
import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from itertools import islice

from . import defs_composer, defs_markup
from .defs_index import Index, Location, args_end, location, token_at
from .outline import Node, outline


def _words(text: str) -> frozenset[str]:
    return frozenset(text.split())


_IDENT = r"A-Za-z0-9_\u0080-\U0010ffff"
_NAME = r"[A-Za-z_\u0080-\U0010ffff][\w\u0080-\U0010ffff]*"
_QNAME = re.compile(rf"\\?{_NAME}(?:\\{_NAME})*")
_SCALARS = _words(
    "int float string bool array object mixed void null never callable iterable false true "
    "resource numeric"
)
_KEYWORDS = _words(
    "if else elseif while for foreach switch case default break continue return function fn "
    "class interface trait enum extends implements new clone use namespace public protected "
    "private static abstract final readonly const var echo print isset unset empty list array "
    "match throw try catch finally instanceof insteadof as and or xor global yield include "
    "require include_once require_once declare goto exit die"
)
MAX_PARENTS = 10
MAX_GUESSES = 30
MAX_OCCURRENCES = 200  # of a variable looked at to find its type
MAX_CLOSURES = 20  # closures around the caret looked at
WINDOW = 120  # characters before / after a name read to find its type
LINE_WINDOW = 2000  # of a very long line, around the caret
_CLASS_KINDS = frozenset({"class", "interface", "trait", "enum"})
_FUNCTION_KINDS = frozenset({"method", "constructor", "function"})
_MEMBER_KINDS = {
    "method": frozenset({"method", "constructor"}),
    "property": frozenset({"property"}),
    "constant": frozenset({"constant", "enum_member"}),
}


# -- the file's context: namespace and imports --------------------------------------------------
@dataclass
class FileContext:
    path: str
    text: str
    namespace: str = ""
    uses: dict[str, str] = field(default_factory=dict)  # alias (lower) -> FQCN
    functions: dict[str, str] = field(default_factory=dict)  # use function

    def resolve(self, name: str) -> str:
        """The fully qualified name of a class name written in this file."""
        if name.startswith("\\"):
            return name[1:]
        if name[:10].lower() == "namespace\\":  # relative to the current namespace
            rest = name[10:]
            return f"{self.namespace}\\{rest}" if self.namespace else rest
        head, _, rest = name.partition("\\")
        full = self.uses.get(head.lower())
        if full is not None:
            return f"{full}\\{rest}" if rest else full
        return f"{self.namespace}\\{name}" if self.namespace else name


_NAMESPACE = re.compile(r"^[ \t]*namespace[ \t]+([\w\\]{1,300})[ \t]*[;{]", re.M)
_USE_START = re.compile(r"^[ \t]*use[ \t]+(function[ \t]+|const[ \t]+)?", re.M)
MAX_USES = 400  # import statements read from one file
MAX_USE_CHARS = 8000  # characters of one import statement (a long group)


def _class_ranges(nodes: list[Node] | None) -> list[tuple[int, int]]:
    """Where classes, interfaces, traits and enums are: a ``use`` there names traits."""
    return sorted((n.start, n.end) for n in _classes(nodes)) if nodes else []


def file_context(path: str, text: str, nodes: list[Node] | None = None) -> FileContext:
    """The namespace and imports of a file; ``nodes``: its outline, to tell a trait ``use``
    inside a class from an import."""
    ctx = FileContext(path, text)
    m = _NAMESPACE.search(text)
    if m is not None:
        ctx.namespace = m.group(1).strip("\\")
    ranges = _class_ranges(nodes)
    for count, m in enumerate(_USE_START.finditer(text)):
        if count >= MAX_USES:
            break
        a = m.end()
        if any(lo <= m.start() <= hi for lo, hi in ranges):
            continue
        end = text.find(";", a, a + MAX_USE_CHARS)
        if end < 0 or "(" in text[a:end]:
            continue
        kind = (m.group(1) or "").strip()
        body = " ".join(text[a:end].split())
        entries: list[str] = []
        if "{" in body:
            prefix, _, group = body.partition("{")
            for part in group.rstrip("}").split(","):
                if part.strip():
                    entries.append(prefix.strip() + part.strip())
        else:
            entries = [p.strip() for p in body.split(",") if p.strip()]
        for entry in entries:
            full, _, alias = entry.partition(" as ")
            full = full.strip().strip("\\")
            alias = (alias.strip() or full.rsplit("\\", 1)[-1]).lower()
            if kind == "function":
                ctx.functions[alias] = full
            elif kind == "":
                ctx.uses[alias] = full
    return ctx


# -- declarations -------------------------------------------------------------------------------
def _decl_pattern(short: str) -> re.Pattern[str]:
    return re.compile(
        r"^[ \t]*(?:#\[[^\n]{0,500}\][ \t]*)?(?:(?:abstract|final|readonly)[ \t]+){0,3}"
        r"(?:class|interface|trait|enum)[ \t]+(" + re.escape(short) + r")(?![\w\u0080-\U0010ffff])",
        re.M | re.I,
    )


def _walk(nodes: list[Node], namespace: str = "") -> Iterator[tuple[Node, str]]:
    """Every node with the name of the namespace it is in (depth first)."""
    for n in nodes:
        if n.kind == "namespace":
            yield from _walk(n.children, "" if n.name == "\\" else n.name)
            continue
        yield n, namespace
        yield from _walk(n.children, namespace)


def _outline_of(index: Index, path: str) -> list[Node]:
    return index.memo("php-outline", path, lambda t: outline(t, index.budget.check)) or []


def _classes(nodes: list[Node]) -> Iterator[Node]:
    for n, _ in _walk(nodes):
        if n.kind in _CLASS_KINDS:
            yield n


@dataclass
class ClassInfo:
    fqcn: str
    ctx: FileContext
    node: Node | None
    name_at: int  # offset of the class's name in ``ctx.text``; -1: not declared (unknown)

    @property
    def path(self) -> str:
        return self.ctx.path

    @property
    def declared(self) -> bool:
        return self.name_at >= 0


MAX_SCAN_FILES = 400  # files read, outside those named like the class, to find its declaration


def _namespace_of(text: str) -> str:
    nm = _NAMESPACE.search(text)
    return nm.group(1).strip("\\").lower() if nm else ""


def find_class(index: Index, fqcn: str) -> tuple[str, str, int] | None:
    """``(path, text, offset of the declaration's name)`` of a class; None when there is
    none **in that namespace** (a class of the same short name elsewhere is another class)."""
    fqcn = fqcn.strip("\\")
    cache = index.local.setdefault("classes", {})
    assert isinstance(cache, dict)
    key = fqcn.lower()
    if key not in cache:
        cache[key] = _find_class(index, fqcn)
    return cache[key]


def _find_class(index: Index, fqcn: str) -> tuple[str, str, int] | None:
    short = fqcn.rsplit("\\", 1)[-1]
    if not short or short.lower() in _SCALARS:
        return None
    pattern = _decl_pattern(short)
    ns = (fqcn.rsplit("\\", 1)[0] if "\\" in fqcn else "").lower()
    if index.active is not None and index.active[0]:  # the open file declares it
        a_path, a_text = index.active
        m = pattern.search(a_text)
        if m is not None and _namespace_of(a_text) == ns:
            return a_path, a_text, m.start(1)
    path = defs_composer.class_file(index, fqcn)
    if path is not None:
        text = index.read(path)
        m = pattern.search(text) if text is not None else None
        if text is not None and m is not None:
            return path, text, m.start(1)
    # not autoloadable (a project without Composer, a moved file): files named like the
    # class first, then a bounded number of the others
    files = index.files((".php",))
    wanted = short.lower() + ".php"
    named = [f for f in files if os.path.basename(f).lower() == wanted]
    others = [f for f in files if os.path.basename(f).lower() != wanted][:MAX_SCAN_FILES]
    for f in named + others:
        text = index.read(f)
        if text is None or short.lower() not in text.lower():
            continue
        m = pattern.search(text)
        if m is not None and _namespace_of(text) == ns:
            return f, text, m.start(1)
    listed = defs_composer.listed_class_file(index, fqcn)
    if listed is not None:
        text = index.read(listed)
        m = pattern.search(text) if text is not None else None
        if text is not None and m is not None:
            return listed, text, m.start(1)
    return None


def class_info(index: Index, fqcn: str) -> ClassInfo | None:
    found = find_class(index, fqcn)
    if found is None:
        return None
    path, text, at = found
    nodes = _outline_of(index, path)
    ctx = file_context(path, text, nodes)
    node = next((c for c in _classes(nodes) if c.name_start == at), None)
    return ClassInfo(fqcn, ctx, node, at)


def _class_header(info: ClassInfo) -> str:
    """The text from the class name to its ``{`` (``extends`` / ``implements``)."""
    if not info.declared:
        return ""
    text = info.ctx.text
    end = text.find("{", info.name_at, info.name_at + 2000)
    return text[info.name_at : end if end >= 0 else info.name_at + 2000]


def _class_body(info: ClassInfo) -> tuple[int, int]:
    text = info.ctx.text
    if info.node is None:
        return 0, len(text)
    return info.node.name_end, min(info.node.end, len(text))


_NAME_LIST = re.compile(r"[\w\\]+")


def parents(info: ClassInfo) -> list[str]:
    """``extends`` first, then the traits used in the body, then ``implements``."""
    extends: list[str] = []
    implements: list[str] = []
    mode: list[str] | None = None
    for word in _NAME_LIST.findall(_class_header(info)):
        low = word.lower()
        if low == "extends":
            mode = extends
        elif low == "implements":
            mode = implements
        elif mode is not None:
            mode.append(info.ctx.resolve(word))
    traits: list[str] = []
    a, b = _class_body(info)
    text = info.ctx.text
    i = text.find("use", a, b)
    while i >= 0 and len(traits) < 40:
        bol = text.rfind("\n", 0, i) + 1
        after = text[i + 3 : i + 4]
        closure = text[i + 3 : i + 60].lstrip().startswith("(")  # function () use ($x)
        if after.isspace() and not closure and text[bol:i].strip() == "" and i - bol <= 12:
            end = min(
                (e for e in (text.find(";", i, i + 400), text.find("{", i, i + 400)) if e >= 0),
                default=-1,
            )
            if end > 0:
                traits += [
                    info.ctx.resolve(n)
                    for n in _NAME_LIST.findall(text[i + 3 : end])
                    if n.lower() != "insteadof"
                ]
        i = text.find("use", i + 3, b)
    return extends + traits + implements


def _own_member(info: ClassInfo, name: str, kind: str) -> Node | None:
    if info.node is None:
        return None
    wanted = name.lstrip("$")
    for child in info.node.children:
        if child.kind not in _MEMBER_KINDS[kind]:
            continue
        same = child.name.lower() == wanted.lower() if kind == "method" else child.name == wanted
        if same:
            return child
    return None


def find_member(
    index: Index, fqcn: str, name: str, kinds: tuple[str, ...]
) -> tuple[ClassInfo, Node] | None:
    """The member ``name`` of ``fqcn`` or of the first parent / trait / interface that has
    one (breadth-first, at most :data:`MAX_PARENTS` classes); ``kinds`` in order of
    preference."""
    queue, seen = [fqcn], set()
    while queue and len(seen) < MAX_PARENTS:
        cur = queue.pop(0)
        if cur.lower() in seen:
            continue
        seen.add(cur.lower())
        info = class_info(index, cur)
        if info is None:
            continue
        for kind in kinds:
            sym = _own_member(info, name, kind)
            if sym is not None:
                return info, sym
        queue += parents(info)
    return None


def _member_location(info: ClassInfo, sym: Node, title: str = "") -> Location:
    return location(info.path, info.ctx.text, sym.name_start, title)


def _class_location(info: ClassInfo) -> Location:
    return location(info.path, info.ctx.text, max(info.name_at, 0), info.fqcn)


# -- types ----------------------------------------------------------------------------------------
_VAR_TYPE = r"[?\w\\|<>]{1,200}(?:,[ \t]?[?\w\\|<>]{1,200}){0,8}"


def _first_class_type(ctx: FileContext, types: str) -> str | None:
    """The first class in a type (``?Foo``, ``Foo|null``, ``Collection<int, Foo>``)."""
    types = types[: types.find("<")] if "<" in types else types
    for t in re.split(r"[|&()?\s]+", types[:400]):
        t = t.strip()
        if not t or t.lower() in _SCALARS:
            continue
        if t.lower() in ("self", "static", "$this"):
            return "self"
        if _QNAME.fullmatch(t):
            return ctx.resolve(t)
    return None


def property_type(info: ClassInfo, node: Node) -> str | None:
    """The class of a property: its declared type (the outline has it), else the ``@var``
    of the docblock above it."""
    declared = node.detail[2:] if node.detail.startswith(": ") else ""
    if declared:
        t = _first_class_type(info.ctx, declared)
        if t is not None:
            return info.fqcn if t == "self" else t
    text = info.ctx.text
    head = text[max(0, node.start - 600) : node.start]
    doc = head.rfind("/**")
    if doc >= 0:
        m = re.search(r"@var[ \t]+(" + _VAR_TYPE + r")", head[doc:])
        if m is not None:
            t = _first_class_type(info.ctx, m.group(1))
            if t is not None:
                return info.fqcn if t == "self" else t
    return None


_RETURN_TAG = re.compile(r"@return[ \t]+([?\w\\|<>,]{1,300})")


def method_return_type(info: ClassInfo, sym: Node) -> str | None:
    text = info.ctx.text
    i = text.find("(", sym.name_end)
    if 0 <= i < sym.name_end + 20:
        j = args_end(text, i + 1)
        m = re.match(r"\s{0,40}:\s{0,40}([?\w\\|&()]{1,300})", text[j + 1 : j + 400])
        if m is not None:
            t = _first_class_type(info.ctx, m.group(1))
            if t is not None:
                return info.fqcn if t == "self" else t
    head = text[max(0, sym.start - 800) : sym.start]
    doc = head.rfind("/**")
    if doc >= 0:
        r = _RETURN_TAG.search(head, doc)
        if r is not None:
            t = _first_class_type(info.ctx, r.group(1))
            if t is not None:
                return info.fqcn if t == "self" else t
    return None


# -- the code around the caret ------------------------------------------------------------------
def in_php(text: str, offset: int) -> bool:
    """Is ``offset`` inside ``<?php … ?>`` (or a file that never leaves PHP)?"""
    open_at = max(text.rfind("<?php", 0, offset), text.rfind("<?=", 0, offset))
    if open_at < 0:
        return False
    return text.rfind("?>", open_at, offset) < 0


def _string_at(line: str, col: int) -> tuple[int, int, str] | None:
    """The quoted string of the line containing column ``col``: ``(start, end, quote)``
    of its contents."""
    i, n = 0, len(line)
    while i < n:
        ch = line[i]
        if ch in "'\"":
            j = i + 1
            while j < n and line[j] != ch:
                j += 2 if line[j] == "\\" else 1
            if i < col <= j or (col == i + 1):
                return i + 1, min(j, n), ch
            i = j + 1
            continue
        if line[i : i + 2] in ("//", "/*") or (ch == "#" and line[i : i + 2] != "#["):
            return None
        i += 1
    return None


_CLOSURE = re.compile(r"\b(?:function|fn)\s{0,20}&?\s{0,20}\(")


def _enclosing_function(nodes: list[Node], text: str, offset: int) -> tuple[int, int] | None:
    """Character range of the innermost function or method around ``offset``."""
    best: tuple[int, int] | None = None
    for n, _ in _walk(nodes):
        around = n.kind in _FUNCTION_KINDS and n.start <= offset <= n.end
        if around and (best is None or n.start >= best[0]):
            best = (n.start, n.end)
    if best is None:
        return None
    # closures: ``function (…) use (…) {`` / ``fn (…) =>`` nested in the method
    a, b = best
    inner = list(_CLOSURE.finditer(text, a, offset))[-MAX_CLOSURES:]
    for m in reversed(inner):
        start = m.start()
        if start == a:
            break
        brace = text.find("{", start)
        if text.startswith("fn", start):
            return start, b
        if 0 <= brace < offset:
            end = _matching_brace(text, brace)
            if end >= offset:
                return start, end
    return best


def _matching_brace(text: str, i: int) -> int:
    depth = 0
    for j in range(i, len(text)):
        ch = text[j]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return j
    return len(text)


def _current_class(ctx: FileContext, nodes: list[Node], offset: int) -> ClassInfo | None:
    for n, ns in _walk(nodes):
        if n.kind in _CLASS_KINDS and n.start <= offset <= n.end:
            return ClassInfo(f"{ns}\\{n.name}" if ns else n.name, ctx, n, n.name_start)
    return None


def _occurrences(scope: str, var: str) -> Iterator[int]:
    """Offsets of ``$var`` (not part of a longer name) in ``scope``."""
    needle = "$" + var
    i = scope.find(needle)
    n = 0
    while i >= 0 and n < MAX_OCCURRENCES:
        end = i + len(needle)
        if not (end < len(scope) and (scope[end].isalnum() or scope[end] == "_")):
            n += 1
            yield i
        i = scope.find(needle, end)


_PARAM_BEFORE = re.compile(
    r"(\([\w\\&|?]{1,100}\)(?:\|[?\w\\|]{1,60})?|[?\w\\|]{1,100})"
    r"\s{1,40}(?:&\s{0,10})?(?:\.\.\.\s{0,10})?\Z"
)
_VAR_BEFORE = re.compile(r"@var[ \t]{1,20}([?\w\\|<>,]{1,100})[ \t]{1,20}\Z")
_CATCH_BEFORE = re.compile(r"catch\s{0,10}\(\s{0,10}([\w\\|]{1,100})\s{1,20}\Z")
_PARAM_AFTER = re.compile(r"\s{0,20}[,)=]")
_NEW_AFTER = re.compile(r"\s{0,20}=\s{0,20}new\s{1,20}([\w\\]{1,200})")
_FACTORY_AFTER = re.compile(
    r"\s{0,20}=\s{0,20}([\w\\]{1,200})::(?:new|create|from|getInstance)\w{0,40}\s{0,20}\("
)


def variable_type(ctx: FileContext, scope: str, var: str) -> str | None:
    spots = list(_occurrences(scope, var))
    for before_re, after_re in (
        (_PARAM_BEFORE, _PARAM_AFTER),  # a typed parameter
        (None, _NEW_AFTER),  # $x = new Foo
        (_VAR_BEFORE, None),  # @var Foo $x
        (_CATCH_BEFORE, None),  # catch (Foo $x
        (None, _FACTORY_AFTER),  # $x = Foo::create()
    ):
        for i in spots:
            end = i + len(var) + 1
            if before_re is not None:
                m = before_re.search(scope, max(0, i - WINDOW), i)
                if m is None or m.end() != i:
                    continue
                if after_re is not None and after_re.match(scope, end) is None:
                    continue
            else:
                assert after_re is not None
                m = after_re.match(scope, end)
                if m is None:
                    continue
            t = _first_class_type(ctx, m.group(1))
            if t is not None and t != "self":
                return t
    return None


@dataclass
class _Seg:
    name: str  # "$this", "$repo", "Foo", "find"
    call: bool


_IDENT_CHAR = re.compile(f"[{_IDENT}\\\\]")


def _chain_before(text: str, end: int) -> list[_Seg] | None:
    """The receiver chain that ends at ``end`` (just before ``->`` / ``::``):
    ``$this->repo->findBy(…)`` → [$this, repo, findBy()]. None when it is not one."""
    segs: list[_Seg] = []
    i = end
    while len(segs) < 30:
        j = i
        while j > 0 and text[j - 1] in " \t\r\n":
            j -= 1
        call = False
        if j > 0 and text[j - 1] == ")":
            depth, k = 0, j - 1
            while k >= 0:
                if text[k] == ")":
                    depth += 1
                elif text[k] == "(":
                    depth -= 1
                    if depth == 0:
                        break
                k -= 1
            if k < 0:
                return None
            call, j = True, k
            while j > 0 and text[j - 1] in " \t":
                j -= 1
        k = j
        while k > 0 and _IDENT_CHAR.match(text[k - 1]):
            k -= 1
        if k > 0 and text[k - 1] == "$":
            k -= 1
        name = text[k:j]
        if not name:
            return None
        segs.append(_Seg(name, call))
        if name.startswith("$"):
            break  # a variable starts the chain
        p = k
        while p > 0 and text[p - 1] in " \t\r\n":
            p -= 1
        if text[max(0, p - 3) : p] == "?->":
            i = p - 3
        elif text[max(0, p - 2) : p] in ("->", "::"):
            i = p - 2
        else:
            break
    segs.reverse()
    return segs


def _eval_chain(
    index: Index,
    ctx: FileContext,
    current: ClassInfo | None,
    scope: str,
    segs: list[_Seg],
) -> str | None:
    """The class of the value the chain evaluates to (None: unknown)."""
    if not segs:
        return None
    head = segs[0]
    t: str | None
    if head.name == "$this":
        t = current.fqcn if current else None
    elif head.name.startswith("$"):
        t = variable_type(ctx, scope, head.name[1:])
    elif head.name.lower() in ("self", "static"):
        t = current.fqcn if current else None
    elif head.name.lower() == "parent":
        ps = parents(current) if current else []
        t = ps[0] if ps else None
    elif head.call:
        return None  # a function's result
    else:
        t = ctx.resolve(head.name)
    for seg in segs[1:]:
        if t is None:
            return None
        kinds = ("method",) if seg.call else ("property",)
        hit = find_member(index, t, seg.name, kinds)
        if hit is None:
            return None
        info, sym = hit
        t = method_return_type(info, sym) if seg.call else property_type(info, sym)
    return t


# -- the entry point ------------------------------------------------------------------------------
def definitions(index: Index, path: str, text: str, offset: int) -> list[Location]:
    if not in_php(text, offset):
        return defs_markup.definitions(index, path, text, offset, "php")
    line, bol = _line(text, offset)
    col = offset - bol
    if len(line) > 2 * LINE_WINDOW:  # a minified one-liner: look around the caret only
        lo = max(0, col - LINE_WINDOW)
        line, bol, col = line[lo : col + LINE_WINDOW], bol + lo, col - lo
    s = _string_at(line, col)
    if s is not None:
        return _string_definitions(index, line, s)
    return _code_definitions(index, path, text, offset)


def _line(text: str, offset: int) -> tuple[str, int]:
    bol = text.rfind("\n", 0, offset) + 1
    eol = text.find("\n", offset)
    return text[bol : eol if eol >= 0 else len(text)], bol


_CLASS_STRING = re.compile(rf"\\?[A-Z]\w{{0,100}}(?:\\\\?{_NAME}){{1,20}}")


def _string_definitions(index: Index, line: str, s: tuple[int, int, str]) -> list[Location]:
    a, b, _q = s
    value = line[a:b]
    if _CLASS_STRING.fullmatch(value):  # 'App\\Entity\\Post'
        info = class_info(index, value.replace("\\\\", "\\"))
        return [_class_location(info)] if info is not None and info.declared else []
    return []


def _code_definitions(index: Index, path: str, text: str, offset: int) -> list[Location]:
    tok = token_at(text, offset, _IDENT + r"\\$")
    if tok is None:
        return []
    a, b = tok
    word = text[a:b]
    # a variable: ``$name`` (the caret on ``$`` or the name)
    if "$" in word:
        dollar = word.rfind("$")
        a += dollar
        word = word[dollar:]
    word = word.rstrip("\\")
    if not word or word == "$":
        return []
    nodes = _outline_of_text(index, path, text)
    ctx = file_context(path, text, nodes)
    current = _current_class(ctx, nodes, offset)
    scope_range = _enclosing_function(nodes, text, offset)
    scope = text[scope_range[0] : scope_range[1]] if scope_range else text

    before = text[max(0, a - 400) : a].rstrip()
    after = text[b : b + 200].lstrip()
    is_call = after.startswith("(")
    member_arrow = before.endswith("->")
    member_static = before.endswith("::")

    if member_arrow or member_static:
        op_len = 3 if before.endswith("?->") else 2
        chain = _chain_before(text, len(text[:a].rstrip()) - op_len)
        name = word.lstrip("$")
        kinds: tuple[str, ...]
        if member_static:
            if word.startswith("$"):
                kinds = ("property",)
            elif name == "class":
                kinds = ()
            elif is_call:
                kinds = ("method",)
            else:
                kinds = ("constant", "property", "method")
        else:
            kinds = ("method", "property") if is_call else ("property", "method")
        t = _eval_chain(index, ctx, current, scope, chain) if chain else None
        if t is not None:
            if not kinds:
                info = class_info(index, t)
                return [_class_location(info)] if info and info.declared else []
            hit = find_member(index, t, name, kinds)
            if hit is not None:
                return [_member_location(hit[0], hit[1], f"{hit[0].fqcn}::{hit[1].name}")]
            info = class_info(index, t)
            if info is not None and info.declared and not is_call:
                return []
        if member_arrow:
            return _guess_members(index, name, is_call)
        return []

    if word.startswith("$"):
        return _variable_definition(path, text, a, word, scope_range, current)

    low = word.lower()
    if low in ("self", "static") and current is not None and current.declared:
        return [_class_location(current)]
    if low == "parent" and current is not None:
        ps = parents(current)
        info = class_info(index, ps[0]) if ps else None
        return [_class_location(info)] if info and info.declared else []
    if low in _KEYWORDS or low in _SCALARS:
        return []
    prev_word = re.search(r"(\w{1,100})\s{0,50}\Z", before[-160:])
    prev = prev_word.group(1).lower() if prev_word else ""
    imported = re.search(r"\buse\s{1,20}(?:function|const)\s{0,20}\Z", before[-60:]) is not None
    if not imported and (
        prev == "function" or (prev == "const" and not after.startswith(("\\", ";", ",")))
    ):
        return []  # the name being declared
    if after.startswith(":") and not after.startswith("::") and before.endswith(("(", ",")):
        return []  # a named argument
    if is_call and prev != "new" and not _attribute_name_at(text, a):
        return _function_definitions(index, ctx, word)
    # an import (``use`` at the start of a line) or any other class name
    line_text, bol = _line(text, offset)
    imp = re.match(r"[ \t]*use[ \t]+(function[ \t]+|const[ \t]+)?", line_text)
    if imp is not None and "(" not in line_text and not _in_class(nodes, offset):
        group = re.match(r"use\s+(?:function\s+|const\s+)?([\w\\]+\\)\{", _statement(text, bol))
        alias = ctx.uses.get(low) if re.search(r"\bas\Z", before[-20:]) else None
        fqcn = alias or ((group.group(1) if group else "") + word).strip("\\")
        kind = (imp.group(1) or "").strip()
        if kind == "function":
            return _function_definitions(index, ctx, fqcn, absolute=True)
        if kind == "const":
            return _constant_definitions(index, fqcn.rsplit("\\", 1)[-1])
    else:
        fqcn = ctx.resolve(word)
    info = class_info(index, fqcn)
    if info is None and "\\" not in word:
        info = class_info(index, word)  # a global class written without a use line
    if info is not None and info.declared:
        return [_class_location(info)]
    if word.isupper() or "_" in word:
        return _constant_definitions(index, word)
    return []


def _in_class(nodes: list[Node], offset: int) -> bool:
    return any(c.start <= offset <= c.end for c in _classes(nodes))


def _attribute_name_at(text: str, a: int) -> bool:
    """Is the name starting at ``a`` the name of an attribute: right after ``#[`` or after a
    comma of the same ``#[ … ]`` group, not inside the arguments of one?"""
    h = text.rfind("#[", max(0, a - 2000), a)
    if h < 0:
        return False
    brackets, parens, last, i = 1, 0, "[", h + 2
    while i < a:
        ch = text[i]
        if ch in "'\"":  # a string argument
            j = i + 1
            while j < a and text[j] != ch:
                j += 2 if text[j] == "\\" else 1
            i, last = j + 1, ch
            continue
        if ch == "(":
            parens += 1
        elif ch == ")":
            parens -= 1
        elif ch == "[":
            brackets += 1
        elif ch == "]":
            brackets -= 1
            if brackets == 0:
                return False  # the group was closed before the name
        if not ch.isspace():
            last = ch
        i += 1
    return brackets == 1 and parens == 0 and last in "[,"


def _outline_of_text(index: Index, path: str, text: str) -> list[Node]:
    """The outline of the open file (its text, not the disk's)."""
    return outline(text, index.budget.check)


def _statement(text: str, bol: int) -> str:
    """The ``use`` statement around the line starting at ``bol`` (a group import spans
    lines: ``use App\\{`` … ``};``), joined on one line."""
    start = text.rfind(";", 0, bol) + 1
    head = text.rfind("\nuse ", 0, bol + 1)
    start = max(start, head + 1 if head >= 0 else 0)
    end = text.find(";", bol)
    return " ".join(text[start : end if end >= 0 else min(len(text), start + 2000)].split())


def _variable_definition(
    path: str,
    text: str,
    a: int,
    word: str,
    scope_range: tuple[int, int] | None,
    current: ClassInfo | None,
) -> list[Location]:
    if word == "$this":
        return [_class_location(current)] if current is not None and current.declared else []
    lo, hi = scope_range if scope_range else (0, len(text))
    i = lo
    while True:
        i = text.find(word, i, hi)
        if i < 0:
            return []
        end = i + len(word)
        if end < len(text) and (text[end].isalnum() or text[end] == "_" or ord(text[end]) > 127):
            i = end
            continue
        if i == a:
            return []  # already at the first appearance
        return [location(path, text, i, word)]


def _project_php(index: Index) -> list[str]:
    files = index.files((".php",))
    if index.root is None:
        return files
    src = os.path.join(index.root, "src") + os.sep
    # the project's own code first (src/), then the rest (tests, lib …)
    return sorted(files, key=lambda f: (not f.startswith(src), f))


def _guess_members(index: Index, name: str, is_call: bool) -> list[Location]:
    """A receiver of unknown type: the project's methods (properties) named ``name``."""
    kinds = _MEMBER_KINDS["method"] if is_call else _MEMBER_KINDS["property"]
    out: list[Location] = []
    for f in _project_php(index):
        text = index.read(f)
        if text is None or name not in text:
            continue
        for cls in _classes(_outline_of(index, f)):
            for child in cls.children:
                same = child.name.lower() == name.lower() if is_call else child.name == name
                if child.kind in kinds and same:
                    out.append(location(f, text, child.name_start, name))
                    if len(out) >= MAX_GUESSES:
                        return out
    return out


def _function_definitions(
    index: Index, ctx: FileContext, word: str, *, absolute: bool = False
) -> list[Location]:
    """The declarations of the function a call names: an imported one (``use function``),
    else the one of the current namespace, else the global one; Composer's helper files too."""
    name = word.rsplit("\\", 1)[-1]
    if absolute or word.startswith("\\"):
        wanted = [word.strip("\\")]
    elif "\\" in word:
        wanted = [ctx.resolve(word)]
    else:
        imported = ctx.functions.get(word.lower())
        if imported:
            wanted = [imported]
        else:
            wanted = ([f"{ctx.namespace}\\{word}"] if ctx.namespace else []) + [word]
    wanted = [w.lower() for w in wanted]

    found: dict[int, list[Location]] = {}

    def collect(path: str, text: str, nodes: list[Node]) -> None:
        for n, ns in _walk(nodes):
            if n.kind != "function" or n.name.lower() != name.lower():
                continue
            fq = f"{ns}\\{n.name}".lower() if ns else n.name.lower()
            if fq in wanted:
                same = found.setdefault(wanted.index(fq), [])
                if len(same) < MAX_GUESSES:  # each costs a walk over the text
                    same.append(location(path, text, n.name_start, name))

    collect(ctx.path, ctx.text, _outline_of_text(index, ctx.path, ctx.text))
    if 0 in found:
        return found[0]
    seen = 0
    for f in _project_php(index) + defs_composer.function_files(index):
        if f == ctx.path:
            continue
        text = index.read(f)
        if text is None or name.lower() not in text.lower():
            continue
        collect(f, text, _outline_of(index, f))
        seen += sum(len(v) for v in found.values())
        if seen >= MAX_GUESSES:
            break
    return found[min(found)] if found else []


def _constant_definitions(index: Index, name: str) -> list[Location]:
    define = re.compile(r"""\bdefine\s{0,20}\(\s{0,20}['"](""" + re.escape(name) + r""")['"]""")
    out: list[Location] = []
    for f in _project_php(index):
        text = index.read(f)
        if text is None or name not in text:
            continue
        for n, _ in _walk(_outline_of(index, f)):
            if n.kind == "constant" and n.name == name and n.visibility == "":
                out.append(location(f, text, n.name_start, name))
                if len(out) >= MAX_GUESSES:
                    return out
        for m in islice(define.finditer(text), MAX_GUESSES):
            out.append(location(f, text, m.start(1), name))
        if len(out) >= MAX_GUESSES:
            break
    return out
