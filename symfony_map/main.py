"""Symfony Map: the editor side.

What the project has (routes, templates, console commands, entities) is read once per
project folder and kept until something changes (a saved PHP / Twig / YAML file, the set of
files, a setting, the folder's trust, *Symfony: Refresh*):

* **static** (``scan.py``) - from the source; always available, never runs anything;
* **live** (``console.py``) - routes and commands from the project's ``bin/console``; only
  in a trusted folder with ``symfony_map.live`` on, never on a hover or while typing (those
  only ever get what was read before). When it fails (no PHP, a broken container) the
  static reading is used and the status bar says why, once.

The project's files are the editor's own list (``ctx.project_files()``, plugin API 1.9): no
folder is walked here. Reading happens off the GUI thread (``asyncio.to_thread`` on the
editor's loop); the providers take what they need from the view first and return a
coroutine. Go to definition is two providers: the routes (nothing else answers those) and a
*fallback* one for the rest, asked only when the language server and the other providers
found nothing, so there is never a second list next to a server's exact answer.
"""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Callable, Coroutine
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from untitled3000 import api

from . import console, diagrams, index, lookup, scan
from .refs import completion_at, ref_at

NAME = "symfony_map"
ROUTES_VIEW = "routes"
SYNTAXES = ("php", "twig")
DEFINITION_SYNTAXES = lookup.SYNTAXES  # also Stimulus attributes in plain HTML
WATCHED_SUFFIXES = (".php", ".twig", ".yaml", ".yml")
PROVIDER_TIMEOUT = 6.0
STATIC_DEADLINE = 30.0  # the static reading of the whole project stops after this
LOOKUP_DEADLINE = 4.5  # the search stops at the next file once this has passed
LINE_WINDOW = 1000
MAX_TAB_CHARS = 1_000_000  # a larger tab is not searched
NOT_SYMFONY_TTL = 5.0  # seconds a folder that is not a Symfony project is not asked again
MAX_OUTPUT_CHARS = 2_000_000


@dataclass(frozen=True, slots=True)
class Config:
    live: bool
    php: tuple[str, ...]
    console: str
    timeout: float
    command_timeout: float


@dataclass
class Project:
    root: Path
    psr4: scan.Psr4
    routes: list[scan.Route] | None = None
    static_routes: list[scan.Route] | None = None  # what hovers and completion read (no console)
    commands: list[scan.Command] | None = None
    templates: dict[str, str] | None = None
    paths: tuple[str, ...] = ()  # the editor's file list as of the last snapshot
    version: int = -1
    ready: bool = True
    mode: str = ""  # "live" | "static" once the routes were read
    note: str = ""  # why live reading was not used
    told: bool = False
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    def forget(self) -> None:
        self.routes = self.static_routes = self.commands = self.templates = None
        self.version = -1
        self.mode = self.note = ""
        self.told = False
        self.psr4 = scan.Psr4.read(self.root)
        index.forget(str(self.root))

    def shown(self, path: str) -> str:
        try:
            return Path(path).relative_to(self.root).as_posix()
        except ValueError:
            return path


async def bounded[T](fn: Callable[..., T], *args: Any) -> T:
    """``fn(*args, budget)`` in a worker thread: the budget has a deadline and is cancelled
    when this coroutine is (the editor stopped waiting), so the reading stops at the next
    file instead of running on."""
    budget = index.Budget(time.monotonic() + STATIC_DEADLINE, threading.Event())
    try:
        return await asyncio.to_thread(fn, *args, budget)
    finally:
        budget.cancel.set()


class RoutesTree(api.TreeDataProvider):
    def __init__(self, plugin: SymfonyMap) -> None:
        self.plugin = plugin

    def children(self, parent: api.TreeItem | None) -> Any:
        if parent is not None:
            return []
        p = self.plugin.project()
        if p is None:
            return []
        live = self.plugin.live_allowed(p)
        cfg = self.plugin.config()

        async def load() -> list[api.TreeItem]:
            routes = await self.plugin.get_routes(p, cfg, live)
            return [
                api.TreeItem(
                    r.name,
                    r.name,
                    description=f"{r.verbs}  {r.path}",
                    tooltip=r.controller or None,
                    icon="function",
                    context="route",
                )
                for r in routes
            ]

        return load()

    def on_activate(self, item: api.TreeItem) -> None:
        self.plugin.open_route(item.id)


