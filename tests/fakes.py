"""Test doubles of the editor side of ``untitled3000.api`` 1.1 (the real ABCs, implemented
in memory; the members API 1.2 and 1.3 added are stubs, or per-tab state), of an editor before
API 1.1 (no ``on_will_save`` / ``View.set_text``) and of the editor's save-participant run
(``ctx.on_will_save``)."""

from __future__ import annotations

import asyncio
import inspect
from collections.abc import (
    Awaitable,
    Callable,
    Coroutine,
    Iterable,
    Iterator,
    Mapping,
    Sequence,
)
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, ClassVar

from untitled3000 import api

from shared.formatkit.textedit import line_hunks, map_selections


class FakeView(api.View):
    _next_id = 1

    def __init__(self, text: str = "", *, path: Path | None = None, syntax: str = "python") -> None:
        self._text = text
        self._path = path
        self._syntax = syntax
        self._alive = True
        self._selections: list[api.Region] = [api.Region(0, 0)]
        self._depth = 0
        self.edit_groups = 0
        self.edits_outside_group = 0
        self.ops: list[tuple[str, int, int, str]] = []  # (kind, begin, end, text)
        self.set_text_calls: list[tuple[str, bool]] = []  # (text, minimal)
        self.state: dict[str, Any] = {}  # API 1.2 per-tab state
        self._id = FakeView._next_id
        FakeView._next_id += 1

    # -- test helpers
    def close(self) -> None:
        self._alive = False

    def type_text(self, pos: int, text: str) -> None:
        """The user typing (not through the plugin)."""
        self._text = self._text[:pos] + text + self._text[pos:]

    # -- api.View
    @property
    def id(self) -> int:
        return self._id

    @property
    def path(self) -> Path | None:
        return self._path

    @property
    def syntax(self) -> str:
        return self._syntax

    @property
    def is_dirty(self) -> bool:
        return False

    @property
    def is_alive(self) -> bool:
        return self._alive

    def text(self) -> str:
        return self._text

    def substr(self, region: api.Region) -> str:
        return self._text[region.begin : region.end]

    def length(self) -> int:
        return len(self._text)

    def _line_starts(self) -> list[int]:
        starts = [0]
        for i, ch in enumerate(self._text):
            if ch == "\n":
                starts.append(i + 1)
        return starts

    def line_count(self) -> int:
        return len(self._line_starts())

    def line_of(self, pos: int) -> int:
        return sum(1 for s in self._line_starts()[1:] if s <= pos)

    def line_region(self, line: int) -> api.Region:
        starts = self._line_starts()
        begin = starts[line]
        end = starts[line + 1] - 1 if line + 1 < len(starts) else len(self._text)
        return api.Region(begin, end)

    def selections(self) -> list[api.Region]:
        return list(self._selections)

    def set_selections(
        self, regions: Sequence[api.Region | tuple[int, int]], main: int = 0
    ) -> None:
        out = [r if isinstance(r, api.Region) else api.Region(*r) for r in regions]
        if not out:
            raise ValueError("set_selections needs at least one region")
        self._selections = out[main:] + out[:main]

    def insert(self, pos: int, text: str) -> None:
        self._record("insert", pos, pos, text)
        self._text = self._text[:pos] + text + self._text[pos:]

    def replace(self, region: api.Region, text: str) -> None:
        self._record("replace", region.begin, region.end, text)
        self._text = self._text[: region.begin] + text + self._text[region.end :]

    def _record(self, kind: str, a: int, b: int, text: str) -> None:
        if self._depth == 0:
            self.edits_outside_group += 1
        self.ops.append((kind, a, b, text))

    def edit(self) -> AbstractContextManager[None]:
        @contextmanager
        def group() -> Iterator[None]:
            if self._depth == 0:
                self.edit_groups += 1
            self._depth += 1
            try:
                yield
            finally:
                self._depth -= 1

        return group()

    def set_text(self, text: str, *, minimal: bool = True) -> bool:
        """Like the editor: one undo step, only the changed line hunks replaced (recorded
        as one ``set_text`` op), selections mapped through them."""
        self.set_text_calls.append((text, minimal))
        if text == self._text:
            return False
        hunks = line_hunks(self._text, text)
        selections = [(r.a, r.b) for r in self._selections]
        with self.edit():
            self._record("set_text", 0, len(self._text), text)
            self._text = text
        self.set_selections(map_selections(selections, hunks) if minimal else [(0, 0)])
        return True

    def apply_edits(
        self,
        edits: Iterable[tuple[int, int, str]],
        *,
        selections: Sequence[api.Region | tuple[int, int]] | None = None,
    ) -> None:
        """API 1.8: several edits in one group (checked first, applied from the end)."""
        items = list(edits)
        last = 0
        for start, end, text in sorted(items, key=lambda e: (e[0], e[1])):
            if not isinstance(text, str) or not all(type(x) is int for x in (start, end)):
                raise TypeError("an edit is (int, int, str)")
            if start < last or start > end or end > len(self._text):
                raise ValueError("edits must be inside the text and must not overlap")
            last = end
        if selections is not None and not selections:
            raise ValueError("selections must not be empty")
        with self.edit():
            # stable sort: insertions at one position end up in the order given
            for start, end, text in sorted(
                reversed(items), key=lambda e: (e[0], e[1]), reverse=True
            ):
                self._record("replace", start, end, text)
                self._text = self._text[:start] + text + self._text[end:]
        if selections is not None:
            self.set_selections(selections)

    def point_of(self, pos: int) -> api.ViewPoint | None:
        """API 1.7: every position of the text is visible (a 10 x 20 px cell grid)."""
        if not 0 <= pos <= len(self._text):
            return None
        line = self.line_of(pos)
        return api.ViewPoint(
            x=(pos - self.line_region(line).begin) * 10, y=line * 20, line_height=20
        )

    def begin_undo_group(self) -> api.Disposable:
        return api.Disposable()

    def set_caret(
        self, style: api.CaretStyle | None = None, *, overtype: bool | None = None
    ) -> None: ...

    def visible_lines(self) -> tuple[int, int]:
        return (0, self.line_count() - 1)

    def scroll_to_line(self, line: int, *, at: api.ScrollAt = "top") -> None: ...

    def scroll_lines(self, n: int) -> None: ...

    def page_lines(self) -> int:
        return 40

    def shift_line(self, line: int, n: int) -> int:
        return max(0, min(self.line_count() - 1, line + n))

    def highlight(
        self,
        key: str,
        regions: Iterable[api.Region],
        *,
        style: api.HighlightStyle = "box",
        color: str | None = None,
    ) -> None: ...

    def mark_lines(self, key: str, lines: Iterable[int], *, color: str | None = None) -> None: ...

    def annotate(self, key: str, line: int, text: str | None) -> None: ...

    def clear_decorations(self, key: str | None = None) -> None: ...

    # -- API 1.2
    def get_state(self) -> dict[str, Any]:
        return dict(self.state)

    def set_state(self, state: dict[str, Any]) -> None:
        self.state = dict(state)

    # -- API 1.3 (stubs)
    @property
    def window(self) -> api.Window | None:
        return None

    @property
    def project_root(self) -> Path | None:
        return None

    def set_margin_markers(self, key: str, markers: Mapping[int, api.MarginMarker]) -> None: ...

    def clear_margin_markers(self, key: str | None = None) -> None: ...

    def set_region_markers(self, key: str, regions: Sequence[api.RegionMarker]) -> None: ...

    def clear_region_markers(self, key: str | None = None) -> None: ...

    def activate(self, *, focus: bool = True) -> bool:
        return self._alive


