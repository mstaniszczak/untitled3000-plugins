"""The editor side of the service container and the environment variables: go to definition,
hover and completion in ``config/*.yaml``, PHP strings and ``.env`` files, what autowiring
injects, *Go to Service*, *Show Autowiring*, *Uses of an Environment Variable*.

The same rules as the rest of the plugin (``main.py``): the source is always read, the
console (``debug:container``) only when a command of the user asks for it in a trusted
folder. An answer of the console that a save made out of date still tells the services of
bundles; the project's own come from the source then."""

from __future__ import annotations

import asyncio
import re
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from untitled3000 import api

from . import classes, config_refs, console, env, index, scan, services
from .config_refs import Ref
from .index import bounded

if TYPE_CHECKING:
    from .main import Config, Project, SymfonyMap

SYNTAXES = config_refs.SYNTAXES  # yaml, php, twig, dotenv
TIMEOUT = 6.0
LOOKUP_DEADLINE = 4.5
MAX_TAB_CHARS = 1_000_000
MAX_CONTAINER_BYTES = 32_000_000  # debug:container of a large application
_VARIABLE = re.compile(r"(\$this\s*\??->\s*|\$)(\w+)")


type Row = tuple[classes.Method, services.Wiring]


def _short(name: str) -> str:
    return name.rsplit("\\", 1)[-1]


