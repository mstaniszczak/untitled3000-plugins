"""The service container of a Symfony project: which services there are, where they are
declared, and what autowiring puts into a parameter.

* **from the source** (:func:`read_container`) - ``config/services*.yaml`` and
  ``config/services/`` (services, aliases, ``bind``, ``resource`` folders with ``exclude``,
  arguments, parameters) and the files they ``imports:``, ``#[AsAlias]``, ``#[AsDecorator]``,
  interfaces with one implementation. Of the other ``config/*.yaml`` files (loaded by the
  application's own kernel code, which is not read) only the parameters count. Services of
  bundles and PHP / XML configuration are not seen;
* **from the console** (:func:`parse_container`) - ``debug:container --format=json``: every
  service and alias, and the arguments the compiled container really passes.

:func:`wire` answers for one parameter, in Symfony's order: configured argument,
``#[Autowire]``, ``bind``, ``#[Target]`` / an alias named after the parameter, the type.

The project's files come from the editor's own list; nothing here walks the disk or runs
anything."""

from __future__ import annotations

import os
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from . import php, scan, yamlish
from .classes import ClassInfo, Method, Parameter, classes_in
from .index import Budget, inside

SCALARS = frozenset(
    {
        *("string", "int", "float", "bool", "array", "iterable", "mixed", "callable"),
        *("null", "false", "true", "self", "static", "object"),
    }
)
ENVIRONMENT = "dev"  # whose configuration is read, as bin/console does by default
MAX_PATTERNS = 64  # what braces in a "resource" / "exclude" may expand to
MAX_IMPORTED = 2000  # configuration files read because of "imports:"
MAX_FOLLOW = 10  # aliases followed one after another
MAX_VENDOR_MAP = 2_000_000
#: parameters the kernel always sets (their values depend on the machine)
KERNEL_PARAMETERS = (
    "kernel.build_dir",
    "kernel.bundles",
    "kernel.bundles_metadata",
    "kernel.cache_dir",
    "kernel.charset",
    "kernel.container_class",
    "kernel.debug",
    "kernel.default_locale",
    "kernel.enabled_locales",
    "kernel.environment",
    "kernel.logs_dir",
    "kernel.project_dir",
    "kernel.runtime_environment",
    "kernel.runtime_mode",
    "kernel.secret",
    "kernel.share_dir",
)


@dataclass(frozen=True, slots=True)
class Service:
    id: str
    cls: str = ""  # full class name ("" for an alias)
    alias: str = ""  # the id it stands for
    file: str = ""  # where it is declared: a YAML file, or the class's own file
    line: int = 0
    tags: tuple[str, ...] = ()
    arguments: tuple[tuple[str, str], ...] = ()  # ("$dsn" or "0", value as in YAML)
    origin: str = ""  # "yaml" | "source" (a resource folder, #[AsAlias]) | "console"
    description: str = ""


@dataclass(frozen=True, slots=True)
class Named:
    """A parameter of the container, or a ``bind``."""

    name: str
    value: str
    file: str
    line: int


@dataclass(slots=True)
class Container:
    services: dict[str, Service] = field(default_factory=dict)
    parameters: dict[str, Named] = field(default_factory=dict)
    binds: dict[str, Named] = field(default_factory=dict)  # "$name" | "Type $name" | "Type"
    classes: dict[str, tuple[ClassInfo, str]] = field(default_factory=dict)  # name -> (_, file)
    implementations: dict[str, list[str]] = field(default_factory=dict)  # registered classes
    decorators: dict[str, str] = field(default_factory=dict)  # id -> the id that wraps it
    complete: bool = False  # the console's list: what is not here does not exist

    def resolve(self, sid: str) -> Service | None:
        """The service ``sid`` names, aliases followed (None: unknown, or a circle)."""
        for _ in range(MAX_FOLLOW):
            s = self.services.get(sid)
            if s is None or not s.alias:
                return s
            sid = s.alias
        return None

    def of_class(self, fqcn: str) -> list[Service]:
        own = self.services.get(fqcn)
        if own is not None and not own.alias:
            return [own]
        return [s for s in self.services.values() if s.cls == fqcn and not s.alias]