class SymfonyMap:
    def __init__(self, ctx: api.PluginContext) -> None:
        self.ctx = ctx
        self.projects: dict[Path, Project] = {}
        self.not_symfony: dict[Path, float] = {}
        self.tree: api.TreeView | None = None

    def activate(self) -> None:
        ctx = self.ctx
        for cid, fn in (
            ("symfony_map.go_to_route", self.cmd_go_to_route),
            ("symfony_map.toggle_routes_pane", self.cmd_toggle_routes_pane),
            ("symfony_map.uses_of_template", self.cmd_uses_of_template),
            ("symfony_map.show_entity_diagram", self.cmd_show_entity_diagram),
            ("symfony_map.run_console_command", self.cmd_run_console_command),
            ("symfony_map.refresh", self.cmd_refresh),
        ):
            ctx.commands.register(cid, fn)
        c: Any = ctx
        ctx.definition_provider(self.definition, syntaxes=list(SYNTAXES), timeout=PROVIDER_TIMEOUT)
        # fallback=True (API 1.9): only when the server and the other providers found nothing
        c.definition_provider(
            self.definition_fallback,
            syntaxes=list(DEFINITION_SYNTAXES),
            timeout=PROVIDER_TIMEOUT,
            fallback=True,
        )
        ctx.hover_provider(self.hover, syntaxes=list(SYNTAXES), timeout=4.0)
        ctx.completion_provider(
            self.complete, syntaxes=list(SYNTAXES), trigger_characters=["'", '"', "/"], timeout=4.0
        )
        self.tree = ctx.tree_view(ROUTES_VIEW, provider=RoutesTree(self), show_filter=True)
        ctx.events.on("file_saved", self.on_saved)
        ctx.events.on("settings_changed", self.on_settings_changed)
        ctx.events.on("trust_changed", lambda _e: self.forget_all())
        ctx.on_dispose(index.forget)

    # -- configuration and projects ------------------------------------------------------
    def config(self) -> Config:
        s = self.ctx.settings

        def seconds(key: str, default: float) -> float:
            v = s.get_own(key, default)
            ok = isinstance(v, int | float) and not isinstance(v, bool) and v > 0
            return float(v) if ok else default

        raw = s.get_own("php", "php")
        if isinstance(raw, list) and raw and all(isinstance(a, str) and a for a in raw):
            php = tuple(raw)
        elif isinstance(raw, str) and raw.strip():
            php = (raw.strip(),)  # one program: a path with spaces is fine
        else:
            php = ("php",)
        script = s.get_own("console", "bin/console")
        return Config(
            live=s.get_own("live", True) is True,
            php=php,
            console=script if isinstance(script, str) and script else "bin/console",
            timeout=seconds("timeout", 30.0),
            command_timeout=seconds("command_timeout", 120.0),
        )

    def project(self) -> Project | None:
        """The active window's project when it is a Symfony one."""
        window = self.ctx.window
        root = window.project_root if window is not None else None
        if root is None:
            return None
        p = self.projects.get(root)
        if p is None:
            now = time.monotonic()
            if now - self.not_symfony.get(root, -NOT_SYMFONY_TTL) < NOT_SYMFONY_TTL:
                return None
            if not scan.is_symfony_project(root):
                self.not_symfony[root] = now
                return None
            p = self.projects[root] = Project(root, scan.Psr4.read(root))
        files = self.project_files(root)
        if files is not None:
            if files.version != p.version:
                p.forget()
            p.paths, p.version, p.ready = tuple(files.paths), files.version, files.ready
            if not files.ready:
                p.version = -1  # read again once the editor's first scan is through
        return p

    def project_files(self, root: Path) -> Any:
        """The editor's file list of ``root`` (API 1.9; None: not known)."""
        c: Any = self.ctx
        fn = getattr(c, "project_files", None)
        return fn(root) if fn is not None else None

    def live_allowed(self, p: Project) -> bool:
        """GUI thread: may the project's ``bin/console`` be run?"""
        cfg = self.config()
        return cfg.live and self.ctx.is_trusted(p.root) and (p.root / cfg.console).is_file()

    def forget_all(self) -> None:
        for p in self.projects.values():
            p.forget()
        if self.tree is not None:
            self.tree.refresh()

    # -- reading (the editor's asyncio loop; blocking work in a thread) --------------------
    async def get_routes(
        self, p: Project, cfg: Config, live: bool, *, quiet: bool = False
    ) -> list[scan.Route]:
        """The routes. ``quiet`` (hover, completion, go to definition): never starts the
        console - the static reading, kept apart until a command asks for the live one."""
        paths, p_version = p.paths, p.version
        async with p.lock:
            if p.routes is not None:
                return p.routes
            if quiet and live:
                if p.static_routes is None:
                    p.static_routes = await bounded(scan.read_routes, p.root, p.psr4, paths)
                return p.static_routes
            routes, mode, note = await bounded(_read_routes, p, cfg, live, paths)
            if p.version == p_version and p_version >= 0:  # not while the file list moves on
                p.routes, p.mode, p.note = routes, mode, note
            return routes

    async def get_templates(self, p: Project) -> dict[str, str]:
        if p.templates is None:
            p.templates = await bounded(scan.read_templates, p.root, p.paths)
        return p.templates

    async def get_commands(self, p: Project, cfg: Config, live: bool) -> list[scan.Command]:
        if p.commands is None:
            p.commands = await bounded(_read_commands, p, cfg, live, p.paths)
        return p.commands

    def run(
        self,
        work: Coroutine[Any, Any, Any],
        on_done: Callable[[Any], None],
        what: str,
    ) -> None:
        """``ctx.run_async`` with a failure shown in the status bar."""

        def failed(e: BaseException) -> None:
            self.ctx.log.warning(f"{what}: {e}")
            window = self.ctx.window
            if window is not None:
                window.status_message(f"Symfony: {what} failed: {e}")

        self.ctx.run_async(work, on_done=on_done, on_error=failed)

    def announce(self, p: Project) -> None:
        """Once per reading: say why the live reading was not used."""
        window = self.ctx.window
        if p.note and not p.told and window is not None:
            p.told = True
            window.status_message(f"Symfony: {p.note} — reading the source only", 8.0)

    # -- events ----------------------------------------------------------------------------
    def on_saved(self, event: api.Event) -> None:
        path = event.path
        if path is None or path.suffix not in WATCHED_SUFFIXES:
            return
        for p in self.projects.values():
            if p.root in path.parents:
                p.forget()
                if self.tree is not None:
                    self.tree.refresh()

    def on_settings_changed(self, event: api.Event) -> None:
        if any(str(k).startswith(NAME + ".") for k in event.keys or ()):
            self.forget_all()

    # -- providers -------------------------------------------------------------------------
    def _line(self, view: api.View, pos: int) -> tuple[str, int, int]:
        """``(text of the caret's line, the line's offset, the column)``."""
        region = view.line_region(view.line_of(pos))
        text = view.substr(region).rstrip("\r\n")
        col = pos - region.begin
        if len(text) > 2 * LINE_WINDOW:  # a minified file: only the part around the caret
            a = max(0, col - LINE_WINDOW)
            return text[a : col + LINE_WINDOW], region.begin + a, col - a
        return text, region.begin, col

    def definition(self, view: api.View, pos: int) -> Any:
        """Route names (``path('blog_show')``): nothing else knows them, so a normal provider."""
        p = self.project()
        if p is None:
            return None
        line, _, col = self._line(view, pos)
        ref = ref_at(line, col)
        if ref is None or ref.kind != "route":
            return None
        cfg, live = self.config(), self.live_allowed(p)

        async def route() -> list[api.Location]:
            return [
                api.Location(Path(r.file), r.line, title=f"{r.name} → {r.action or r.path}")
                for r in await self.get_routes(p, cfg, live, quiet=True)
                if r.name == ref.name and r.file
            ]

        return route()

    def definition_fallback(self, view: api.View, pos: int) -> Any:
        """Templates, Twig functions / filters / tests, message keys, Stimulus: asked only
        when no server and no other provider answered."""
        p = self.project()
        if p is None or view.length() > MAX_TAB_CHARS:
            return None
        line, _, col = self._line(view, pos)
        ref = ref_at(line, col)
        if ref is not None and ref.kind == "route":
            return None
        syntax = view.syntax
        if syntax == "php" and "'" not in line and '"' not in line and "<" not in line:
            return None  # PHP code: the language server's (the editor's) business
        # everything read from the view here, on the GUI thread; the files in a thread
        text = view.text()
        path = str(view.path) if view.path is not None else ""
        paths, root = p.paths, str(p.root)

        async def find() -> list[api.Location]:
            if ref is not None:  # a template of templates/: already listed
                known = (await self.get_templates(p)).get(ref.name)
                if known:
                    return [api.Location(Path(known), 0, title=f"template {ref.name}")]
            budget = index.Budget(time.monotonic() + LOOKUP_DEADLINE, threading.Event())
            files = index.index_for(root, paths, {path: text} if path else None, budget)
            try:
                found = await asyncio.to_thread(lookup.definitions, files, syntax, path, text, pos)
            except index.Cancelled:
                return []
            finally:
                budget.cancel.set()
            return [api.Location(Path(f.path), f.line, f.col, f.title or None) for f in found]

        return find()

    def hover(self, view: api.View, pos: int) -> Any:
        p = self.project()
        if p is None:
            return None
        text, begin, col = self._line(view, pos)
        ref = ref_at(text, col)
        if ref is None:
            return None
        cfg, live = self.config(), self.live_allowed(p)
        region = api.Region(begin + ref.begin, begin + ref.end)

        async def describe() -> api.Hover | None:
            if ref.kind == "template":
                path = (await self.get_templates(p)).get(ref.name)
                if path is None:
                    return api.Hover(
                        f"Template `{ref.name}` — **not found** in `templates/`", region
                    )
                return api.Hover(f"Template `{ref.name}`\n\n`{p.shown(path)}`", region)
            for r in await self.get_routes(p, cfg, live, quiet=True):
                if r.name == ref.name:
                    action = f" → `{r.controller}`" if r.controller else ""
                    return api.Hover(f"Route **{r.name}**\n\n`{r.verbs} {r.path}`{action}", region)
            return api.Hover(
                f"Route `{ref.name}` — **not found** ({p.mode or 'static'} reading)", region
            )

        return describe()

    def complete(self, view: api.View, pos: int) -> Any:
        p = self.project()
        if p is None:
            return None
        text, begin, col = self._line(view, pos)
        ref = completion_at(text, col)
        if ref is None:
            return None
        cfg, live = self.config(), self.live_allowed(p)
        replace = api.Region(begin + ref.begin, begin + ref.end)

        async def items() -> list[api.CompletionItem]:
            if ref.kind == "template":
                templates = await self.get_templates(p)
                return [
                    api.CompletionItem(name, "file", detail=p.shown(path), replace=replace)
                    for name, path in sorted(templates.items())
                ]
            return [
                api.CompletionItem(
                    r.name,
                    "value",
                    detail=f"{r.verbs} {r.path}",
                    documentation=r.controller or None,
                    replace=replace,
                )
                for r in await self.get_routes(p, cfg, live, quiet=True)
            ]

        return items()

    # -- commands --------------------------------------------------------------------------
    def _project_or_say(self) -> Project | None:
        p = self.project()
        window = self.ctx.window
        if p is None and window is not None:
            window.status_message("Symfony: this is not a Symfony project (no bin/console)")
        return p

    def open_at(self, path: str, line: int) -> None:
        window = self.ctx.window
        if window is not None and path:
            window.open_file(Path(path), line=line)

    def open_route(self, name: str) -> None:
        p = self.project()
        if p is None:
            return
        route = next((r for r in p.routes or [] if r.name == name), None)
        window = self.ctx.window
        if route is None or window is None:
            return
        if not route.file:
            window.status_message(f"Symfony: {route.controller or name} is not in the project")
            return
        self.open_at(route.file, route.line)

    def cmd_toggle_routes_pane(self, c: api.CommandContext) -> None:
        self.ctx.commands.execute("plugins.toggle_pane", {"pane": f"{NAME}.{ROUTES_VIEW}"})

    def cmd_refresh(self, c: api.CommandContext) -> None:
        self.forget_all()
        if c.window is not None:
            c.window.status_message("Symfony: the project will be read again")

    def cmd_go_to_route(self, c: api.CommandContext) -> None:
        p = self._project_or_say()
        window = c.window
        if p is None or window is None:
            return

        def done(routes: list[scan.Route]) -> None:
            self.announce(p)
            if not routes:
                window.status_message("Symfony: no routes found")
                return
            items = [
                api.QuickItem(f"{r.name}  {r.path}", f"{r.verbs} · {r.action}", r.name)
                for r in routes
            ]
            window.quick_panel(
                items, lambda item: self.open_route(item.payload), placeholder="Route name or path"
            )

        self.run(self.get_routes(p, self.config(), self.live_allowed(p)), done, "reading routes")

    def cmd_uses_of_template(self, c: api.CommandContext) -> None:
        p = self._project_or_say()
        window, view = c.window, c.view
        if p is None or window is None or view is None:
            return
        name = self._template_of(view, p)
        if name is None:
            window.status_message("Symfony: no template here (a .twig tab, or a template name)")
            return

        def done(uses: list[scan.TemplateUse]) -> None:
            if not uses:
                window.status_message(f"Symfony: {name} is not used by the project's code")
                return
            if len(uses) == 1:
                self.open_at(uses[0].file, uses[0].line)
                return
            items = [api.QuickItem(u.where, f"{p.shown(u.file)}:{u.line + 1}", u) for u in uses]
            window.quick_panel(
                items,
                lambda item: self.open_at(item.payload.file, item.payload.line),
                placeholder=f"Uses of {name}",
            )

        self.run(bounded(scan.template_uses, p.root, name, p.psr4, p.paths), done, "searching")

    def _template_of(self, view: api.View, p: Project) -> str | None:
        selections = view.selections()
        if selections:
            text, _, col = self._line(view, selections[0].b)
            ref = ref_at(text, col)
            if ref is not None and ref.kind == "template":
                return ref.name
        path = view.path
        if path is not None and path.suffix == ".twig":
            for base in scan.template_dirs(p.root):
                if base in path.parents:
                    return path.relative_to(base).as_posix()
        return None

    def cmd_show_entity_diagram(self, c: api.CommandContext) -> None:
        p = self._project_or_say()
        window = c.window
        if p is None or window is None:
            return

        def done(entities: list[scan.Entity]) -> None:
            title = f"Entities of {p.root.name}"
            window.new_file(diagrams.document(entities, title), title=title, syntax="markdown")
            if entities and self.ctx.commands.exists("markdown.toggle_preview"):
                self.ctx.commands.execute("markdown.toggle_preview")

        self.run(bounded(scan.read_entities, p.root, p.psr4, p.paths), done, "reading entities")

    def cmd_run_console_command(self, c: api.CommandContext, command: str | None = None) -> None:
        p = self._project_or_say()
        window = c.window
        if p is None or window is None:
            return
        cfg = self.config()
        if not self.ctx.is_trusted(p.root):
            window.status_message(
                "Symfony: not run, this folder is not trusted (Project: Trust This Folder)"
            )
            return
        if not (p.root / cfg.console).is_file():
            window.status_message(f"Symfony: {cfg.console} not found in the project")
            return

        def start(name: str) -> None:
            window.status_message(f"Symfony: running {name}…")

            def show(output: str) -> None:
                text = output[:MAX_OUTPUT_CHARS] or "(no output)\n"
                window.new_file(text, title=f"bin/console {name}")

            work = asyncio.to_thread(
                console.run, cfg.php, cfg.console, [name], cwd=p.root, timeout=cfg.command_timeout
            )
            self.run(work, show, name)

        if command:
            start(command)
            return

        def done(commands: list[scan.Command]) -> None:
            if not commands:
                window.status_message("Symfony: no console commands found")
                return
            items = [api.QuickItem(cmd.name, cmd.description, cmd.name) for cmd in commands]
            window.quick_panel(
                items, lambda item: start(item.payload), placeholder="Console command to run"
            )

        self.run(self.get_commands(p, cfg, self.live_allowed(p)), done, "reading commands")


