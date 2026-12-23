"""Twig: what is under the caret in a template (the part that is Symfony's own).

* a function ``{{ asset(...) }}``, a filter ``{{ x|trans }}``, a test ``is divisible by`` ->
  the Twig extension of the project that registers it: ``new TwigFunction('name', ...)``
  (the method when the callable names one in the same class: ``[$this, 'method']``,
  ``$this->m(...)``), ``#[AsTwigFunction('name')]`` / ``#[AsTwigFilter]`` /
  ``#[AsTwigTest]``; extensions in ``vendor/`` are not read (a language server has them);
* ``{% extends / include / embed / import / from / use %}``, ``include()``, ``source()``
  and any ``'....twig'`` string -> the template (``templates/``, ``@Bundle/...`` in the
  project's own bundles and ``vendor/`` packages, the paths of ``config/packages/twig.yaml``);
* ``'user.form.name'|trans`` (``t('...')``, any string that is a message key) -> the key in
  the translation files (``translations.py``);
* ``asset('images/logo.png')`` -> the file in ``public/`` or ``assets/``;
  ``stimulus_controller('hello')`` -> the controller (``stimulus.py``);
* outside Twig tags: the Stimulus attributes (``stimulus.py``).

Blocks and macros are the language server's; route names (``path('x')``) are answered by
the plugin's route reading (``main.py``).
"""

from __future__ import annotations

import os
import re

from . import stimulus, translations
from .index import Location, ProjectIndex, location, token_at

MAX_VENDOR_ENTRIES = 1000
MAX_RESULTS = 20
MAX_YAML_LINES = 5000
CONTEXT = 300  # characters around a name that decide what it is
STRING_WINDOW = 4000
_TEMPLATE_CALL = re.compile(
    r"(?:\b(?:render|renderView|renderBlock|renderForm|include|source|Template|template_from_string)"
    r"\s*\(\s*(?:\[\s*)?"
    r"|\{%-?\s*(?:extends|include|embed|import|from|use|form_theme\s+\w+(?:\s+with)?)\s+(?:\[\s*)?"
    r"|\btemplate\s*[:=]\s*)$"
)
_ROUTE_CALL = re.compile(r"\b(?:path|url)\s*\(\s*$")
_ASSET_CALL = re.compile(r"\b(?:asset|absolute_url\s*\(\s*asset|importmap)\s*\(\s*$")
_STIMULUS_CALL = re.compile(r"\b(?:stimulus_controller|stimulus_target|stimulus_action)\s*\(\s*$")
_STIMULUS_ACTION_2ND = re.compile(r"\bstimulus_action\s*\(\s*(['\"])([\w\-/]+)\1\s*,\s*$")


def template_call_before(before: str) -> bool:
    return _TEMPLATE_CALL.search(before) is not None


# -- Twig tags ------------------------------------------------------------------------------------
def _twig_region(text: str, offset: int) -> tuple[int, int, str] | None:
    """The ``{{ … }}`` / ``{% … %}`` around ``offset``: (start, end, kind)."""
    a = max(text.rfind("{{", 0, offset + 1), text.rfind("{%", 0, offset + 1))
    if a < 0:
        return None
    kind = text[a : a + 2]
    close = "}}" if kind == "{{" else "%}"
    end = text.find(close, a + 2)
    if end < 0:
        end = len(text)
    # a tag closed before the caret: we are outside
    if end + 2 <= offset:
        return None
    return a, end, kind


def _string_in(text: str, a: int, b: int, offset: int) -> tuple[int, int] | None:
    i = a
    while i < b:
        ch = text[i]
        if ch in "'\"":
            j = i + 1
            while j < b and text[j] != ch:
                j += 2 if text[j] == "\\" else 1
            if i < offset <= j:
                return i + 1, min(j, b)
            i = j + 1
            continue
        i += 1
    return None


# -- templates ------------------------------------------------------------------------------------
def twig_paths_in(text: str, root: str) -> list[tuple[str, str | None]]:
    """``(folder, namespace or None)`` from the ``paths`` of ``config/packages/twig.yaml``.
    A plain pass over the lines (no pattern with runs of spaces)."""
    out: list[tuple[str, str | None]] = []
    in_paths = False
    for line in text.split("\n")[:MAX_YAML_LINES]:
        stripped = line.strip()
        if not in_paths:
            if (
                line[:1] in (" ", "\t")
                and stripped.startswith("paths")
                and stripped[5:].strip() == ":"
            ):
                in_paths = True
            continue
        if not stripped or stripped.startswith("#"):
            continue
        key, colon, value = stripped.partition(":")
        key = key.strip().strip("'\"")
        value = value.strip().strip("'\"")
        if line[:1] not in (" ", "\t") or not colon or not key or "'" in key or '"' in key:
            in_paths = False
            continue
        if not all(ch.isalnum() or ch == "_" for ch in value):
            in_paths = False
            continue
        folder = key.replace("%kernel.project_dir%", root)
        if not os.path.isabs(folder):
            folder = os.path.join(root, folder)
        out.append((folder, value if value not in ("", "~", "null") else None))
    return out