@dataclass(frozen=True, slots=True)
class Live:
    """The console's container, and the arguments the compiled container passes per service."""

    container: Container
    arguments: dict[str, list[Any]]


# == the source ================================================================================
def is_config_file(rel: str) -> bool:
    """A YAML file that may declare services: ``config/services*.yaml``, ``config/services/``
    and ``config/packages/``."""
    if not rel.endswith((".yaml", ".yml")) or not rel.startswith("config/"):
        return False
    rest = rel[len("config/") :]
    return rest.startswith(("services", "packages/"))


def is_loose_config_file(rel: str) -> bool:
    """Another YAML file directly in ``config/``: whether and when it is loaded only PHP code
    knows (a multi-tenant kernel, say)."""
    return (
        rel.endswith((".yaml", ".yml"))
        and rel.startswith("config/")
        and rel.count("/") == 1
        and not rel.startswith(("config/services", "config/routes"))
    )


def _environment(rel: str) -> str:
    """The environment a whole file is for (``services_test.yaml``, ``packages/dev/``), or ""."""
    name = rel.rsplit("/", 1)[-1].rsplit(".", 1)[0]
    if rel.count("/") == 1 and name.startswith("services_"):
        return name[len("services_") :]
    parts = rel.split("/")
    return parts[2] if parts[1] == "packages" and len(parts) == 4 else ""


@dataclass(slots=True)
class _Resource:
    prefix: str
    folder: Path  # what the patterns are relative to
    resource: str = ""
    exclude: list[str] = field(default_factory=list)


@dataclass(slots=True)
class _Definition:
    line: int
    values: dict[str, str] = field(default_factory=dict)
    arguments: list[tuple[str, str]] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)


def _reference(value: str) -> str | None:
    """``@app.mailer`` / ``@?app.mailer`` -> the id (None: not a reference)."""
    if not value.startswith("@") or value.startswith(("@@", "@=")):
        return None
    return value[1:].lstrip("?!")


def _add_arguments(d: _Definition, raw: str) -> None:
    if raw.startswith("{"):
        d.arguments += [(k, yamlish.scalar(v)) for k, v in yamlish.flow_map(raw).items()]
    elif raw.startswith("["):
        d.arguments += [(str(n), v) for n, v in enumerate(yamlish.flow_list(raw))]


def _tag_name(raw: str) -> str:
    if raw.startswith("{"):
        return yamlish.scalar(yamlish.flow_map(raw).get("name", ""))
    return yamlish.scalar(raw)