class ContainerFeature:
    def __init__(self, plugin: SymfonyMap) -> None:
        self.plugin = plugin
        self.ctx = plugin.ctx
        self.caches: dict[Path, services.ClassCache] = {}

    def activate(self) -> None:
        ctx = self.ctx
        ctx.commands.register("symfony_map.go_to_service", self.cmd_go_to_service)
        ctx.commands.register("symfony_map.show_autowiring", self.cmd_show_autowiring)
        ctx.commands.register("symfony_map.uses_of_env_variable", self.cmd_uses_of_env)
        ctx.definition_provider(self.definition, syntaxes=list(SYNTAXES), timeout=TIMEOUT)
        ctx.hover_provider(self.hover, syntaxes=list(SYNTAXES), timeout=4.0)
        ctx.completion_provider(
            self.complete,
            syntaxes=["yaml", "php", "twig"],
            trigger_characters=["'", '"', "@", "%", "(", "."],
            timeout=4.0,
        )
        ctx.on_dispose(self.caches.clear)

    # -- reading ---------------------------------------------------------------------------
    async def source(self, p: Project) -> services.Container:
        """The container as the source says it; never starts a process."""
        async with p.lock:
            if p.container is not None:
                return p.container
            generation, paths = p.generation, p.paths
            cache = self.caches.setdefault(p.root, {})
            psr4 = await self.plugin.psr4(p)
            try:
                found = await bounded(services.read_container, p.root, psr4, paths, cache)
            except index.Cancelled:
                return services.Container()  # nothing is stored, the next ask reads again
            if p.generation == generation:
                p.container = found
            return found

    async def quiet(self, p: Project) -> tuple[services.Container, dict[str, list[Any]]]:
        """Hover, completion, go to definition: the container and the compiled arguments."""
        live = p.live
        if live is not None and not p.live_stale:
            return live.container, live.arguments
        source = await self.source(p)
        if live is None:
            return source, {}
        return services.with_older_console(source, live.container), {}

    async def asked(
        self, p: Project, cfg: Config
    ) -> tuple[services.Container, dict[str, list[Any]]]:
        """The user asked (a command): the console's container in a trusted folder."""
        async with p.console_lock:
            if p.live is not None and not p.live_stale:
                return p.live.container, p.live.arguments
            if self.plugin.live_allowed(p):
                source, generation = await self.source(p), p.generation
                try:
                    found = services.Live(*await bounded(_read_live, p.root, cfg, source))
                except console.ConsoleError as e:
                    p.note = str(e)
                else:
                    if p.generation == generation:
                        p.live, p.live_stale = found, False
                    return found.container, found.arguments
        return await self.quiet(p)

    # -- the caret ---------------------------------------------------------------------------
    def _applies(self, view: api.View, p: Project) -> bool:
        """YAML outside ``config/`` (CI, compose files) has an ``@`` and ``%`` of its own."""
        if view.length() > MAX_TAB_CHARS:
            return False
        if view.syntax != "yaml":
            return True
        path = view.path
        return path is None or "config" in p.shown(str(path)).split("/")[:-1]

    def _ref(self, view: api.View, pos: int) -> tuple[Project, Ref, int] | None:
        p = self.plugin.project()
        if p is None or not self._applies(view, p):
            return None
        line, begin, col = self.plugin._line(view, pos)
        ref = config_refs.ref_at(view.syntax, line, col)
        return None if ref is None else (p, ref, begin)

    def _files(self, p: Project, view: api.View | None = None) -> index.ProjectIndex:
        """This request's files, the unsaved text of ``view`` included (GUI thread)."""
        budget = index.Budget(time.monotonic() + LOOKUP_DEADLINE, threading.Event())
        overrides = None
        if view is not None and view.path is not None and view.is_dirty:
            overrides = {str(view.path): view.text().replace("\r\n", "\n")}
        return index.index_for(str(p.root), p.paths, overrides, budget)

    # -- go to definition --------------------------------------------------------------------
    def definition(self, view: api.View, pos: int) -> Any:
        """Service ids, parameters, variables and the class names of YAML: nothing else knows
        them, so a normal provider."""
        at = self._ref(view, pos)
        if at is None:
            return None
        p, ref, _ = at
        files = self._files(p, view)
        here = (str(view.path) if view.path is not None else "", view.line_of(pos))

        async def find() -> list[api.Location]:
            if ref.kind in ("env", "env_name"):
                found = await _threaded(files, _variable_places, ref)
            else:
                c, _ = await self.quiet(p)
                psr4 = await self.plugin.psr4(p)
                found = await _threaded(files, places, ref, c, p.root, psr4)
            # the declaration the caret is on is not a place to go to
            found = [f for f in found if (f.path, f.line) != here]
            return [api.Location(Path(f.path), f.line, f.col, f.title or None) for f in found]

        return find()

    # -- hover -------------------------------------------------------------------------------
    def hover(self, view: api.View, pos: int) -> Any:
        at = self._ref(view, pos)
        if at is None:
            return self._hover_injected(view, pos) if view.syntax == "php" else None
        p, ref, begin = at
        region = api.Region(begin + ref.begin, begin + ref.end)
        files = self._files(p, view)

        async def describe() -> api.Hover | None:
            if ref.kind in ("env", "env_name"):
                text = await _threaded(files, _describe_variable, ref)
            else:
                c, _ = await self.quiet(p)
                text = describe_ref(ref, c, p.shown)
            return api.Hover(text, region) if text else None

        return describe()

    def _hover_injected(self, view: api.View, pos: int) -> Any:
        """``$mailer`` in a constructor, ``$this->mailer`` in the class."""
        line, begin, col = self.plugin._line(view, pos)
        m = next((m for m in _VARIABLE.finditer(line) if m.start(1) <= col <= m.end(2)), None)
        if m is None:
            return None
        p = self.plugin.project()
        if p is None or not self._applies(view, p):
            return None
        text, name, is_property = view.text(), m.group(2), m.group(1) != "$"
        region = api.Region(begin + m.start(2), begin + m.end(2))

        async def describe() -> api.Hover | None:
            found = await asyncio.to_thread(_injected_at, text, pos, name, is_property)
            if found is None:
                return None
            c, arguments = await self.quiet(p)
            info, method, parameter = found
            if not c.of_class(info.fqcn):
                return None  # an entity, a DTO: the container does not build it
            w = services.wire(c, info, method, parameter, arguments)
            if method.name != "__construct" and not method.required and w.kind != "service":
                return None  # a request, an entity, a route's value
            return api.Hover(describe_wiring(w), region)

        return describe()

    # -- completion ----------------------------------------------------------------------------
    def complete(self, view: api.View, pos: int) -> Any:
        p = self.plugin.project()
        if p is None or not self._applies(view, p):
            return None
        line, begin, col = self.plugin._line(view, pos)
        ref = config_refs.completion_at(view.syntax, line, col)
        if ref is None:
            return None
        replace = api.Region(begin + ref.begin, begin + ref.end)
        files = self._files(p, view)
        in_double_quotes = line[: ref.begin].rstrip("@?!").endswith('"')

        async def items() -> list[api.CompletionItem]:
            if ref.kind == "env":
                names = await _threaded(files, _variable_names)
                return [api.CompletionItem(n, "value", detail=d, replace=replace) for n, d in names]
            c, _ = await self.quiet(p)
            if ref.kind == "parameter":
                out = [
                    api.CompletionItem(q.name, "value", detail=q.value[:80], replace=replace)
                    for q in c.parameters.values()
                ]
                out += [
                    api.CompletionItem(n, "value", detail="set by the kernel", replace=replace)
                    for n in services.KERNEL_PARAMETERS
                    if n not in c.parameters
                ]
                return out + [
                    api.CompletionItem(f"env({n})", "value", detail=d, replace=replace)
                    for n, d in await _threaded(files, _variable_names)
                ]
            return [
                api.CompletionItem(
                    s.id,
                    "class" if s.id == s.cls else "value",
                    detail=f"alias of {s.alias}" if s.alias else s.cls,
                    insert_text=s.id.replace("\\", "\\\\") if in_double_quotes else None,
                    replace=replace,
                )
                for s in c.services.values()
                if not s.id.startswith(".") and " " not in s.id
            ]

        return items()

    # -- commands --------------------------------------------------------------------------
    def _open(self, p: Project, find: Callable[[scan.Psr4], tuple[str, int] | None], what: str):
        """Open the place ``find`` answers in a worker thread, or say that there is none."""

        async def work() -> tuple[str, int] | None:
            psr4 = await self.plugin.psr4(p)
            return await asyncio.to_thread(find, psr4)

        def done(place: tuple[str, int] | None) -> None:
            if place is not None:
                self.plugin.open_at(*place)
            elif self.ctx.window is not None:
                self.ctx.window.status_message(f"Symfony: {what} is not in the project")

        self.plugin.run(work(), done, "opening")

    def cmd_go_to_service(self, c: api.CommandContext) -> None:
        p, window = self.plugin._project_or_say(), c.window
        if p is None or window is None:
            return

        def picked(container: services.Container, s: services.Service) -> None:
            self._open(p, lambda psr4: service_place(s, container, p.root, psr4), s.id)

        def done(answer: tuple[services.Container, Any]) -> None:
            container, _ = answer
            self.plugin.announce(p)
            found = [s for s in container.services.values() if not s.id.startswith(".")]
            if not found:
                window.status_message("Symfony: no services found")
                return
            # the project's own first
            found.sort(key=lambda s: (not s.file, s.id.lower()))
            items = [
                api.QuickItem(
                    s.id, f"→ {s.alias}" if s.alias else s.cls if s.cls != s.id else "", s
                )
                for s in found
            ]
            window.quick_panel(
                items,
                lambda item: picked(container, item.payload),
                placeholder="Service id or class",
            )

        self.plugin.run(self.asked(p, self.plugin.config()), done, "reading services")

    def cmd_show_autowiring(self, c: api.CommandContext) -> None:
        p, window, view = self.plugin._project_or_say(), c.window, c.view
        if p is None or window is None:
            return
        if view is None or view.syntax != "php" or view.length() > MAX_TAB_CHARS:
            window.status_message("Symfony: open the PHP class whose autowiring you want to see")
            return
        text = view.text()
        selections = view.selections()
        pos = selections[0].b if selections else 0
        files = self._files(p)

        async def work() -> tuple[services.Container, classes.ClassInfo | None, list[Row]]:
            info = await asyncio.to_thread(_class_at, text, pos)
            if info is None or not services.injected_methods(info):
                return services.Container(), info, []
            container, arguments = await self.asked(p, self.plugin.config())
            return container, info, services.wirings(container, info, arguments)

        def picked(container: services.Container, w: services.Wiring) -> None:
            if w.kind == "several":
                window.quick_panel(
                    [api.QuickItem(name, "", name) for name in w.choices],
                    lambda item: self._open(
                        p,
                        lambda psr4: services.class_place(item.payload, container, p.root, psr4),
                        item.payload,
                    ),
                    placeholder=f"{w.parameter.type} has several implementations",
                )
                return
            self._open(
                p, lambda psr4: wiring_place(w, container, files, p.root, psr4), w.text or w.why
            )

        def done(answer: tuple[services.Container, classes.ClassInfo | None, list[Row]]) -> None:
            container, info, rows = answer
            self.plugin.announce(p)
            if info is None or not rows:
                name = info.name if info is not None else "this file"
                window.status_message(f"Symfony: nothing is injected into {name}")
                return
            rows.sort(key=lambda r: not r[1].parameter.begin <= pos <= r[1].parameter.end)
            items = [api.QuickItem(*wiring_row(m, w), w) for m, w in rows]
            registered = bool(container.of_class(info.fqcn))
            window.quick_panel(
                items,
                lambda item: picked(container, item.payload),
                placeholder=f"Injected into {info.name}"
                + ("" if registered else " (not registered as a service)"),
            )

        self.plugin.run(work(), done, "reading services")

    def cmd_uses_of_env(self, c: api.CommandContext) -> None:
        p, window, view = self.plugin._project_or_say(), c.window, c.view
        if p is None or window is None:
            return

        def search(name: str) -> None:
            files = self._files(p)

            def done(found: list[index.Location]) -> None:
                if not found:
                    window.status_message(f"Symfony: {name} is not used by the project's code")
                elif len(found) == 1:
                    self.plugin.open_at(found[0].path, found[0].line)
                else:
                    items = [api.QuickItem(f.title, "", f) for f in found]
                    window.quick_panel(
                        items,
                        lambda item: self.plugin.open_at(item.payload.path, item.payload.line),
                        placeholder=f"Uses of {name}",
                    )

            self.plugin.run(_threaded(files, env.uses, name), done, "searching")

        if view is not None and (selections := view.selections()):
            at = self._ref(view, selections[0].b)
            if at is not None and at[1].kind in ("env", "env_name"):
                search(at[1].name)
                return

        def choose(names: list[tuple[str, str]]) -> None:
            if not names:
                window.status_message("Symfony: no .env file with variables")
                return
            window.quick_panel(
                [api.QuickItem(n, d, n) for n, d in names],
                lambda item: search(item.payload),
                placeholder="Environment variable",
            )

        self.plugin.run(_threaded(self._files(p), _variable_names), choose, "reading .env")