class LegacyView(FakeView):
    """A view of an editor before API 1.1: no ``set_text``."""

    set_text = None  # type: ignore[assignment]


class FakeWindow(api.Window):
    def __init__(self, root: Path | None = None) -> None:
        self._root = root
        self.statuses: list[str] = []
        self.errors: list[str] = []
        self._views: list[api.View] = []
        self.open_error: BaseException | None = None  # set: open_file's Pending fails with it
        self.open_calls: list[Path] = []

    @property
    def project_root(self) -> Path | None:
        return self._root

    def active_view(self) -> api.View | None:
        return self._views[-1] if self._views else None

    def views(self) -> list[api.View]:
        return list(self._views)

    def open_file(
        self,
        path: str | Path,
        *,
        line: int | None = None,
        column: int = 0,
        then: Callable[[api.View], None] | None = None,
    ) -> Any:  # the API's Pending[View]; the test windows that implement it return None
        self.open_calls.append(Path(path))
        if self.open_error is None:
            raise NotImplementedError
        pending: FakePending[api.View] = FakePending()
        pending.fail(self.open_error)
        return pending

    def new_file(
        self,
        text: str = "",
        *,
        title: str | None = None,
        syntax: str | None = None,
        state: dict[str, Any] | None = None,
    ) -> api.View:
        view = FakeView(text, syntax=syntax or "plain")
        view.state = dict(state or {})
        self._views.append(view)
        return view

    def status_message(self, text: str, timeout: float = 4.0) -> None:
        self.statuses.append(text)

    def show_error(self, text: str) -> None:
        self.errors.append(text)

    def quick_panel(
        self,
        items: Sequence[api.QuickItem],
        on_select: Callable[[api.QuickItem], None],
        *,
        placeholder: str = "",
        on_cancel: Callable[[], None] | None = None,
    ) -> None:
        raise NotImplementedError

    # -- API 1.2
    def web_dialog(
        self,
        entry: str,
        *,
        title: str,
        size: tuple[int, int] = (640, 480),
        data: Any = None,
    ) -> api.WebDialog:
        raise NotImplementedError

    def groups(self) -> list[api.TabGroup]:
        return []

    def active_group(self) -> int:
        return 0

    def focus_group(self, target: int | api.GroupDirection) -> bool:
        return False

    # -- API 1.3 (stubs)
    def save_file_dialog(
        self,
        *,
        title: str = "Save As",
        default_path: str | Path | None = None,
        filters: Sequence[api.FileFilter] | None = None,
    ) -> api.Pending[Path | None]:
        raise NotImplementedError

    def open_file_dialog(
        self,
        *,
        title: str = "Open",
        default_path: str | Path | None = None,
        filters: Sequence[api.FileFilter] | None = None,
        multiple: bool = False,
    ) -> api.Pending[Path | list[Path] | None]:
        raise NotImplementedError