def read_yaml(
    text: str,
    file: str,
    c: Container,
    resources: list[_Resource],
    environments: Callable[[str], bool] = lambda e: e == "",
    environment: str = "",
    parameters_only: bool = False,
) -> None:
    """Add what one configuration file (for ``environment``, "" for all) declares to ``c``: the
    sections whose environment ``environments`` accepts. What is there already wins."""
    folder = Path(file).parent
    definitions: dict[str, _Definition] = {}
    found: dict[str, _Resource] = {}
    for e in yamlish.entries(text):
        path, section = e.path, environment
        if path[0].startswith("when@"):
            path, section = path[1:], path[0][len("when@") :]
        if len(path) < 2 or not environments(section):
            continue
        if path[0] == "parameters":
            if len(path) == 2:
                named = Named(path[1], yamlish.scalar(e.value), file, e.line)
                c.parameters.setdefault(path[1], named)
            continue
        if path[0] != "services" or parameters_only:
            continue
        sid, rest = path[1].removeprefix("\\"), path[2:]
        if sid == "_defaults":
            if len(rest) == 2 and rest[0] == "bind":
                key = " ".join(rest[1].removeprefix("\\").split())
                c.binds.setdefault(key, Named(key, yamlish.scalar(e.value), file, e.line))
            elif rest == ("bind",):
                for k, v in yamlish.flow_map(e.value).items():
                    c.binds.setdefault(k, Named(k, yamlish.scalar(v), file, e.line))
            continue
        if sid.startswith("_"):
            continue
        d = definitions.setdefault(sid, _Definition(e.line))
        if not rest:
            if e.value.startswith("{"):
                for k, v in yamlish.flow_map(e.value).items():
                    if k == "arguments":
                        _add_arguments(d, v)
                    elif k == "tags":
                        d.tags += [_tag_name(t) for t in php.split_top(v.strip()[1:-1])]
                    else:
                        d.values[k] = v
            else:
                target = _reference(yamlish.scalar(e.value))
                if target:
                    d.values["alias"] = target
        elif len(rest) == 1:
            d.values[rest[0]] = e.value
            if rest[0] == "arguments":
                _add_arguments(d, e.value)
            elif rest[0] == "tags" and e.value.startswith("["):
                d.tags += [_tag_name(t) for t in php.split_top(e.value.strip()[1:-1])]
        elif rest[0] == "arguments" and len(rest) == 2:
            key = rest[1]
            if key == "-":
                key = str(sum(k.isdigit() for k, _ in d.arguments))
            d.arguments.append((key, yamlish.scalar(e.value)))
        elif rest[0] == "tags" and (rest[1:] == ("-",) or rest[1:] == ("-", "name")):
            d.tags.append(_tag_name(e.value))
        elif rest[0] == "exclude" and rest[1:] == ("-",):
            found.setdefault(sid, _Resource(sid, folder)).exclude.append(yamlish.scalar(e.value))
    for sid, d in definitions.items():
        if "resource" in d.values or sid.endswith("\\"):
            r = found.setdefault(sid, _Resource(sid, folder))
            r.resource = yamlish.scalar(d.values.get("resource", ""))
            r.exclude += yamlish.flow_list(d.values.get("exclude", ""))
            if r.resource:
                r.prefix = yamlish.scalar(d.values.get("namespace", "")) or sid
                resources.append(r)
            continue
        alias = yamlish.scalar(d.values.get("alias", "")).removeprefix("@").removeprefix("\\")
        cls = yamlish.scalar(d.values.get("class", "")).removeprefix("\\")
        if not alias and not cls and "\\" in sid and "$" not in sid:
            cls = sid
        decorated = yamlish.scalar(d.values.get("decorates", "")).removeprefix("\\")
        if decorated:
            c.decorators.setdefault(decorated, sid)
        c.services.setdefault(
            sid,
            Service(
                " ".join(sid.split()),
                "" if alias else cls,
                alias,
                file,
                d.line,
                tuple(t for t in d.tags if t),
                tuple(d.arguments),
                "yaml",
            ),
        )


_BRACES = re.compile(r"\{([^{}]*)\}")


def _expand(pattern: str) -> list[str]:
    """``../src/{A,B}/*`` -> one pattern per alternative."""
    out = [pattern]
    while len(out) <= MAX_PATTERNS:
        m = _BRACES.search(out[0])
        if m is None:
            return out
        out = [
            p[: b.start()] + choice.strip() + p[b.end() :]
            for p in out
            if (b := _BRACES.search(p)) is not None
            for choice in b.group(1).split(",")
        ]
    return []


def _matcher(folder: Path, root: Path, patterns: Sequence[str]) -> re.Pattern[str] | None:
    """Does a file (absolute, ``/``) lie below what one of the glob ``patterns`` names?"""
    parts = []
    for pattern in patterns:
        text = pattern.replace("%kernel.project_dir%", root.as_posix())
        for one in _expand(text):
            full = one if os.path.isabs(one) else f"{folder.as_posix()}/{one}"
            full = os.path.normpath(full).replace("\\", "/")
            if full.count("*") > 6:
                continue
            rx = re.escape(full).replace(r"\*\*/", r"(?:.*/)?").replace(r"\*\*", ".*")
            parts.append(rx.replace(r"\*", "[^/]*").replace(r"\?", "[^/]"))
    if not parts:
        return None
    return re.compile(f"(?:{'|'.join(parts)})(?:/.*)?", re.S)