# -- worker threads and texts ------------------------------------------------------------------
async def _threaded(files: index.ProjectIndex, fn: Callable[..., Any], *args: Any) -> Any:
    """``fn(files, *args)`` in a worker thread; [] when its time ran out; stopped when the
    editor no longer waits."""
    try:
        return await asyncio.to_thread(fn, files, *args)
    except index.Cancelled:
        return []
    finally:
        files.budget.cancel.set()


def _read_live(
    root: Path, cfg: Config, source: services.Container, budget: index.Budget | None = None
) -> tuple[services.Container, dict[str, list[Any]]]:
    text = console.run(
        cfg.php,
        cfg.console,
        ["debug:container", "--format=json"],
        cwd=root,
        timeout=cfg.timeout,
        max_output=MAX_CONTAINER_BYTES,
        cancel=budget.cancel if budget else None,
        command_line=cfg.command,
    )
    return services.merge_console(console.container_json(text), source)


def _variable_places(files: index.ProjectIndex, ref: Ref) -> list[index.Location]:
    """A variable's assignments; from an assignment itself, where the variable is used."""
    if ref.kind == "env_name":
        return env.uses(files, ref.name)
    return env.definitions(files, ref.name)


def _variable_names(files: index.ProjectIndex) -> list[tuple[str, str]]:
    """``(name, the files that set it)`` of every variable, sorted."""
    where: dict[str, list[str]] = {}
    for v in env.all_variables(files):
        names = where.setdefault(v.name, [])
        if (name := Path(v.file).name) not in names:
            names.append(name)
    return [(n, ", ".join(where[n])) for n in sorted(where)]