class FakeLogger(api.Logger):
    def __init__(self) -> None:
        self.lines: list[tuple[str, str]] = []

    def debug(self, message: str) -> None:
        self.lines.append(("debug", message))

    def info(self, message: str) -> None:
        self.lines.append(("info", message))

    def warning(self, message: str) -> None:
        self.lines.append(("warning", message))

    def error(self, message: str) -> None:
        self.lines.append(("error", message))

    def exception(self, message: str) -> None:
        self.lines.append(("exception", message))

    def text(self, level: str | None = None) -> str:
        return "\n".join(m for lv, m in self.lines if level is None or lv == level)


@dataclass
class Registered:
    fn: Callable[..., Any]
    title: str | None
    kind: str
    when: str | None


class FakeCommands(api.Commands):
    """Like the editor: a registration joins the plugin's subscriptions."""

    def __init__(self, subscriptions: api.Subscriptions) -> None:
        self.registered: dict[str, Registered] = {}
        self._subscriptions = subscriptions

    def execute(self, command_id: str, args: dict[str, Any] | None = None) -> bool:
        return False

    def exists(self, command_id: str) -> bool:
        return command_id in self.registered

    def register(
        self,
        command_id: str,
        fn: Callable[..., Any],
        *,
        title: str | None = None,
        kind: api.CommandKind = "window",
        when: str | None = None,
        description: str | None = None,
    ) -> api.Disposable:
        self.registered[command_id] = Registered(fn, title, kind, when)

        def unregister() -> None:
            self.registered.pop(command_id, None)

        return self._subscriptions.add(unregister)