def imports(text: str) -> list[tuple[str, str]]:
    """``(resource, environment)`` of every item of ``imports:``, in the order of the file."""
    out: list[tuple[str, str]] = []
    for e in yamlish.entries(text):
        path, environment = e.path, ""
        if path[0].startswith("when@"):
            path, environment = path[1:], path[0][len("when@") :]
        if path[:1] != ("imports",):
            continue
        if path[1:] in (("-", "resource"), ("-",)):
            raw = [e.value]
        elif len(path) == 1 and e.value.startswith("["):
            raw = php.split_top(e.value[1:].removesuffix("]"))
        else:
            continue
        for value in map(str.strip, raw):
            if value.startswith("{"):
                value = yamlish.flow_map(value).get("resource", "")
            if resource := yamlish.scalar(value):
                out.append((resource, environment))
    return out


class _Imports:
    """The project's YAML files an ``imports:`` item names: a file, a folder or a pattern. Only
    files of the editor's list are answered; a folder that is a link is followed to them."""

    def __init__(self, root: Path, paths: Sequence[str]) -> None:
        self.root = root
        self.files = {
            f"{root.as_posix()}/{rel}": rel for rel in paths if rel.endswith((".yaml", ".yml"))
        }
        self.real_root = os.path.realpath(root).replace("\\", "/")

    def named(self, folder: Path, resource: str) -> list[str]:
        resource = resource.replace("\\", "/")
        fixed = re.split(r"[*?{]", resource.replace("%kernel.project_dir%", ""), maxsplit=1)[0]
        if "%" in fixed:
            return []
        found = self._matching(folder, resource)
        if found:
            return found
        # "../src/Modules/x.yaml" where src/Modules is a link to ../Modules
        full = resource.replace("%kernel.project_dir%", self.root.as_posix())
        full = full if os.path.isabs(full) else f"{folder.as_posix()}/{full}"
        head = re.split(r"[*?{]", full, maxsplit=1)[0]
        base = head if head == full else head.rsplit("/", 1)[0]
        real = os.path.realpath(base).replace("\\", "/")
        if real != self.real_root and not real.startswith(f"{self.real_root}/"):
            return []
        return self._matching(
            folder, self.root.as_posix() + real[len(self.real_root) :] + full[len(base) :]
        )

    def _matching(self, folder: Path, resource: str) -> list[str]:
        if not re.search(r"[*?{%]", resource):
            full = resource if os.path.isabs(resource) else f"{folder.as_posix()}/{resource}"
            exact = self.files.get(os.path.normpath(full).replace("\\", "/"))
            if exact is not None:
                return [exact]
            if resource.endswith((".yaml", ".yml", ".php", ".xml")):
                return []
        rx = _matcher(folder, self.root, [resource])
        return [] if rx is None else [r for full, r in self.files.items() if rx.fullmatch(full)]


@dataclass(frozen=True, slots=True)
class _ConfigFile:
    file: str
    text: str
    environment: str
    parameters_only: bool


def _config_files(
    root: Path, paths: Sequence[str], budget: Budget | None = None
) -> list[_ConfigFile]:
    """The configuration files, what wins first: a file before the files it imports, a later
    import before an earlier one, the files nobody is known to load last."""
    out: list[_ConfigFile] = []
    texts: dict[str, str] = {}
    seen: set[tuple[str, str]] = set()
    named = _Imports(root, paths)
    loaded = sorted(filter(is_config_file, paths), key=lambda r: ("/packages/" in r, r))
    loose = sorted(filter(is_loose_config_file, paths))
    for start, parameters_only in [(r, False) for r in loaded] + [(r, True) for r in loose]:
        todo = [(start, _environment(start))]
        while todo and len(out) < len(loaded) + len(loose) + MAX_IMPORTED:
            rel, environment = todo.pop()
            if (rel, environment) in seen or (rel, "") in seen:
                continue
            seen.add((rel, environment))
            if budget is not None:
                budget.check()
            path = root.joinpath(*rel.split("/"))
            if rel not in texts:
                texts[rel] = scan.read_text(path, root).replace("\r\n", "\n")
            out.append(_ConfigFile(str(path), texts[rel], environment, parameters_only))
            if "imports" in texts[rel]:
                for resource, when in imports(texts[rel]):  # the last one is popped first
                    for r in named.named(path.parent, resource):
                        todo.append((r, when or environment))
    return out