def _describe_variable(files: index.ProjectIndex, ref: Ref) -> str:
    found = [v for v in env.all_variables(files) if v.name == ref.name]
    if not found:
        if not ref.sure:
            return ""
        return f"Environment variable `{ref.name}` — not in the project's `.env` files"
    lines = "\n".join(f"- `{Path(v.file).name}`: {v.shown}" for v in found)
    return f"Environment variable **{ref.name}**\n\n{lines}"


def places(
    files: index.ProjectIndex, ref: Ref, c: services.Container, root: Path, psr4: scan.Psr4
) -> list[index.Location]:
    """Where a service id, a class name or a parameter leads."""
    files.budget.check()
    if ref.kind == "parameter":
        q = c.parameters.get(ref.name)
        return [index.Location(q.file, q.line, 0, f"parameter {q.name}")] if q else []
    out: list[index.Location] = []
    s = c.services.get(ref.name) if ref.kind == "service" else None
    if ref.kind == "service" and s is None:
        return []
    target = c.resolve(ref.name) if s is not None else None
    cls = target.cls if target is not None else ref.name if ref.kind == "class" else ""
    place = services.class_place(cls, c, root, psr4) if cls else None
    if place is not None:
        path, line = place
        if ref.method:
            line = scan.locate_method(Path(path), ref.method, root, line)
        out.append(index.Location(path, line, 0, f"class {cls}"))
    for declared in (s, target):
        if declared is None or not declared.file or not declared.file.endswith((".yaml", ".yml")):
            continue
        found = index.Location(declared.file, declared.line, 0, f"service {declared.id}")
        if found not in out:
            out.append(found)
    return out