class FakeEvents(api.Events):
    def __init__(self, subscriptions: api.Subscriptions) -> None:
        self.handlers: list[tuple[str, Callable[[api.Event], None]]] = []
        self._subscriptions = subscriptions

    def on(self, name: str, handler: Callable[[api.Event], None]) -> api.Disposable:
        entry = (name, handler)
        self.handlers.append(entry)
        return self._subscriptions.add(lambda: self.handlers.remove(entry))

    def emit(self, event: api.Event) -> None:
        for name, handler in list(self.handlers):
            if name == event.name:
                handler(event)


@dataclass(frozen=True)
class FakeSettingInfo:
    """A stand-in for plugin API 1.6's ``SettingInfo`` (the settings schema of the editor):
    ``type`` one of boolean / integer / number / string / array / object / null, ``scope``
    ``machine`` or ``any``, ``docs`` only for the named-entry maps (``lsp.servers``), keyed by
    the path below the setting, segments joined with ``.`` (a dot inside a segment is written
    backslash-dot, a backslash doubled)."""

    key: str
    default: Any = None
    type: str = "string"
    description: str = ""
    section: str = ""
    scope: str = "any"
    source: str = "core"
    docs: Mapping[str, str] = field(default_factory=dict)


class FakePending[T](api.Pending[T]):
    """A write's ``Pending``: done at once, or when ``resolve`` / ``fail`` is called."""

    def __init__(self) -> None:
        self._done = False
        self._value: Any = None
        self._error: BaseException | None = None
        self._callbacks: list[
            tuple[Callable[[Any], None], Callable[[BaseException], None] | None]
        ] = []

    @property
    def done(self) -> bool:
        return self._done

    def result(self) -> T:
        if not self._done:
            raise RuntimeError("not done")
        if self._error is not None:
            raise self._error
        return self._value

    def resolve(self, value: Any = None) -> None:
        self._done, self._value = True, value
        self._flush()

    def fail(self, error: BaseException) -> None:
        self._done, self._error = True, error
        self._flush()

    def _flush(self) -> None:
        callbacks, self._callbacks = self._callbacks, []
        for fn, on_error in callbacks:
            self._call(fn, on_error)

    def _call(
        self, fn: Callable[[Any], None], on_error: Callable[[BaseException], None] | None
    ) -> None:
        if self._error is None:
            fn(self._value)
        elif on_error is not None:
            on_error(self._error)

    def then(
        self, fn: Callable[[T], None], on_error: Callable[[BaseException], None] | None = None
    ) -> None:
        if self._done:
            self._call(fn, on_error)
        else:
            self._callbacks.append((fn, on_error))

    def future(self) -> Any:
        raise NotImplementedError


