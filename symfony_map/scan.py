"""The static reading of a Symfony project: what its source says without running it.

* routes — ``#[Route]`` attributes on controllers (class prefix + method), and the plain
  entries of ``config/routes.yaml`` / ``config/routes/*.yaml`` (``path`` + ``controller``);
* templates — the ``*.twig`` files below ``templates/``, and where a template is used;
* console commands — ``#[AsCommand]``;
* Doctrine entities — ``#[ORM\\Entity]`` classes, their columns and associations.

Routes that only exist at run time (bundles, imported resources with prefixes, route
loaders) are not seen: the live reading (``console.py``) has them. The project's files come
from the editor's own list (``paths``: relative, ``/``); nothing here walks the disk, and a
file is read only when it lies inside the project folder (links resolved)."""

from __future__ import annotations

import json
import re
from bisect import bisect_left, bisect_right
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from . import php
from .index import Budget, inside

SKIP_DIRS = frozenset({"vendor", "var", "node_modules", "public", ".git", "migrations"})
MAX_COMPOSER_BYTES = 1_000_000
MAX_YAML_LINES = 20_000
MAX_FILE_BYTES = 1_000_000
MAX_FILES = 5000
TEMPLATE_DIR = "templates"
_TEMPLATE_STRING = re.compile(r"""['"]([\w@!./\-]+\.twig)['"]""")


@dataclass(frozen=True, slots=True)
class Route:
    name: str
    path: str
    methods: tuple[str, ...] = ()  # empty: any
    controller: str = ""  # "App\\Controller\\BlogController::show"
    file: str = ""  # absolute, "" when unknown
    line: int = 0  # 0-based

    @property
    def verbs(self) -> str:
        return "|".join(self.methods) if self.methods else "ANY"

    @property
    def action(self) -> str:
        """``BlogController::show``."""
        return self.controller.rsplit("\\", 1)[-1]


@dataclass(frozen=True, slots=True)
class Command:
    name: str
    description: str = ""
    file: str = ""
    line: int = 0


@dataclass(frozen=True, slots=True)
class TemplateUse:
    file: str
    line: int
    where: str  # "BlogController::show" or the template that includes it


@dataclass(frozen=True, slots=True)
class Field:
    name: str
    type: str
    primary: bool = False
    nullable: bool = False


@dataclass(frozen=True, slots=True)
class Relation:
    kind: str  # ManyToOne | OneToMany | OneToOne | ManyToMany
    name: str  # the property
    target: str  # short class name
    owning: bool = True  # False: the inverse side (mappedBy)
    target_fqcn: str = ""  # the target's full name when it can be told from the imports
    nullable: bool = False  # a ManyToOne / OneToOne whose join column may be NULL


@dataclass(frozen=True, slots=True)
class Entity:
    name: str
    fqcn: str
    file: str
    line: int
    table: str = ""
    fields: tuple[Field, ...] = ()
    relations: tuple[Relation, ...] = ()


@dataclass(slots=True)
class Psr4:
    """``composer.json`` autoload: namespace prefix → folders."""

    roots: list[tuple[str, Path]] = field(default_factory=list)

    @staticmethod
    def read(root: Path) -> Psr4:
        out = Psr4()
        data = read_json(root, root / "composer.json")
        for section in ("autoload", "autoload-dev"):
            mapping = (data.get(section) or {}).get("psr-4") if isinstance(data, dict) else None
            if not isinstance(mapping, dict):
                continue
            for prefix, dirs in mapping.items():
                for d in dirs if isinstance(dirs, list) else [dirs]:
                    if isinstance(prefix, str) and isinstance(d, str):
                        folder = root / d
                        if inside(str(root), str(folder)):  # not "../.." or an absolute path
                            out.roots.append((prefix.strip("\\"), folder))
        if not out.roots:
            out.roots.append(("App", root / "src"))
        out.roots.sort(key=lambda r: -len(r[0]))
        return out

    def file_of(self, fqcn: str) -> Path | None:
        """The file that declares ``fqcn`` (it must exist)."""
        name = fqcn.strip("\\")
        for prefix, folder in self.roots:
            if name == prefix or name.startswith(prefix + "\\"):
                rest = name[len(prefix) :].strip("\\").replace("\\", "/")
                candidate = folder / f"{rest}.php"
                if candidate.is_file() and inside(str(folder), str(candidate)):
                    return candidate
        return None

    def source_dirs(self) -> list[Path]:
        seen: list[Path] = []
        for _, folder in self.roots:
            if folder.is_dir() and not any(folder == s or s in folder.parents for s in seen):
                seen = [s for s in seen if folder not in s.parents]
                seen.append(folder)
        return seen