def service_place(
    s: services.Service, c: services.Container, root: Path, psr4: scan.Psr4
) -> tuple[str, int] | None:
    """A service's class; its declaration when the class is not in the project folder."""
    target = c.resolve(s.id) or s
    place = services.class_place(target.cls, c, root, psr4) if target.cls else None
    if place is None and (target.file or s.file):
        place = (target.file, target.line) if target.file else (s.file, s.line)
    return place


def wiring_place(
    w: services.Wiring,
    c: services.Container,
    files: index.ProjectIndex,
    root: Path,
    psr4: scan.Psr4,
) -> tuple[str, int] | None:
    if w.kind == "service":
        return service_place(services.Service(w.text, w.cls), c, root, psr4)
    if w.kind == "parameter" and w.text in c.parameters:
        q = c.parameters[w.text]
        return q.file, q.line
    if w.kind == "env":
        files.budget.deadline = time.monotonic() + LOOKUP_DEADLINE  # the panel was open a while
        found = env.definitions(files, w.text)
        return (found[0].path, found[0].line) if found else None
    return None


def describe_ref(ref: Ref, c: services.Container, shown: Callable[[str], str]) -> str:
    """The hover of a service id or a parameter ("": nothing to say)."""
    if ref.kind == "parameter":
        q = c.parameters.get(ref.name)
        if q is not None:
            return f"Parameter **{q.name}**\n\n`{q.value or '…'}`\n\n`{shown(q.file)}:{q.line + 1}`"
        if ref.name in services.KERNEL_PARAMETERS:
            return f"Parameter **{ref.name}** — set by the kernel"
        if not ref.sure:
            return ""
        return f"Parameter `{ref.name}` — not in the project's configuration (a bundle's?)"
    s = c.services.get(ref.name)
    if s is None:
        if not ref.sure or ref.kind == "class":
            return ""
        if c.complete:
            return f"Service `{ref.name}` — **not found**"
        return (
            f"Service `{ref.name}` — not known to the source reading (services of bundles come "
            "from the console: *Symfony: Go to Service…*)"
        )
    target = c.resolve(s.id)
    out = [f"Service **{s.id}**"]
    if s.alias:
        out.append(f"alias of `{target.id if target else s.alias}`")
    if target is not None and target.cls and target.cls != s.id:
        out.append(f"`{target.cls}`")
    if target is not None and target.description:
        out.append(target.description)
    if target is not None and target.tags:
        out.append("tags: " + ", ".join(f"`{t}`" for t in target.tags[:12]))
    if s.file:
        out.append(f"`{shown(s.file)}:{s.line + 1}`")
    return "\n\n".join(out)