def _twig_paths(index: ProjectIndex) -> list[tuple[str, str | None]]:
    if index.root is None:
        return []
    text = index.read(os.path.join(index.root, "config", "packages", "twig.yaml")) or ""
    return twig_paths_in(text, index.root)


def _bundle_dirs(index: ProjectIndex, ns: str) -> list[str]:
    """``vendor/*/*`` packages that may be the bundle ``@Ns`` (``WebProfiler`` →
    ``symfony/web-profiler-bundle``)."""
    if index.root is None:
        return []
    want = re.sub(r"[^a-z]", "", ns.lower())
    vendor = os.path.join(index.root, "vendor")
    out: list[str] = []
    try:
        owners = sorted(os.listdir(vendor))[:MAX_VENDOR_ENTRIES]
    except OSError:
        return out
    for owner in owners:
        index.budget.check()
        d = os.path.join(vendor, owner)
        try:
            packages = sorted(os.listdir(d))[:MAX_VENDOR_ENTRIES]
        except OSError:
            continue
        for pkg in packages:
            index.budget.check()
            flat = re.sub(r"[^a-z]", "", pkg.lower()).removesuffix("bundle")
            if flat and (flat == want or flat.endswith(want) or want.endswith(flat)):
                out.append(os.path.join(d, pkg))
    return out


def _project_bundle_dirs(index: ProjectIndex, ns: str) -> list[str]:
    """Folders of the project's own bundles named ``@Ns``: Symfony takes a bundle's
    templates from the folder of its class (``Modules/FooBundle/FooBundle.php`` →
    ``@Foo`` in ``Modules/FooBundle/Resources/views``), which needs not be in vendor/."""
    want = f"{ns}Bundle.php".lower()
    return [
        os.path.dirname(f) for f in index.files([".php"]) if os.path.basename(f).lower() == want
    ]


def template_files(index: ProjectIndex, name: str) -> list[str]:
    name = name.strip()
    if not name or index.root is None:
        return []
    candidates: list[str] = []
    root = index.root
    if name.startswith("@"):
        ns, _, rest = name[1:].partition("/")
        candidates.append(os.path.join(root, "templates", "bundles", f"{ns}Bundle", rest))
        if ns == "App":
            candidates.append(os.path.join(root, "templates", rest))
        for folder, fns in _twig_paths(index):
            if fns == ns:
                candidates.append(os.path.join(folder, rest))
        for d in _project_bundle_dirs(index, ns) + _bundle_dirs(index, ns):
            candidates += [
                os.path.join(d, "templates", rest),
                os.path.join(d, "Resources", "views", rest),
                os.path.join(d, "src", "Resources", "views", rest),
            ]
    else:
        candidates.append(os.path.join(root, "templates", name))
        for folder, fns in _twig_paths(index):
            if fns is None:
                candidates.append(os.path.join(folder, name))
    seen: list[str] = []
    for c in candidates:
        c = os.path.normpath(c)
        if index.is_file(c) and c not in seen:
            seen.append(c)
    return seen


def template_definitions(index: ProjectIndex, name: str) -> list[Location]:
    return [Location(f, 0, 0, f"template {name}") for f in template_files(index, name)]


def _asset_definitions(index: ProjectIndex, name: str) -> list[Location]:
    if index.root is None or not name:
        return []
    out = []
    for base in ("public", "assets", ""):
        p = os.path.normpath(os.path.join(index.root, base, name.lstrip("/")))
        if index.is_file(p):
            out.append(Location(p, 0, 0, name))
    return out[:1]


# -- extensions -----------------------------------------------------------------------------------
# also the names of Twig 1 / 2 (``new \\Twig_SimpleFunction('x', …)``)
_KIND_CLASS = {
    "function": r"(?:TwigFunction|Twig_SimpleFunction|Twig_Function)",
    "filter": r"(?:TwigFilter|Twig_SimpleFilter|Twig_Filter)",
    "test": r"(?:TwigTest|Twig_SimpleTest|Twig_Test)",
}
_ATTR_CLASS = {"function": "AsTwigFunction", "filter": "AsTwigFilter", "test": "AsTwigTest"}


def _project_php(index: ProjectIndex) -> list[str]:
    if index.root is None:
        return []
    src = os.path.join(index.root, "src") + os.sep
    public = os.path.join(index.root, "public")
    files = [f for f in index.files((".php",)) if not f.startswith(public)]
    return sorted(files, key=lambda f: (not f.startswith(src), f))


def _method_in(path: str, text: str, method: str) -> Location | None:
    m = re.search(r"\bfunction\s+&?(" + re.escape(method) + r")\s*\(", text, re.I)
    return location(path, text, m.start(1), m.end(1), f"{method}()") if m else None