def has_marker(root: Path) -> bool:
    """A ``bin/console`` or a ``symfony.lock`` (two stats: fine on the GUI thread)."""
    return (root / "bin" / "console").is_file() or (root / "symfony.lock").is_file()


def composer_requires_symfony(root: Path) -> bool:
    """symfony/framework-bundle in composer.json (reads the file: a worker thread)."""
    data = read_json(root, root / "composer.json")
    require = data.get("require") if isinstance(data, dict) else None
    return isinstance(require, dict) and "symfony/framework-bundle" in require


def is_symfony_project(root: Path) -> bool:
    """A ``bin/console``, a ``symfony.lock`` or symfony/framework-bundle in composer.json."""
    return has_marker(root) or composer_requires_symfony(root)


_COMMAND_NAME = re.compile(r"[A-Za-z0-9_:.\-]+")


def valid_command(name: str) -> bool:
    """A console command name: letters, digits and ``_ : . -``, not starting with ``-`` (it
    must never be taken for an option of ``bin/console``)."""
    return _COMMAND_NAME.fullmatch(name) is not None and not name.startswith("-")


def read_json(root: Path, path: Path) -> object:
    """The JSON of a small file inside ``root`` (``{}`` when there is none or it is broken)."""
    try:
        if path.stat().st_size > MAX_COMPOSER_BYTES or not inside(str(root), str(path)):
            return {}
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def php_files(
    root: Path, psr4: Psr4, paths: Sequence[str], budget: Budget | None = None
) -> Iterator[Path]:
    """The project's own PHP files: the ones of ``paths`` below the autoload folders (without
    vendor / var / migrations)."""
    prefixes: list[str] = []
    for base in psr4.source_dirs():
        try:
            prefixes.append(base.relative_to(root).as_posix().rstrip("/") + "/")
        except ValueError:
            continue
    count = 0
    for rel in paths:
        if not rel.endswith(".php") or not any(rel.startswith(p) or p == "./" for p in prefixes):
            continue
        if SKIP_DIRS.intersection(rel.split("/")[:-1]):
            continue
        if budget is not None:
            budget.check()
        count += 1
        if count > MAX_FILES:
            return
        yield root.joinpath(*rel.split("/"))


def read_text(path: Path, root: Path | None = None) -> str:
    try:
        if path.stat().st_size > MAX_FILE_BYTES:
            return ""
        if root is not None and not inside(str(root), str(path)):
            return ""
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


# == routes ====================================================================================
def default_route_name(fqcn: str, method: str, index: int = 0) -> str:
    """The name Symfony's attribute loader gives a route without one: the class and method,
    lower case; ``_1``, ``_2`` ... for the later unnamed routes of the same method; the
    ``(bundle|controller)_`` parts and a method suffix ``Action`` / ``_action`` dropped."""
    name = (fqcn.replace("\\", "_") + "_" + method).lower()
    if index > 0:
        name += f"_{index}"
    name = re.sub(r"(bundle|controller)_", "_", name)
    if method.endswith(("Action", "_action")):
        name = re.sub(r"action(_\d+)?$", r"\1", name)
    return name.replace("__", "_")


def normalize_path(path: str) -> str:
    """A path as ``debug:router`` prints it: ``{id<\\d+>}``, ``{id?5}``, ``{id:post}`` are
    ``{id}``. One pass; braces inside a requirement (``<\\d{4}>``) are balanced."""
    out: list[str] = []
    i, n = 0, len(path)
    while i < n:
        if path[i] != "{":
            out.append(path[i])
            i += 1
            continue
        depth, j = 0, i
        while j < n:
            depth += path[j] == "{"
            depth -= path[j] == "}"
            j += 1
            if depth == 0:
                break
        if depth != 0:
            out.append(path[i:])  # not closed: left as it is
            break
        inner = path[i + 1 : j - 1]
        k = 0
        while k < len(inner) and (inner[k].isalnum() or inner[k] == "_"):
            k += 1
        out.append("{" + inner[:k] + "}" if k else path[i:j])
        i = j
    return "".join(out)