def _read_routes(
    p: Project, cfg: Config, live: bool, paths: tuple[str, ...], budget: index.Budget | None = None
) -> tuple[list[scan.Route], str, str]:
    """Worker thread: ``(routes, mode, note)``."""
    note = ""
    if live:
        try:
            text = console.run(
                cfg.php,
                cfg.console,
                ["debug:router", "--format=json"],
                cwd=p.root,
                timeout=cfg.timeout,
            )
            return console.parse_routes(text, p.psr4, p.root), "live", ""
        except console.ConsoleError as e:
            note = str(e)
    return scan.read_routes(p.root, p.psr4, paths, budget), "static", note


def _read_commands(
    p: Project,
    cfg: Config,
    live: bool,
    paths: tuple[str, ...],
    budget: index.Budget | None = None,
) -> list[scan.Command]:
    if live:
        try:
            text = console.run(
                cfg.php, cfg.console, ["list", "--format=json"], cwd=p.root, timeout=cfg.timeout
            )
            return console.parse_commands(text)
        except console.ConsoleError:
            pass
    return scan.read_commands(p.root, p.psr4, paths, budget)


_plugin: SymfonyMap | None = None


def activate(ctx: api.PluginContext) -> None:
    global _plugin
    _plugin = SymfonyMap(ctx)
    _plugin.activate()


def deactivate() -> None:
    global _plugin
    _plugin = None