type ClassCache = dict[str, tuple[tuple[int, int], list[ClassInfo]]]


def class_infos(path: Path, root: Path, cache: ClassCache | None = None) -> list[ClassInfo]:
    """The classes of a file; kept in ``cache`` while the file is unchanged."""
    try:
        st = path.stat()
    except OSError:
        return []
    key, stamp = str(path), (st.st_mtime_ns, st.st_size)
    if cache is not None and (hit := cache.get(key)) is not None and hit[0] == stamp:
        return hit[1]
    infos = classes_in(scan.read_text(path, root).replace("\r\n", "\n"))
    if cache is not None:
        cache[key] = (stamp, infos)
    return infos


def _closure(name: str, c: Container, seen: set[str]) -> set[str]:
    """Every class and interface ``name`` extends or implements (project classes followed)."""
    todo = [name]
    while todo:
        known = c.classes.get(todo.pop())
        for parent in known[0].parents if known else ():
            if parent not in seen:
                seen.add(parent)
                todo.append(parent)
    return seen


def _holds(a: php.Attribute) -> bool:
    """``#[AsAlias(when: 'prod')]`` is not for the environment that is read."""
    when = php.strings(a.get("when"))
    return not when or ENVIRONMENT in when


def _attribute_id(raw: str | None, info: ClassInfo) -> str | None:
    """A service id in an attribute: ``'app.x'`` or ``Foo::class``."""
    if raw is None:
        return None
    if raw.strip().endswith("::class"):
        return info.qualify(raw.strip()[: -len("::class")])
    return php.string(raw)


def read_container(
    root: Path,
    psr4: scan.Psr4,
    paths: Sequence[str],
    cache: ClassCache | None = None,
    budget: Budget | None = None,
) -> Container:
    """The container as far as the source tells it."""
    c = Container()
    resources: list[_Resource] = []
    files = _config_files(root, paths, budget)

    def read(environments: Callable[[str], bool]) -> None:
        for f in files:
            read_yaml(f.text, f.file, c, resources, environments, f.environment, f.parameters_only)

    read(lambda e: e == ENVIRONMENT)  # overrides what holds for every environment
    read(lambda e: e == "")
    matchers = [
        (r.prefix, _matcher(r.folder, root, [r.resource]), _matcher(r.folder, root, r.exclude))
        for r in resources
    ]
    registered: list[tuple[ClassInfo, str]] = []
    for path in scan.php_files(root, psr4, paths, budget):
        posix = path.as_posix()
        infos = class_infos(path, root, cache)
        wanted = [
            prefix
            for prefix, take, leave in matchers
            if take is not None
            and take.fullmatch(posix)
            and not (leave is not None and leave.fullmatch(posix))
        ]
        for info in infos:
            c.classes.setdefault(info.fqcn, (info, str(path)))
            if (
                info.kind == "class"
                and not info.abstract
                and not info.has("Exclude", "Entity", "Embeddable", "MappedSuperclass")
                and any(info.fqcn.startswith(prefix) for prefix in wanted)
            ):
                registered.append((info, str(path)))
    for info, file in registered:
        c.services.setdefault(
            info.fqcn, Service(info.fqcn, info.fqcn, "", file, info.line, origin="source")
        )
    if cache is not None and len(cache) > 2 * len(c.classes) + 1000:
        cache.clear()  # files that went away
    for info, file in registered:
        for parent in sorted(_closure(info.fqcn, c, set())):
            c.implementations.setdefault(parent, []).append(info.fqcn)
        for a in info.attributes:
            if a.short in ("AsAlias", "AsDecorator") and not _holds(a):
                continue
            if a.short == "AsAlias":
                target = _attribute_id(a.get("id", 0), info)
                if target is None and len(info.interfaces) == 1:
                    target = info.interfaces[0]
                if target:
                    alias = Service(target, "", info.fqcn, file, info.line, origin="source")
                    c.services.setdefault(target, alias)
            elif a.short == "AsDecorator":
                target = _attribute_id(a.get("decorates", 0), info)
                if target:
                    c.decorators.setdefault(target, info.fqcn)
    # what only another environment (test, prod) has: known, but it never wins
    read(lambda e: e not in ("", ENVIRONMENT))
    return c