def _join(prefix: str, path: str) -> str:
    """Symfony's way: the prefix, then the path (a path of ``/`` keeps its slash:
    ``/admin/post`` + ``/`` is ``/admin/post/``)."""
    joined = prefix.rstrip("/") + ("/" + path.lstrip("/") if path else "")
    return normalize_path(joined if joined.startswith("/") else "/" + joined)


def _is_route(attr: php.Attribute) -> bool:
    return attr.short == "Route"


def _paths(raw: str | None) -> list[tuple[str, str]]:
    """``(locale, path)`` of a ``Route``'s path: a string, or ``['en' => '/about', 'nl' =>
    '/over']`` (a localized route: one route per locale)."""
    if raw is None:
        return [("", "")]
    raw = raw.strip()
    if raw.startswith("[") and "=>" in raw:
        out = []
        for part in php.split_top(raw[1:-1].rstrip().rstrip("]") if raw.endswith("]") else raw[1:]):
            key, arrow, value = part.partition("=>")
            locale, path = php.string(key), php.string(value)
            if arrow and locale is not None and path is not None:
                out.append((locale, path))
        return out or [("", "")]
    text = php.strings(raw)
    return [("", text[0] if text else (php.string(raw) or ""))]


def _at(paths: list[tuple[str, str]], locale: str) -> str:
    for loc, path in paths:
        if loc in ("", locale):
            return path
    return ""


@dataclass(slots=True)
class _ClassState:
    attrs: list[php.Attribute] = field(default_factory=list)  # its class-level #[Route]
    routed: int = 0  # routes its methods declared
    unnamed: dict[str, int] = field(default_factory=dict)  # per method: default names given
    at: int = 0  # offset of the class


def routes_in(text: str, file: str = "") -> list[Route]:
    """The routes ``#[Route]`` attributes of one PHP file declare: the methods' (with the class
    attribute's path and name prefix), localized paths (one route per locale, ``name.locale``)
    and an invokable controller whose only routes are the class's own."""
    if "#[" not in text or "Route" not in text:
        return []
    namespace = php.namespace_of(text)
    out: list[Route] = []
    declared = php.classes(text)
    starts = [at for _, at in declared]
    states: dict[str, _ClassState] = {name: _ClassState(at=at) for name, at in declared}

    def emit(
        cls: str,
        attr: php.Attribute,
        method: str,
        prefix: php.Attribute | None,
        line: int,
        state: _ClassState,
    ) -> None:
        fqcn = f"{namespace}\\{cls}" if namespace else cls
        pref_paths = _paths(prefix.get("path", 0)) if prefix else [("", "")]
        prefix_name = (php.string(prefix.get("name", 1)) or "") if prefix else ""
        prefix_methods = (
            tuple(m.upper() for m in php.strings(prefix.get("methods"))) if prefix else ()
        )
        paths = _paths(attr.get("path", 0))
        name = php.string(attr.get("name", 1))
        if name is None:
            index = state.unnamed.get(method, 0)  # Symfony counts per method
            name = default_route_name(fqcn, method, index)
            state.unnamed[method] = index + 1
        methods = tuple(m.upper() for m in php.strings(attr.get("methods"))) or prefix_methods
        locales = [loc for loc, _ in paths if loc] or [loc for loc, _ in pref_paths if loc] or [""]
        for loc in locales:
            out.append(
                Route(
                    name=prefix_name + name + (f".{loc}" if loc else ""),
                    path=_join(_at(pref_paths, loc), _at(paths, loc)),
                    methods=methods,
                    controller=fqcn if method == "__invoke" else f"{fqcn}::{method}",
                    file=file,
                    line=line,
                )
            )

    for attr in php.attributes(text):
        if not _is_route(attr):
            continue
        if attr.target.kind == "class":
            if attr.target.name in states:
                states[attr.target.name].attrs.append(attr)
            continue
        k = bisect_left(starts, attr.offset) - 1
        cls = declared[k][0] if k >= 0 else ""
        if attr.target.kind != "method" or not cls:
            continue
        state = states[cls]
        method = attr.target.name
        line = php.method_line(text, method)
        state.routed += 1
        emit(
            cls,
            attr,
            method,
            state.attrs[0] if state.attrs else None,
            line if line is not None else php.line_of(text, attr.offset),
            state,
        )
    invokes = [at for at, name in php.function_starts(text) if name == "__invoke"]
    for k, (cls, at) in enumerate(declared):
        state = states[cls]
        end = declared[k + 1][1] if k + 1 < len(declared) else len(text)
        if state.routed or not state.attrs or not any(at < i < end for i in invokes):
            continue
        invoke_at = next(i for i in invokes if at < i < end)
        for attr in state.attrs:  # the class's own routes are the __invoke method's
            emit(cls, attr, "__invoke", None, php.line_of(text, invoke_at), state)
    return out