def describe_wiring(w: services.Wiring) -> str:
    name = f"`${w.parameter.name}`"
    if w.kind == "service":
        cls = f" (`{w.cls}`)" if w.cls and w.cls != w.text else ""
        return f"Symfony injects the service **{w.text}**{cls} into {name}\n\n_{w.why}_"
    if w.kind == "tagged":
        return f"Symfony injects the services tagged **{w.text}** into {name}\n\n_{w.why}_"
    if w.kind == "env":
        return f"Symfony passes the environment variable **{w.text}** to {name}\n\n_{w.why}_"
    if w.kind == "parameter":
        return f"Symfony passes the parameter **{w.text}** to {name}\n\n_{w.why}_"
    if w.kind in ("value", "default"):
        return f"Symfony passes `{w.text}` to {name}\n\n_{w.why}_"
    if w.kind == "several":
        rows = "\n".join(f"- `{c}`" for c in w.choices[:12])
        return f"Symfony cannot choose a service for {name}: {w.why}\n\n{rows}"
    return f"Symfony: no service for {name} — {w.why}"


def wiring_row(m: classes.Method, w: services.Wiring) -> tuple[str, str]:
    """``(text, hint)`` of a row of *Show Autowiring*."""
    what = {
        "service": w.text,
        "tagged": f"services tagged {w.text}",
        "env": f"%env({w.text})%",
        "parameter": f"%{w.text}%",
        "several": f"? {len(w.choices)} implementations",
        "none": "?",
    }.get(w.kind, w.text)
    if w.kind == "service" and w.cls and w.cls != w.text:
        what += f"  ({_short(w.cls)})"
    where = "" if m.name == "__construct" else f"{m.name}() "
    kind = f"{w.parameter.type} · " if w.parameter.type else ""
    return f"{where}${w.parameter.name}  →  {what}", f"{kind}{w.why}"


def _class_at(text: str, pos: int) -> classes.ClassInfo | None:
    """The class around the offset ``pos`` (the file's first one when it is before all)."""
    found = classes.classes_in(text)
    before = [i for i in found if i.offset <= pos]
    return before[-1] if before else found[0] if found else None


def _injected_at(
    text: str, pos: int, name: str, is_property: bool
) -> tuple[classes.ClassInfo, classes.Method, classes.Parameter] | None:
    """The injected parameter ``$name`` the caret is in, or the constructor's that
    ``$this->name`` was filled from."""
    info = _class_at(text, pos)
    if info is None:
        return None
    for m in services.injected_methods(info):
        for q in m.parameters:
            if q.name != name:
                continue
            if (is_property and m.name == "__construct") or q.begin <= pos <= q.end:
                return info, m, q
    return None