# == the console ===============================================================================
def merge_console(data: Any, source: Container) -> tuple[Container, dict[str, list[Any]]]:
    """``debug:container --format=json`` with the places the source knows: the container and
    ``{id: arguments}`` as the compiled container passes them."""
    definitions = data.get("definitions") if isinstance(data, dict) else None
    aliases = data.get("aliases") if isinstance(data, dict) else None
    if not isinstance(definitions, dict):
        raise ValueError("debug:container: no definitions in the answer")
    c = replace(source, services={}, complete=True)
    arguments: dict[str, list[Any]] = {}
    for sid, d in definitions.items():
        if not isinstance(d, dict):
            continue
        known = source.services.get(sid)
        if known is None and isinstance(d.get("class"), str) and d["class"] in source.classes:
            info, file = source.classes[d["class"]]
            known = Service(sid, file=file, line=info.line)
        tags = d.get("tags")
        c.services[sid] = Service(
            sid,
            str(d.get("class") or ""),
            "",
            known.file if known else "",
            known.line if known else 0,
            tuple(
                dict.fromkeys(
                    str(t["name"])
                    for t in (tags if isinstance(tags, list) else [])
                    if isinstance(t, dict) and "name" in t
                )
            ),
            known.arguments if known else (),
            "console",
            str(d.get("description") or ""),
        )
        given = d.get("arguments")
        if isinstance(given, list):
            arguments[sid] = given
    for sid, a in (aliases if isinstance(aliases, dict) else {}).items():
        target = a.get("service") if isinstance(a, dict) else None
        if isinstance(target, str):
            known = source.services.get(sid)
            file, line = (known.file, known.line) if known else ("", 0)
            c.services[sid] = Service(sid, "", target, file, line, origin="console")
    c.decorators = {}  # already applied by the console
    return c, arguments


def with_older_console(source: Container, live: Container) -> Container:
    """``source`` with what an out-of-date console answer knew beyond the project: services of
    bundles and packages do not change when a file of the project is saved."""
    extra = {
        sid: s
        for sid, s in live.services.items()
        if sid not in source.services
        and s.cls not in source.classes
        and s.alias not in source.classes
        and not s.file
    }
    return replace(source, services={**extra, **source.services})


# == autowiring ================================================================================
@dataclass(frozen=True, slots=True)
class Wiring:
    """What Symfony passes for a parameter."""

    parameter: Parameter
    kind: str  # service | tagged | parameter | env | value | default | several | none
    text: str  # the service id, the parameter's / variable's name, the value
    why: str  # "alias of the type", "#[Autowire]", ...
    cls: str = ""  # a service's class
    choices: tuple[str, ...] = ()  # several: the candidates


_PERCENT = re.compile(r"%([^%\s]+)%")
_ENV = re.compile(r"env\((?:[\w.\-]*:)*(\w+)\)")


def _value(p: Parameter, value: str, why: str, c: Container) -> Wiring:
    """The meaning of a value as written in YAML or in ``#[Autowire('...')]``."""
    target = _reference(value)
    if target is not None:
        return _service(p, target, why, c)
    whole = _PERCENT.fullmatch(value)
    if whole is not None:
        env = _ENV.fullmatch(whole.group(1))
        if env is not None:
            return Wiring(p, "env", env.group(1), why)
        return Wiring(p, "parameter", whole.group(1), why)
    return Wiring(p, "value", value, why)


def _service(p: Parameter, sid: str, why: str, c: Container, within: str = "") -> Wiring:
    s = c.resolve(sid)
    decorator = c.decorators.get(s.id if s else sid) or c.decorators.get(sid)
    if decorator is not None and decorator != within:
        wraps = c.resolve(decorator)
        return Wiring(p, "service", decorator, f"{why}, decorated", wraps.cls if wraps else "")
    return Wiring(p, "service", s.id if s else sid, why, s.cls if s else "")