class FakeSettingKeyError(ValueError):
    """The final API 1.6 refusal of a key: ``code`` is ``foreign_key``, ``unknown_key`` or
    ``untrusted``."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class FakeSettings(api.Settings):
    """``schema`` (plugin API 1.6) and the writes of ``settings.write_any`` are on only when
    the test passes ``schema`` / ``permissions``; without ``permissions`` ``set`` / ``unset``
    stay stubs (API 1.3: not used by the other plugins' tests)."""

    SCHEMA_TYPES: ClassVar[dict[str, Any]] = {
        "boolean": bool,
        "integer": int,
        "number": (int, float),
        "string": str,
        "array": list,
        "object": dict,
    }

    def __init__(
        self,
        own: dict[str, Any] | None = None,
        project: dict[str, Any] | None = None,
        *,
        schema: Sequence[FakeSettingInfo] | None = None,
        permissions: Iterable[str] | None = None,
    ) -> None:
        self.own: dict[str, Any] = dict(own or {})  # the user layer
        self.project: dict[str, Any] = dict(project or {})  # the project.json layer
        self._schema = list(schema or [])
        self.permissions = None if permissions is None else set(permissions)
        self.project_open = True
        self.trusted = True
        self.manual = False  # hold writes until the test resolves them
        self.pending_writes: list[tuple[FakePending[None], Callable[[], None]]] = []
        self.write_log: list[tuple[str, str, Any, str]] = []  # (op, key, value, scope)
        self.inspected: list[str] = []

    def schema(self) -> list[Any]:  # FakeSettingInfo stands in for api.SettingInfo
        return list(self._schema)

    def get(self, key: str, default: Any = None, *, syntax: str | None = None) -> Any:
        return default

    def get_own(self, key: str, default: Any = None) -> Any:
        return {**self.own, **self.project}.get(key, default)

    def _info(self, key: str) -> FakeSettingInfo | None:
        return next((i for i in self._schema if i.key == key), None)

    # -- API 1.3 / 1.6 writes and inspect (the final contract: errors at once)
    def _check(self, op: str, key: str, value: Any, scope: str) -> FakeSettingInfo | None:
        """``ValueError`` with ``code`` (``foreign_key`` / ``unknown_key`` / ``untrusted``),
        ``TypeError`` for a wrong JSON type. Own keys (``<plugin>.…``) are not modelled."""
        if self.permissions is None:
            raise NotImplementedError
        info = self._info(key)
        if "settings.write_any" not in self.permissions:
            raise FakeSettingKeyError(
                "foreign_key",
                f"{key!r} is not one of this plugin's settings; the permission "
                "settings.write_any lets a plugin use any setting",
            )
        if info is None:
            raise FakeSettingKeyError("unknown_key", f"{key!r} is not a setting of the editor")
        if op == "inspect":
            return info
        if scope not in ("user", "project"):
            raise ValueError(f"bad scope {scope}")
        if scope == "project" and not self.project_open:
            raise ValueError("no project is open")
        if op == "set":
            self._check_type(info, value)
            if scope == "project" and not self.trusted:
                held = self._held_back(info, value)
                if held:
                    raise FakeSettingKeyError(
                        "untrusted",
                        f"{', '.join(held)}: not written to the project - this folder is not "
                        "trusted and the setting chooses a program to run",
                    )
        return info

    @staticmethod
    def _held_back(info: FakeSettingInfo, value: Any) -> list[str]:
        if info.scope != "machine":
            return []
        if info.type == "object" and isinstance(value, dict):
            return sorted(f"{info.key}.{n}.command" for n, v in value.items() if "command" in v)
        return [info.key]

    def _check_type(self, info: FakeSettingInfo, value: Any) -> None:
        if info.default is None:
            return  # a null default takes any JSON value
        want = self.SCHEMA_TYPES.get(info.type)
        if value is None or (
            want is not None
            and (not isinstance(value, want) or (isinstance(value, bool) and want is not bool))
        ):
            raise TypeError(f"{info.key!r} takes a JSON {info.type} like its default")

    def _write(
        self, op: str, key: str, value: Any, scope: str, apply: Callable[[dict[str, Any]], None]
    ) -> api.Pending[None]:
        self._check(op, key, value, scope)
        layer = self.project if scope == "project" else self.own
        pending: FakePending[None] = FakePending()
        self.write_log.append((op, key, value, scope))
        if self.manual:
            self.pending_writes.append((pending, lambda: apply(layer)))
        else:
            apply(layer)
            pending.resolve(None)
        return pending

    def release(self, error: BaseException | None = None) -> None:
        """Finish the oldest held write (``manual``): applied, or failed with ``error``."""
        pending, apply = self.pending_writes.pop(0)
        if error is not None:
            pending.fail(error)
        else:
            apply()
            pending.resolve(None)

    def set(self, key: str, value: Any, *, scope: api.SettingScope = "user") -> api.Pending[None]:
        return self._write("set", key, value, scope, lambda layer: layer.__setitem__(key, value))

    def unset(self, key: str, *, scope: api.SettingScope = "user") -> api.Pending[None]:
        return self._write("unset", key, None, scope, lambda layer: layer.pop(key, None))

    def inspect(self, key: str) -> api.SettingLayers:
        if self.permissions is not None:  # else API 1.3: a plugin reads its own keys freely
            self._check("inspect", key, None, "user")
        self.inspected.append(key)
        merged = {**self.own, **self.project}
        info = self._info(key)
        return api.SettingLayers(
            key=key,
            value=merged.get(key, info.default if info else None),
            default=info.default if info else None,
            user=self.own.get(key),
            project=self.project.get(key),
            has_default=info is not None,
            has_user=key in self.own,
            has_project=key in self.project,
        )


class FakeTask(api.Task):
    def __init__(self) -> None:
        self.cancelled = False
        self._done = False

    def cancel(self) -> None:
        self.cancelled = True

    @property
    def done(self) -> bool:
        return self._done


@dataclass
class _Pending:
    work: Callable[[], Any] | Coroutine[Any, Any, Any]
    on_done: Callable[[Any], None] | None
    on_error: Callable[[BaseException], None] | None
    task: FakeTask


class FakeLsp(api.Lsp):
    """The language servers of a context on API 1.8: none is running."""

    def servers(self, view: api.View) -> list[api.LspServerInfo]:
        return []

    def uri(self, view: api.View, server: str | None = None) -> str:
        raise api.LspError("the file is not open in a language server")

    def request(
        self,
        view: api.View,
        method: str,
        params: Mapping[str, Any] | None = None,
        *,
        server: str | None = None,
        position: int | None = None,
        timeout: float | None = None,
        text_document: bool = True,
    ) -> api.Pending[api.LspResponse]:
        raise api.LspError("no language server is running")


class FakeContext(api.PluginContext):
    """A plugin context on API 1.1. ``run_async`` queues the work; :meth:`drain` runs it
    (``asyncio.run``) and calls the callbacks — like the editor's loop + GUI thread, with
    a point in between where a test can change the buffer. ``on_will_save`` registers in
    ``chain`` (the editor's save run, :class:`SaveChain`)."""

    def __init__(
        self,
        name: str,
        window: FakeWindow | None,
        settings: dict[str, Any] | None = None,
        *,
        chain: SaveChain | None = None,
        project_settings: dict[str, Any] | None = None,
        trusted: bool = True,
        schema: Sequence[FakeSettingInfo] | None = None,
        permissions: Iterable[str] | None = None,
    ) -> None:
        self.trusted = trusted  # what ctx.is_trusted answers (plugin API 1.4)
        self.trust_asked: list[Path | str | None] = []
        self.subscriptions = api.Subscriptions()
        self._name = name
        self._window = window
        self._commands = FakeCommands(self.subscriptions)
        self._events = FakeEvents(self.subscriptions)
        self._settings = FakeSettings(
            settings, project_settings, schema=schema, permissions=permissions
        )
        self._log = FakeLogger()
        self.chain = chain if chain is not None else SaveChain()
        self.chain.contexts.append(self)
        self.pending: list[_Pending] = []
        self.errors: list[BaseException] = []

    @property
    def lsp(self) -> api.Lsp:
        """API 1.8: no language server (``servers`` is empty, a request fails)."""
        return FakeLsp()

    def is_trusted(self, path: Path | str | None = None) -> bool:
        self.trust_asked.append(path)
        return self.trusted

    @property
    def name(self) -> str:
        return self._name

    @property
    def version(self) -> str:
        return "0.2.0"

    @property
    def path(self) -> Path:
        return Path(".")

    @property
    def commands(self) -> FakeCommands:
        return self._commands

    @property
    def events(self) -> FakeEvents:
        return self._events

    @property
    def settings(self) -> FakeSettings:
        return self._settings

    @property
    def log(self) -> FakeLogger:
        return self._log

    @property
    def window(self) -> FakeWindow | None:
        return self._window

    @property
    def environment(self) -> api.Environment:
        return api.Environment()

    def run_async[T](
        self,
        work: Callable[[], T] | Coroutine[Any, Any, T],
        *,
        on_done: Callable[[T], None] | None = None,
        on_error: Callable[[BaseException], None] | None = None,
    ) -> api.Task:
        task = FakeTask()
        self.pending.append(_Pending(work, on_done, on_error, task))
        return task

    def drain(self) -> None:
        pending, self.pending = self.pending, []
        for p in pending:
            work = p.work
            if p.task.cancelled:
                if inspect.iscoroutine(work):
                    work.close()
                continue
            try:
                result = asyncio.run(work) if inspect.iscoroutine(work) else work()  # type: ignore[arg-type]
            except BaseException as e:
                p.task._done = True
                if p.on_error is not None:
                    p.on_error(e)
                else:
                    self.errors.append(e)
                continue
            p.task._done = True
            if p.on_done is not None:
                p.on_done(result)

    def run_command(self, command_id: str, view: api.View) -> None:
        cmd = self._commands.registered[command_id]
        cmd.fn(api.CommandContext(self._window, view, "palette"))

    def on_will_save(
        self,
        participant: api.SaveParticipant,
        *,
        order: int = 100,
        syntaxes: Sequence[str] | None = None,
        languages: Sequence[str] | None = None,
        timeout: float | None = None,
    ) -> api.Disposable:
        chosen = syntaxes if syntaxes is not None else languages
        entry = Participant(
            self._name, participant, order, tuple(chosen) if chosen else None, timeout
        )
        chain = self.chain
        chain.participants.append(entry)
        return self.subscriptions.add(lambda: chain.participants.remove(entry))

    def set_context(
        self, key: str, value: api.ContextValue | None, *, view: api.View | None = None
    ) -> None: ...

    def status_field(
        self,
        name: str,
        *,
        width: int = 150,
        order: int = 100,
        collapse_when_empty: bool = False,
        on_click: Callable[[], None] | None = None,
        menu: Callable[[], Sequence[tuple[str, str]]] | None = None,
    ) -> api.StatusField:
        raise NotImplementedError

    def on_text_input(
        self, handler: api.TextInputHandler, *, when: str | None = None
    ) -> api.Disposable:
        return api.Disposable()

    # -- API 1.2 (not used by these plugins)
    def hover_provider(self, fn: Any, **kwargs: Any) -> api.Disposable:
        raise NotImplementedError

    def definition_provider(self, fn: Any, **kwargs: Any) -> api.Disposable:
        raise NotImplementedError

    def outline_provider(self, fn: Any, **kwargs: Any) -> api.Disposable:  # API 1.9
        raise NotImplementedError

    def project_files(self, root: Any = None) -> Any:  # API 1.9
        raise NotImplementedError

    def web_pane(self, pane_id: str, **kwargs: Any) -> api.WebSurface:
        raise NotImplementedError

    def backend(self, name: str = "main", **kwargs: Any) -> api.Backend:
        raise NotImplementedError

    @property
    def secrets(self) -> api.Secrets:
        raise NotImplementedError

    def preview_provider(self, provider_id: str, **kwargs: Any) -> api.PreviewProvider:
        raise NotImplementedError

    def tab_toolbar(self, toolbar_id: str, **kwargs: Any) -> api.TabToolbar:
        raise NotImplementedError

    # -- API 1.3 (not used by these plugins)
    def completion_provider(self, fn: Any, **kwargs: Any) -> api.Disposable:
        raise NotImplementedError

    def tree_view(self, view_id: str, **kwargs: Any) -> api.TreeView:
        raise NotImplementedError

    def diagnostics(self, name: str) -> api.DiagnosticCollection:
        raise NotImplementedError

    @property
    def storage(self) -> api.Storage:
        raise NotImplementedError

    @property
    def project_storage(self) -> api.Storage | None:
        return None

    def project_storage_for(self, project_root: Path) -> api.Storage:
        raise NotImplementedError

    @property
    def debug(self) -> api.Debug:
        raise NotImplementedError

    @property
    def clipboard(self) -> api.Clipboard:
        raise NotImplementedError

    def watch(self, paths_or_globs: Any, fn: Any, **kwargs: Any) -> api.Disposable:
        raise NotImplementedError


class FakePreviewProvider(api.PreviewProvider):
    """What ``ctx.preview_provider`` returns since API 1.3: records ``show`` / ``hide``."""

    def __init__(self, provider_id: str, **kwargs: Any) -> None:
        super().__init__()
        self._id = provider_id
        self.kwargs = kwargs
        self.shown: list[int] = []  # view ids, per show()
        self.hidden: list[int] = []
        self.layouts: list[Any] = []  # the layout of each show()

    @property
    def id(self) -> str:
        return self._id

    def state(self, view: api.View) -> api.PreviewLayoutState | None:
        return None

    def show(self, view: api.View, *, layout: Any = None) -> bool:
        self.shown.append(view.id)
        self.layouts.append(layout)
        return True

    def hide(self, view: api.View) -> bool:
        self.hidden.append(view.id)
        return True


class LegacyContext(FakeContext):
    """A plugin context of an editor before API 1.1: no ``on_will_save``."""

    on_will_save = None  # type: ignore[assignment]


# -- the editor's save run (ctx.on_will_save, API 1.1) ------------------------------------------
@dataclass
class Participant:
    plugin: str
    fn: Callable[[api.WillSave], Any]
    order: int
    languages: tuple[str, ...] | None
    timeout: float | None


@dataclass
class SaveChain:
    """The editor side of a save: the participants run one after another in ascending
    ``order`` (ties: plugin name), each on the previous one's output; one that raises, times
    out or returns something else than ``str`` / None is skipped. Then ``file_saved`` goes
    to every context."""

    participants: list[Participant] = field(default_factory=list)
    skipped: list[tuple[str, str]] = field(default_factory=list)  # (plugin, why)
    contexts: list[FakeContext] = field(default_factory=list)

    async def run(
        self,
        text: str,
        *,
        path: Path,
        syntax: str = "python",
        reason: api.SaveReason = "manual",
        project_root: Path | None = None,
    ) -> str:
        view = FakeView(text, path=path, syntax=syntax)
        for p in sorted(self.participants, key=lambda p: (p.order, p.plugin)):
            if p.languages is not None and syntax not in p.languages:
                continue
            save = api.WillSave(view, path, text, syntax, reason, project_root)
            try:
                result = p.fn(save)
                if inspect.isawaitable(result):
                    result = await asyncio.wait_for(_await(result), p.timeout)
            except TimeoutError:
                self.skipped.append((p.plugin, "timed out"))
                continue
            except Exception as e:
                self.skipped.append((p.plugin, f"raised {type(e).__name__}: {e}"))
                continue
            if isinstance(result, str):
                text = result
            elif result is not None:
                self.skipped.append((p.plugin, f"returned {type(result).__name__}"))
        return text

    def save(self, text: str, *, path: Path, **kw: Any) -> str:
        """:meth:`run` on a fresh loop, then ``file_saved`` (GUI thread) to every context."""
        out = asyncio.run(self.run(text, path=path, **kw))
        for ctx in self.contexts:
            ctx.events.emit(api.Event("file_saved", None, path))
        return out


async def _await[T](awaitable: Awaitable[T]) -> T:
    return await awaitable