def extension_definitions(index: ProjectIndex, kind: str, name: str) -> list[Location]:
    """Where the Twig ``kind`` (function / filter / test) ``name`` is registered in the
    project's own PHP files."""
    n = re.escape(name)
    reg = re.compile(
        r"new\s+(?:\\?[\w\\]*\\)?"
        + _KIND_CLASS[kind]
        + r"\s*\(\s*(?:name\s*:\s*)?(['\"])("
        + n
        + r")\1"
    )
    attr = re.compile(
        r"#\[\s*(?:\\?[\w\\]*\\)?"
        + _ATTR_CLASS[kind]
        + r"\s*\(\s*(?:name\s*:\s*)?(['\"])("
        + n
        + r")\1"
    )
    out: list[Location] = []
    for f in _project_php(index):
        text = index.read(f)
        if text is None or name not in text or "Twig" not in text:
            continue
        for m in reg.finditer(text):
            out.append(
                _callable_target(f, text, m)
                or location(f, text, m.start(2), m.end(2), f"Twig {kind} {name}")
            )
        for m in attr.finditer(text):
            fm = re.compile(r"\bfunction\s+(\w+)\s*\(").search(text, m.end())
            if fm is not None:
                out.append(location(f, text, fm.start(1), fm.end(1), f"Twig {kind} {name}"))
            else:
                out.append(location(f, text, m.start(2), m.end(2), f"Twig {kind} {name}"))
        if len(out) >= MAX_RESULTS:
            break
    return out[:MAX_RESULTS]


_CALLABLES = (
    re.compile(r"\s*,\s*\[\s*(\$this|self::class|static::class)\s*,\s*['\"](\w+)['\"]"),
    re.compile(r"\s*,\s*(\$this)->(\w+)\s*\(\s*\.\.\.\s*\)"),
)


def _callable_target(path: str, text: str, m: re.Match[str]) -> Location | None:
    """The method of the same class a ``new TwigFunction('name', [$this, 'method'])`` points
    at (a callable that names another class is not followed: the registration is shown)."""
    for pattern in _CALLABLES:
        c = pattern.match(text, m.end())
        if c is not None:
            return _method_in(path, text, c.group(2))
    return None


# -- the entry point ------------------------------------------------------------------------------
def definitions(index: ProjectIndex, path: str, text: str, offset: int) -> list[Location]:
    region = _twig_region(text, offset)
    if region is None:
        return stimulus.definitions(index, text, offset)
    a, b, kind = region
    s = _string_in(text, max(a + 2, offset - STRING_WINDOW), min(b, offset + STRING_WINDOW), offset)
    if s is not None:
        return _string_definitions(index, text, s, a)
    tok = token_at(text, offset, r"\w")
    if tok is None:
        return []
    ta, tb = tok
    word = text[ta:tb]
    before = text[max(a + 2, ta - CONTEXT) : ta]
    after = text[tb : min(b, tb + CONTEXT)]
    tag = re.match(r"\s*-?\s*(\w+)", text[a + 2 : min(b, a + 2 + CONTEXT)])
    tag_name = tag.group(1) if (tag and kind == "{%") else ""

    if tag_name == "block":
        return []  # blocks are the language server's
    if kind == "{%" and before.strip("- \t") == "":
        return []  # the tag's own name ({% if %})
    if re.search(r"\|\s*$", before):
        return extension_definitions(index, "filter", word)
    if (
        kind == "{%"
        and tag_name in ("filter", "apply")
        and re.search(r"(?:filter|apply)\s+$", before)
    ):
        return extension_definitions(index, "filter", word)
    if re.search(r"\bis\s+(?:not\s+)?(?:\w+\s+)?$", before) and not after.lstrip().startswith("("):
        return extension_definitions(index, "test", word)
    if after.lstrip().startswith("("):
        if re.search(r"\.\s*$", before):
            return []  # a macro or a method: the language server's
        return extension_definitions(index, "function", word)
    if re.search(r"\bis\s+(?:not\s+)?$", before):
        return extension_definitions(index, "test", word)
    return []


def _string_definitions(
    index: ProjectIndex, text: str, s: tuple[int, int], tag_start: int
) -> list[Location]:
    sa, sb = s
    value = text[sa:sb]
    before = text[max(tag_start, sa - 1 - CONTEXT) : sa - 1]
    if _ROUTE_CALL.search(before):
        return []  # main.py: the routes (live or static)
    if template_call_before(before) or value.endswith(".twig"):
        return template_definitions(index, value)
    if _ASSET_CALL.search(before):
        return _asset_definitions(index, value)
    if _STIMULUS_CALL.search(before):
        return stimulus.controller(index, value)
    m = _STIMULUS_ACTION_2ND.search(before)
    if m is not None:
        return stimulus.method(index, m.group(2), value)
    # a message key: 'a.b.c'|trans, t('a.b.c') — or any string that is one (a variable
    # translated later: {% set label = 'a.b.c' %})
    after = text[sb + 1 : sb + 1 + CONTEXT]
    if (
        translations.is_twig_trans(after)
        or translations.is_trans_call(before)
        or translations.looks_like_key(value)
    ):
        return translations.key_definitions(index, value, translations.twig_domain(text, after))
    return []