def _types(p: Parameter) -> list[str]:
    raw = p.type.lstrip("?").replace("(", "").replace(")", "")
    return [t for t in raw.split("|") if t and "&" not in t and t.lower() not in SCALARS]


def _camel(name: str) -> str:
    """``Target('shop.cache')`` names ``$shopCache``."""
    words = re.split(r"[^A-Za-z0-9_\x80-\uffff]+|_", name)
    joined = "".join(w[:1].upper() + w[1:] for w in words if w)
    return joined[:1].lower() + joined[1:]


def _autowire_attribute(p: Parameter, info: ClassInfo, c: Container) -> Wiring | None:
    for a in p.attributes:
        if a.short in ("AutowireIterator", "AutowireLocator", "TaggedIterator", "TaggedLocator"):
            tag = _attribute_id(a.get("tag", 0) or a.get("services", 0), info)
            return Wiring(p, "tagged", tag or "", f"#[{a.short}]")
        if a.short == "AutowireDecorated":
            for target, decorator in c.decorators.items():
                if decorator == info.fqcn:
                    return Wiring(p, "service", target, "the decorated service")
            return Wiring(p, "service", ".inner", "the decorated service")
        if a.short != "Autowire":
            continue
        why = "#[Autowire]"
        sid = _attribute_id(a.get("service"), info)
        if sid is not None:
            return _service(p, sid.removeprefix("@"), why, c)
        for key, kind in (("env", "env"), ("param", "parameter")):
            name = php.string(a.get(key))
            if name is not None:
                return Wiring(p, kind, name.rsplit(":", 1)[-1] if kind == "env" else name, why)
        expression = a.get("expression")
        if expression is not None:
            return Wiring(p, "value", php.string(expression) or expression, f"{why} expression")
        raw = a.get("value", 0)
        if raw is not None:
            text = php.string(raw)
            return Wiring(p, "value", raw, why) if text is None else _value(p, text, why, c)
    return None


def _compiled(p: Parameter, given: Any) -> Wiring | None:
    """An argument as the console prints it (None: nothing that says more than the source)."""
    why = "the compiled container"
    if isinstance(given, dict) and given.get("type") == "service":
        sid = given.get("id")
        if isinstance(sid, str) and not sid.startswith("."):
            return Wiring(p, "service", sid, why)
    return None


def wire(
    c: Container,
    info: ClassInfo,
    method: Method,
    p: Parameter,
    arguments: dict[str, list[Any]] | None = None,
) -> Wiring:
    """What Symfony passes for the parameter ``p`` of ``info``'s ``method``. A service the
    compiled container names (``arguments``) wins over what the rules say."""
    own = c.of_class(info.fqcn) if method.name == "__construct" else []
    single = own[0] if len(own) == 1 else None
    said = _rules(c, info, p, single)
    given = (arguments or {}).get(single.id, []) if single is not None else []
    compiled = _compiled(p, given[p.index]) if p.index < len(given) else None
    if compiled is None or (said.kind == "service" and said.text == compiled.text):
        return said
    s = c.resolve(compiled.text)
    return replace(compiled, cls=s.cls if s else "")