def _strip_comment(line: str) -> str:
    """``line`` without a ``# comment`` (a ``#`` inside quotes, or not after a space, is text)."""
    quote = ""
    for i, ch in enumerate(line):
        if quote:
            if ch == quote:
                quote = ""
        elif ch in "'\"":
            quote = ch
        elif ch == "#" and (i == 0 or line[i - 1] in " \t"):
            return line[:i]
    return line


def _unquote(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
        return value[1:-1]
    return value


def _flow(value: str) -> dict[str, str]:
    """``{_controller: App\\X::y, _locale: en}`` as a dict (one level; commas inside quotes
    or brackets do not split)."""
    out: dict[str, str] = {}
    for part in php.split_top(value.strip()[1:].rstrip().removesuffix("}")):
        key, colon, val = part.partition(":")
        if colon:
            out[_unquote(key)] = _unquote(val)
    return out


def yaml_routes(text: str) -> list[tuple[str, str, str, tuple[str, ...]]]:
    """``(name, path, controller, methods)`` of the plain entries of a routes YAML file: the
    controller as ``controller:``, ``defaults: {_controller: ...}`` (block or flow) or
    ``defaults._controller``; entries that import a ``resource`` are not routes."""
    out: list[tuple[str, str, str, tuple[str, ...]]] = []
    name = ""
    entry: dict[str, str] = {}
    section = ""  # the entry's key whose nested mapping is being read

    def flush() -> None:
        if name and entry.get("path") and "resource" not in entry:
            controller = (
                entry.get("controller")
                or entry.get("defaults._controller")
                or entry.get("_controller", "")
            )
            methods = tuple(
                _unquote(m).upper()
                for m in entry.get("methods", "").strip().strip("[]").replace("|", ",").split(",")
            )
            out.append((name, entry["path"], controller, tuple(m for m in methods if m)))

    child_indent = 0
    for raw in text.splitlines()[:MAX_YAML_LINES]:
        line = _strip_comment(raw).rstrip()
        if not line.strip():
            continue
        indent = len(line) - len(line.lstrip())
        key, _, value = line.strip().partition(":")
        key, value = _unquote(key), value.strip()
        if indent == 0:
            flush()
            name, entry, child_indent, section = key, {}, 0, ""
            continue
        child_indent = child_indent or indent
        if indent == child_indent:  # the entry's own keys
            section = key if not value else ""
            if value.startswith("{") and key == "defaults":
                for k, v in _flow(value).items():
                    entry.setdefault(f"defaults.{k}", v)
            entry.setdefault(key, _unquote(value) if not value.startswith("{") else value)
        elif section == "defaults":  # a nested mapping: ``defaults:`` then ``_controller: X``
            entry.setdefault(f"defaults.{key}", _unquote(value))
    flush()
    return [r for r in out if not r[0].startswith("when@")]


def locate(controller: str, psr4: Psr4, root: Path | None = None) -> tuple[str, int]:
    """``(file, 0-based line)`` of ``Class::method`` (``("", 0)`` when not found)."""
    cls, _, method = controller.partition("::")
    path = psr4.file_of(cls)
    if path is None:
        return "", 0
    line = php.method_line(read_text(path, root), method or "__invoke")
    return str(path), line or 0


def read_routes(
    root: Path, psr4: Psr4, paths: Sequence[str], budget: Budget | None = None
) -> list[Route]:
    out: list[Route] = []
    for path in php_files(root, psr4, paths, budget):
        out += routes_in(read_text(path, root), str(path))
    files = [
        root.joinpath(*rel.split("/"))
        for rel in paths
        if rel in ("config/routes.yaml", "config/routes.yml")
        or (
            rel.startswith("config/routes/")
            and rel.count("/") == 2
            and rel.endswith((".yaml", ".yml"))
        )
    ]
    for f in files:
        for name, path, controller, methods in yaml_routes(read_text(f, root)):
            file, line = locate(controller, psr4, root) if controller else ("", 0)
            out.append(Route(name, path, methods, controller, file or str(f), line))
    seen: set[str] = set()
    unique = [r for r in out if not (r.name in seen or seen.add(r.name))]
    return sorted(unique, key=lambda r: r.name)


# == templates =================================================================================
def template_dirs(root: Path) -> list[Path]:
    return [d for d in (root / TEMPLATE_DIR,) if d.is_dir()]


def read_templates(
    root: Path, paths: Sequence[str], budget: Budget | None = None
) -> dict[str, str]:
    """Template name (``blog/show.html.twig``) -> file, for the project's own templates."""
    out: dict[str, str] = {}
    head = TEMPLATE_DIR + "/"
    for n, rel in enumerate(paths):
        if budget is not None and n % 1024 == 0:
            budget.check()
        if rel.startswith(head) and rel.endswith(".twig"):
            out.setdefault(rel[len(head) :], str(root.joinpath(*rel.split("/"))))
    return out


def template_names_in(text: str) -> list[tuple[str, int]]:
    """``(template name, offset)`` of every quoted ``….twig`` in ``text``."""
    return [(m.group(1), m.start(1)) for m in _TEMPLATE_STRING.finditer(text)]


def _method_at(text: str, offset: int) -> str:
    """The method whose ``function`` keyword is the last one before ``offset``."""
    starts = php.function_starts(text)
    i = bisect_right(starts, offset, key=lambda t: t[0]) - 1
    return starts[i][1] if i >= 0 else ""


def template_uses(
    root: Path, name: str, psr4: Psr4, paths: Sequence[str], budget: Budget | None = None
) -> list[TemplateUse]:
    """Where the template ``name`` is rendered (PHP) or extended / included (Twig)."""
    out: list[TemplateUse] = []
    for path in php_files(root, psr4, paths, budget):
        text = read_text(path, root)
        if name not in text:
            continue
        for found, offset in template_names_in(text):
            if found == name:
                method = _method_at(text, offset)
                where = f"{path.stem}::{method}" if method else path.stem
                out.append(TemplateUse(str(path), php.line_of(text, offset), where))
    for other, file in read_templates(root, paths, budget).items():
        if budget is not None:
            budget.check()
        if other == name:
            continue
        text = read_text(Path(file), root)
        for found, offset in template_names_in(text):
            if found == name:
                out.append(TemplateUse(file, php.line_of(text, offset), other))
    return out


# == console commands ==========================================================================
def read_commands(
    root: Path, psr4: Psr4, paths: Sequence[str], budget: Budget | None = None
) -> list[Command]:
    out: list[Command] = []
    for path in php_files(root, psr4, paths, budget):
        text = read_text(path, root)
        if "AsCommand" not in text:
            continue
        for attr in php.attributes(text):
            if attr.short == "AsCommand" and attr.target.kind == "class":
                name = php.string(attr.get("name", 0))
                if name and valid_command(name):
                    description = php.string(attr.get("description", 1)) or ""
                    line = php.line_of(text, attr.offset)
                    out.append(Command(name, description, str(path), line))
    return sorted(out, key=lambda c: c.name)


# == Doctrine entities =========================================================================
_RELATIONS = ("ManyToOne", "OneToMany", "OneToOne", "ManyToMany")
_PHP_TYPES = {
    "int": "integer",
    "float": "float",
    "bool": "boolean",
    "string": "string",
    "array": "json",
    "DateTime": "datetime",
    "DateTimeInterface": "datetime",
    "DateTimeImmutable": "datetime_immutable",
}


def _column_type(attr: php.Attribute, declared: str) -> str:
    raw = attr.get("type", 1)
    if raw:
        text = php.string(raw)
        if text:
            return text
        if "::" in raw:  # Types::STRING, Types::DATETIME_MUTABLE
            return raw.rsplit("::", 1)[-1].lower()
    base = declared.lstrip("?").split("|")[0].rsplit("\\", 1)[-1]
    return _PHP_TYPES.get(base, base or "string")


def _qualify(name: str, namespace: str, uses: dict[str, str]) -> str:
    """The full name of the class ``name`` as written in a file of ``namespace``."""
    if name.startswith("\\"):
        return name[1:]
    head, _, rest = name.partition("\\")
    if head in uses:
        return f"{uses[head]}\\{rest}" if rest else uses[head]
    return f"{namespace}\\{name}" if namespace else name


def entities_in(text: str, file: str = "") -> list[Entity]:
    if "Entity" not in text or "#[" not in text:
        return []
    namespace = php.namespace_of(text)
    uses = php.uses_of(text)
    found: dict[str, dict[str, object]] = {}
    order: list[str] = []
    tables: dict[str, str] = {}  # a #[Table] may come before or after #[Entity]
    current = ""
    marks: dict[str, set[str]] = {}  # property -> {"id", "joined_not_null"}
    for attr in php.attributes(text):
        target = attr.target
        if target.kind == "class":
            current = target.name
            if attr.short in ("Entity", "MappedSuperclass", "Embeddable"):
                found[current] = {
                    "line": php.line_of(text, attr.offset),
                    "fields": [],
                    "relations": [],
                }
                order.append(current)
            elif attr.short == "Table":
                tables[current] = php.string(attr.get("name", 0)) or ""
            continue
        if target.kind != "property" or current not in found:
            continue
        entry = found[current]
        key = f"{current}.{target.name}"
        if attr.short == "Id":
            marks.setdefault(key, set()).add("id")
        elif attr.short == "JoinColumn":
            # a join column is nullable unless it says nullable: false
            raw = attr.get("nullable")
            if raw is not None and raw.strip().lower() == "false":
                marks.setdefault(key, set()).add("joined_not_null")
        elif attr.short == "Column":
            # Doctrine makes a column NOT NULL unless it says nullable: true; the PHP type
            # (?string) says nothing about the column
            nullable = php.boolean(attr.get("nullable"))
            entry["fields"].append((target.name, _column_type(attr, target.type), nullable, key))  # type: ignore[union-attr]
        elif attr.short in _RELATIONS:
            raw_target = php.class_name(attr.get("targetEntity", 0))
            declared = target.type.lstrip("?").split("|")[0]
            written = raw_target or declared
            name = written.rsplit("\\", 1)[-1]
            if name and name not in ("Collection", "array", "iterable"):
                owning = attr.get("mappedBy") is None
                entry["relations"].append((attr.short, target.name, name, owning, written, key))  # type: ignore[union-attr]
    out: list[Entity] = []
    for name in order:
        entry = found[name]
        fields = tuple(
            Field(n, t, "id" in marks.get(key, ()), nullable)
            for n, t, nullable, key in entry["fields"]  # type: ignore[union-attr]
        )
        relations = tuple(
            Relation(
                kind,
                prop,
                short,
                owning,
                _qualify(written, namespace, uses),
                kind in ("ManyToOne", "OneToOne")
                and owning
                and "joined_not_null" not in marks.get(key, ()),
            )
            for kind, prop, short, owning, written, key in entry["relations"]  # type: ignore[union-attr]
        )
        out.append(
            Entity(
                name=name,
                fqcn=f"{namespace}\\{name}" if namespace else name,
                file=file,
                line=int(entry["line"]),  # type: ignore[call-overload]
                table=tables.get(name, ""),
                fields=fields,
                relations=relations,
            )
        )
    return out


def read_entities(
    root: Path, psr4: Psr4, paths: Sequence[str], budget: Budget | None = None
) -> list[Entity]:
    out: list[Entity] = []
    for path in php_files(root, psr4, paths, budget):
        out += entities_in(read_text(path, root), str(path))
    return sorted(out, key=lambda e: e.name)