def _rules(c: Container, info: ClassInfo, p: Parameter, own: Service | None) -> Wiring:
    """Symfony's order: configured argument, attribute, ``bind``, named alias, type."""
    for key, value in own.arguments if own is not None else ():
        if key in (f"${p.name}", str(p.index)):
            return _value(p, value, "configured argument", c)
    exact = _autowire_attribute(p, info, c)
    if exact is not None:
        return exact
    types = [info.qualify(t) for t in _types(p)]
    scalar = p.type.lstrip("?")
    for t in types or [scalar]:
        for key in (f"{t} ${p.name}", f"${p.name}", t):
            bound = c.binds.get(key.strip())
            if bound is not None:
                return _value(p, bound.value, f"bind {key.strip()}", c)
    targets = [php.string(a.get("name", 0)) for a in p.attributes if a.short == "Target"]
    target = targets[0] if targets else None
    for t in types:
        names = (target, _camel(target)) if target else (p.name,)
        for name in names:
            if f"{t} ${name}" in c.services:
                why = "#[Target]" if target else f"alias named ${name}"
                return _service(p, f"{t} ${name}", why, c, info.fqcn)
        if target:
            return Wiring(p, "none", "", f"no {t.rsplit('\\', 1)[-1]} named {target!r}")
        known = c.services.get(t)
        if known is not None:
            why = "alias of the type" if known.alias else "the type"
            return _service(p, t, why, c, info.fqcn)
        candidates = c.implementations.get(t, [])
        is_interface = t in c.classes and c.classes[t][0].kind == "interface"
        if candidates and not c.complete:
            if len(candidates) == 1 and is_interface:
                return _service(p, candidates[0], "the only implementation", c, info.fqcn)
            choices = tuple(candidates)
            return Wiring(p, "several", "", "no alias chooses one", choices=choices)
    if p.default:
        return Wiring(p, "default", p.default, "the default value")
    if p.type.startswith("?") or "null" in p.type.lower().split("|"):
        return Wiring(p, "default", "null", "nothing to autowire")
    if types and not c.complete:
        return Wiring(p, "none", "", "not in the project's source (a bundle's service?)")
    if types:
        return Wiring(p, "none", "", "no such service")
    return Wiring(p, "none", "", "a value: needs an argument, a bind or #[Autowire]")


def injected_methods(info: ClassInfo) -> list[Method]:
    """The methods whose parameters the container fills."""
    return [
        m
        for m in info.methods
        if m.parameters
        and (m.name == "__construct" or m.required or (info.is_controller and m.public))
    ]


def wirings(
    c: Container, info: ClassInfo, arguments: dict[str, list[Any]] | None = None
) -> list[tuple[Method, Wiring]]:
    """Everything the container passes to ``info``: of a controller's action only the
    services (a request, an entity or a route's ``$id`` come from elsewhere)."""
    out = []
    for m in injected_methods(info):
        for p in m.parameters:
            w = wire(c, info, m, p, arguments)
            action = m.name != "__construct" and not m.required
            if action and w.kind in ("none", "default", "several"):
                continue
            out.append((m, w))
    return out


# == places ====================================================================================
_MAP_ROW = re.compile(r"^\s*'((?:[^'\\]|\\.)*)'\s*=>\s*array\(([^)]*)\)", re.M)
_MAP_FOLDER = re.compile(r"\$(vendorDir|baseDir)\s*\.\s*'([^']*)'")


def vendor_map(root: Path) -> list[tuple[str, list[Path]]]:
    """Composer's ``vendor/composer/autoload_psr4.php``: prefix -> folders, longest first."""
    path = root / "vendor" / "composer" / "autoload_psr4.php"
    try:
        if path.stat().st_size > MAX_VENDOR_MAP or not inside(str(root), str(path)):
            return []
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    out = []
    for m in _MAP_ROW.finditer(text):
        folders = [
            Path(str(root / "vendor" if base == "vendorDir" else root) + rest)
            for base, rest in _MAP_FOLDER.findall(m.group(2))
        ]
        out.append((m.group(1).replace("\\\\", "\\"), folders))
    return sorted(out, key=lambda r: -len(r[0]))


def class_place(fqcn: str, c: Container, root: Path, psr4: scan.Psr4) -> tuple[str, int] | None:
    """``(file, 0-based line)`` where the class is declared: the project's, else a package's
    in ``vendor/`` (inside the project folder)."""
    known = c.classes.get(fqcn)
    if known is not None:
        return known[1], known[0].line
    path = psr4.file_of(fqcn)
    if path is None:
        for prefix, folders in vendor_map(root):
            if not fqcn.startswith(prefix):
                continue
            rel = fqcn[len(prefix) :].replace("\\", "/") + ".php"
            files = (f / rel for f in folders)
            path = next((f for f in files if f.is_file() and inside(str(root), str(f))), None)
            if path is not None:
                break
    if path is None:
        return None
    short = fqcn.rsplit("\\", 1)[-1]
    infos = classes_in(scan.read_text(path, root).replace("\r\n", "\n"), methods=False)
    return str(path), next((i.line for i in infos if i.name == short), 0)
