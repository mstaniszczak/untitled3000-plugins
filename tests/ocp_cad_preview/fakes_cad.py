"""In-memory stand-ins for the editor's API 1.2 parts the CAD preview uses: web surfaces
(the 3D page, the panes) and dialogs, preview providers, web panes, context keys, and a
backend that answers like ``ocp_cad_preview/backend/server.py`` (the protocol in its
docstring) from scripted results — the shim is tested without CadQuery."""

from __future__ import annotations

import asyncio
import concurrent.futures
import json
from collections.abc import Callable, Iterable, Sequence
from pathlib import Path
from typing import Any

from untitled3000 import api

from tests.fakes import FakeContext, FakePreviewProvider, FakeView, FakeWindow

from .cad_data import log, obj, sample_model

PLUGIN_DIR = Path(__file__).resolve().parents[2] / "ocp_cad_preview"


class CadView(FakeView):
    """A view that remembers its decorations, line marks and scrolling."""

    def __init__(self, text: str = "", **kwargs: Any) -> None:
        super().__init__(text, **kwargs)
        self.highlights: dict[str, tuple[list[api.Region], str]] = {}
        self.annotations: dict[str, tuple[int, str | None]] = {}
        self.marks: dict[str, list[int]] = {}
        self.scrolled: list[int] = []
        self.dirty = False

    @property
    def is_dirty(self) -> bool:
        return self.dirty

    def highlight(
        self,
        key: str,
        regions: Iterable[api.Region],
        *,
        style: api.HighlightStyle = "box",
        color: str | None = None,
    ) -> None:
        self.highlights[key] = (list(regions), style)

    def mark_lines(self, key: str, lines: Iterable[int], *, color: str | None = None) -> None:
        self.marks[key] = list(lines)

    def annotate(self, key: str, line: int, text: str | None) -> None:
        self.annotations[key] = (line, text)

    def clear_decorations(self, key: str | None = None) -> None:
        for d in (self.highlights, self.annotations, self.marks):
            if key is None:
                d.clear()
            else:
                d.pop(key, None)

    def scroll_to_line(self, line: int, *, at: api.ScrollAt = "top") -> None:
        self.scrolled.append(line)

    def caret_line(self) -> int:
        return self.line_of(self.selections()[0].b)


class FakeSurface(api.WebSurface):
    def __init__(self, sid: str = "ocp_cad_preview.viewer.1", *, visible: bool = True) -> None:
        self._id = sid
        self.posted: list[Any] = []
        self.handlers: list[Callable[[Any], None]] = []
        self._state: Any = None
        self.shown = visible
        self.fail_post: BaseException | None = None
        self.visibility_handlers: list[Callable[[bool], None]] = []
        self.blob_handlers: list[Callable[[str, bytes], None]] = []

    @property
    def id(self) -> str:
        return self._id

    def post(self, message: Any) -> None:
        if self.fail_post is not None:
            raise self.fail_post
        json.dumps(message)  # JSON only, like the editor
        self.posted.append(message)

    def on_message(self, handler: Callable[[Any], None]) -> api.Disposable:
        self.handlers.append(handler)
        return api.Disposable()

    def send(self, message: Any) -> None:
        """The page posts ``message`` (``u3k.post``)."""
        for h in list(self.handlers):
            h(message)

    @property
    def state(self) -> Any:
        return self._state

    def set_state(self, state: Any) -> None:
        self._state = state

    def reload(self) -> None: ...

    def focus(self) -> None: ...

    @property
    def visible(self) -> bool:
        return self.shown

    def on_visible(self, handler: Callable[[bool], None]) -> api.Disposable:
        self.visibility_handlers.append(handler)
        return api.Disposable()

    def set_visible(self, visible: bool) -> None:
        """The page is shown / hidden (``on_visible``)."""
        if visible != self.shown:
            self.shown = visible
            for h in list(self.visibility_handlers):
                h(visible)

    def on_blob(self, handler: Callable[[str, bytes], None]) -> api.Disposable:
        self.blob_handlers.append(handler)
        return api.Disposable()

    def send_blob(self, name: str, data: bytes) -> None:
        """The page sends a blob (``u3k.postBlob``)."""
        for h in list(self.blob_handlers):
            h(name, data)

    def of(self, kind: str) -> list[dict[str, Any]]:
        return [m for m in self.posted if isinstance(m, dict) and m.get("kind") == kind]

    def last(self, kind: str) -> dict[str, Any]:
        found = self.of(kind)
        assert found, f"no {kind!r} message in {[m.get('kind') for m in self.posted]}"
        return found[-1]


class FakeDialog(FakeSurface, api.WebDialog):
    def __init__(self, entry: str, title: str, data: Any) -> None:
        super().__init__(f"ocp_cad_preview.dialog.{entry}")
        self.entry = entry
        self.title = title
        self.data = data
        self._done = False
        self._result: Any = None
        self._then: list[Callable[[Any], None]] = []
        self._future: concurrent.futures.Future[Any] = concurrent.futures.Future()

    @property
    def done(self) -> bool:
        return self._done

    def result(self) -> Any:
        if not self._done:
            raise RuntimeError("open")
        return self._result

    def then(
        self, fn: Callable[[Any], None], on_error: Callable[[BaseException], None] | None = None
    ) -> None:
        if self._done:
            fn(self._result)
        else:
            self._then.append(fn)

    def close(self, result: Any = None) -> None:
        if self._done:
            return
        self._done, self._result = True, result
        self._future.set_result(result)
        for fn in self._then:
            fn(result)

    def future(self) -> concurrent.futures.Future[Any]:
        return self._future


class ScriptedBackend(api.Backend):
    """Answers each method with the next scripted result (a value, an exception, or a
    callable of the params); ``run`` by default: the sample model, objects ``/plate`` and
    ``/pin`` (show_object lines 5 and 6)."""

    def __init__(self) -> None:
        self.requests: list[tuple[str, Any, float | None]] = []
        self.answers: dict[str, list[Any]] = {}
        self.progress: list[Any] = []  # streamed before a run's result
        self.stopped = 0
        self.cancelled = 0
        self.runs = 0
        self._state: api.BackendState = "stopped"
        self.state_handlers: list[Callable[[api.BackendState], None]] = []
        # local_path: the same machine by default (a test maps WSL / Docker paths)
        self.path_map: Callable[[str], Path | None] = Path

    def answer(self, method: str, *results: Any) -> None:
        self.answers.setdefault(method, []).extend(results)

    def ok_run(self, params: dict[str, Any]) -> dict[str, Any]:
        return {
            "run": self.runs,
            "status": "ok",
            "library": "cadquery",
            "model": sample_model(),
            "objects": [
                obj("/Group/plate", params.get("file"), 5, "#e8b024"),
                obj("/Group/pin", params.get("file"), 6, "#5b9bd5"),
            ],
            "variables": [
                {"name": "plate", "type": "Workplane", "value": "<Workplane>", "cad": True},
                {"name": "n", "type": "int", "value": "3", "cad": False},
            ],
            "error": None,
            "log": [*self.progress_lines(), log("stdout", "done")],
            "duration_ms": 1234,
        }

    def progress_lines(self) -> list[Any]:
        return [p["log"] for p in self.progress if isinstance(p, dict) and "log" in p]

    @property
    def name(self) -> str:
        return "main"

    @property
    def state(self) -> api.BackendState:
        return self._state

    async def request(
        self,
        method: str,
        params: Any = None,
        *,
        timeout: float | None = None,
        on_progress: Callable[[Any], None] | None = None,
    ) -> Any:
        self.requests.append((method, params, timeout))
        self._state = "ready"
        if method == "run":
            self.runs += 1
            if on_progress is not None:
                for p in self.progress:
                    on_progress(p)
        queue = self.answers.get(method)
        if queue:
            answer = queue.pop(0)
            if isinstance(answer, BaseException):
                raise answer
            return answer(params) if callable(answer) else answer
        if method == "run":
            return self.ok_run(params)
        return {}

    def notify(self, method: str, params: Any = None) -> None: ...

    def on_notification(self, method: str, fn: Callable[[Any], None]) -> api.Disposable:
        return api.Disposable()

    def on_state(self, fn: Callable[[api.BackendState], None]) -> api.Disposable:
        self.state_handlers.append(fn)
        return api.Disposable()

    def cancel_all(self) -> None:
        self.cancelled += 1

    def local_path(self, remote: str) -> Path | None:
        return self.path_map(remote)

    def remote_path(self, local: str | Path) -> str | None:
        return str(local)

    async def stop(self) -> None:
        self.stopped += 1
        self._state = "stopped"

    def methods(self) -> list[str]:
        return [m for m, _p, _t in self.requests]

    def params(self, method: str) -> Any:
        return next(p for m, p, _t in reversed(self.requests) if m == method)


class CadWindow(FakeWindow):
    def __init__(self, root: Path | None = None) -> None:
        super().__init__(root)
        self.dialogs: list[FakeDialog] = []
        self.panels: list[tuple[list[api.QuickItem], Callable[[api.QuickItem], None]]] = []
        self.opened: list[tuple[str, int | None]] = []
        self.titles: list[str | None] = []
        self.save_dialogs: list[dict[str, Any]] = []
        self.save_answers: list[Path | None] = []

    def add(self, view: FakeView) -> FakeView:
        self._views.append(view)
        return view

    def activate(self, view: FakeView) -> None:
        self._views.remove(view)
        self._views.append(view)

    def new_file(
        self,
        text: str = "",
        *,
        title: str | None = None,
        syntax: str | None = None,
        state: dict[str, Any] | None = None,
    ) -> api.View:
        view = CadView(text, syntax=syntax or "plain")
        view.state = dict(state or {})
        self.titles.append(title)
        self._views.append(view)
        return view

    def open_file(
        self,
        path: str | Path,
        *,
        line: int | None = None,
        column: int = 0,
        then: Callable[[api.View], None] | None = None,
    ) -> None:
        self.opened.append((str(path), line))

    def web_dialog(
        self,
        entry: str,
        *,
        title: str,
        size: tuple[int, int] = (640, 480),
        data: Any = None,
    ) -> api.WebDialog:
        d = FakeDialog(entry, title, data)
        self.dialogs.append(d)
        return d

    def quick_panel(
        self,
        items: Sequence[api.QuickItem],
        on_select: Callable[[api.QuickItem], None],
        *,
        placeholder: str = "",
        on_cancel: Callable[[], None] | None = None,
    ) -> None:
        self.panels.append((list(items), on_select))

    def pick(self, text: str) -> None:
        items, fn = self.panels[-1]
        fn(next(i for i in items if i.text == text))

    def save_file_dialog(
        self,
        *,
        title: str = "Save As",
        default_path: str | Path | None = None,
        filters: Sequence[api.FileFilter] | None = None,
    ) -> api.Pending[Path | None]:
        """Answers with the next of ``save_answers`` (None: cancelled); without one the
        dialog stays open (``save_dialogs[-1]["pending"].resolve(…)``)."""
        pending: FakePending[Path | None] = FakePending()
        self.save_dialogs.append(
            {
                "title": title,
                "default_path": default_path,
                "filters": list(filters or []),
                "pending": pending,
            }
        )
        if self.save_answers:
            pending.resolve(self.save_answers.pop(0))
        return pending


# -- API 1.3 -----------------------------------------------------------------------------------
class FakePending[T](api.Pending[T]):
    """A result that arrives when the test says so (or at once: ``FakePending.of``)."""

    def __init__(self) -> None:
        self._future: concurrent.futures.Future[T] = concurrent.futures.Future()
        self._then: list[tuple[Callable[[T], None], Callable[[BaseException], None] | None]] = []

    @classmethod
    def of(cls, value: T) -> FakePending[T]:
        p = cls()
        p.resolve(value)
        return p

    @classmethod
    def failing(cls, error: BaseException) -> FakePending[T]:
        p: FakePending[T] = cls()
        p.fail(error)
        return p

    @property
    def done(self) -> bool:
        return self._future.done()

    def result(self) -> T:
        if not self._future.done():
            raise RuntimeError("not there yet")
        return self._future.result()

    def then(
        self, fn: Callable[[T], None], on_error: Callable[[BaseException], None] | None = None
    ) -> None:
        if self._future.done():
            self._call(fn, on_error)
        else:
            self._then.append((fn, on_error))

    def _call(self, fn: Callable[[T], None], on_error: Callable[[BaseException], None] | None):
        error = self._future.exception()
        if error is None:
            fn(self._future.result())
        elif on_error is not None:
            on_error(error)

    def future(self) -> concurrent.futures.Future[T]:
        return self._future

    def resolve(self, value: T) -> None:
        self._future.set_result(value)
        for fn, on_error in self._then:
            self._call(fn, on_error)

    def fail(self, error: BaseException) -> None:
        self._future.set_exception(error)
        for fn, on_error in self._then:
            self._call(fn, on_error)


class FakeStorage(api.Storage):
    def __init__(self) -> None:
        self.data: dict[str, Any] = {}

    def get(self, key: str, default: Any = None) -> Any:
        return json.loads(json.dumps(self.data[key])) if key in self.data else default

    def set(self, key: str, value: Any) -> None:
        self.data[key] = json.loads(json.dumps(value))

    def delete(self, key: str) -> bool:
        return self.data.pop(key, None) is not None

    def keys(self) -> list[str]:
        return list(self.data)


class FakeDiagnostics(api.DiagnosticCollection):
    """``items[target]``: a view's id or a path (str) → its diagnostics."""

    def __init__(self, name: str) -> None:
        self._name = name
        self.items: dict[int | str, list[api.Diagnostic]] = {}

    @property
    def name(self) -> str:
        return self._name

    @staticmethod
    def key(target: api.View | Path | str) -> int | str:
        if isinstance(target, api.View):
            return target.id
        path = Path(target)
        if not path.is_absolute():
            raise ValueError(f"a relative path: {target}")
        return str(path)

    def set(self, target: api.View | Path | str, items: Sequence[api.Diagnostic]) -> None:
        for d in items:
            if (d.region is None) == (d.line is None) or (d.line is not None and d.line < 0):
                raise ValueError("a region or a line (>= 0)")
        if items:
            self.items[self.key(target)] = list(items)
        else:
            self.items.pop(self.key(target), None)

    def clear(self, target: api.View | Path | str | None = None) -> None:
        if target is None:
            self.items.clear()
        else:
            self.items.pop(self.key(target), None)

    def dispose(self) -> None:
        self.items.clear()


class FakeWatch(api.Disposable):
    def __init__(self, paths: list[Path], fn: Callable[[Sequence[api.FileEvent]], None], kw: dict):
        super().__init__(lambda: None)  # disposed: after dispose()
        self.paths = paths
        self.fn = fn
        self.kwargs = kw

    def fire(self, *changes: tuple[Path, api.FileEventKind]) -> None:
        """Another program changed these files (one debounced batch)."""
        self.fn([api.FileEvent(path, kind) for path, kind in changes])


class FakeDebugSession(api.DebugSession):
    """A session whose answers the test scripts: ``answers`` maps an expression's start
    (``"__u3k_cad__.snapshot"``) to a value or a callable of the expression; ``locals``
    are the variables of the first scope."""

    def __init__(self, config: dict[str, Any], started_by: str | None = "ocp_cad_preview"):
        self._config = config
        self._state: api.DebugSessionState = "running"
        self._started_by = started_by
        self.answers: dict[str, Any] = {}
        self.locals: list[api.Variable] = []
        self.evaluated: list[tuple[str, int | None, str]] = []
        self.stopped_handlers: list[Callable[[api.StoppedEvent], None]] = []
        self.continued_handlers: list[Callable[[], None]] = []
        self.ended_handlers: list[Callable[[], None]] = []
        self._last: api.StoppedEvent | None = None
        self._exit: int | None = None
        self.stop_calls = 0

    @property
    def id(self) -> str:
        return "1"

    @property
    def name(self) -> str:
        return str(self._config.get("name") or "debug")

    @property
    def config(self) -> dict[str, Any]:
        return dict(self._config)

    @property
    def started_by(self) -> str | None:
        return self._started_by

    @property
    def project_root(self) -> Path | None:
        return None

    @property
    def state(self) -> api.DebugSessionState:
        return self._state

    @property
    def exit_code(self) -> int | None:
        return self._exit

    @property
    def last_stop(self) -> api.StoppedEvent | None:
        return self._last

    def on_stopped(self, fn: Callable[[api.StoppedEvent], None]) -> api.Disposable:
        self.stopped_handlers.append(fn)
        if self._state == "stopped" and self._last is not None:
            fn(self._last)
        return api.Disposable()

    def on_continued(self, fn: Callable[[], None]) -> api.Disposable:
        self.continued_handlers.append(fn)
        return api.Disposable()

    def on_ended(self, fn: Callable[[], None]) -> api.Disposable:
        self.ended_handlers.append(fn)
        return api.Disposable()

    def stack_trace(self, thread_id: int | None = None) -> api.Pending[list[api.StackFrame]]:
        return FakePending.of(list(self._last.frames) if self._last else [])

    def evaluate(
        self, expression: str, *, frame_id: int | None = None, context: api.EvalContext = "repl"
    ) -> api.Pending[api.EvalResult]:
        self.evaluated.append((expression, frame_id, context))
        if self._state != "stopped":
            return FakePending.failing(api.DebugError("the program is running"))
        for start, answer in self.answers.items():
            if expression.startswith(start):
                value = answer(expression) if callable(answer) else answer
                if isinstance(value, BaseException):
                    return FakePending.failing(value)
                return FakePending.of(
                    api.EvalResult(repr(value) if isinstance(value, str) else str(value))
                )
        return FakePending.failing(api.DebugError(f"name {expression!r} is not defined"))

    def scopes(self, frame_id: int | None = None) -> api.Pending[list[api.Scope]]:
        return FakePending.of([api.Scope("Locals", 1000), api.Scope("Globals", 1001)])

    def variables(self, reference: int) -> api.Pending[list[api.Variable]]:
        return FakePending.of(list(self.locals) if reference == 1000 else [])

    def stop(self) -> None:
        self.stop_calls += 1
        self.end(None)

    # -- the test drives it
    def stop_at(self, path: Path, line: int, reason: str = "breakpoint") -> api.StoppedEvent:
        frame = api.StackFrame(7, "<module>", path, line)
        stop = api.StoppedEvent(reason, 1, 7, [frame])
        self._state, self._last = "stopped", stop
        for fn in list(self.stopped_handlers):
            fn(stop)
        return stop

    def go_on(self) -> None:
        self._state = "running"
        for fn in list(self.continued_handlers):
            fn()

    def end(self, exit_code: int | None = 0) -> None:
        self._state, self._exit = "ended", exit_code
        for fn in list(self.ended_handlers):
            fn()


class FakeDebug(api.Debug):
    def __init__(self) -> None:
        self.started: list[tuple[dict[str, Any], dict[str, Any]]] = []
        self.session: FakeDebugSession | None = None
        self.fail: BaseException | None = None  # the next start fails (api.DebugError …)
        self.pending: FakePending[api.DebugSession] | None = None

    @property
    def sessions(self) -> list[api.DebugSession]:
        s = self.session
        return [s] if s is not None and s.state != "ended" else []

    def start(
        self,
        config: Any,
        *,
        name: str | None = None,
        project_root: str | Path | None = None,
        python_path: Sequence[str | Path] | None = None,
    ) -> api.Pending[api.DebugSession]:
        if not isinstance(config, dict):
            raise TypeError("a configuration is a mapping")
        json.dumps(config)
        self.started.append((config, {"name": name, "python_path": list(python_path or [])}))
        if self.fail is not None:
            error, self.fail = self.fail, None
            return FakePending.failing(error)
        self.session = FakeDebugSession({**config, "name": name or config.get("name")})
        self.pending = FakePending.of(self.session)
        return self.pending

    def on_session_started(self, fn: Callable[[api.DebugSession], None]) -> api.Disposable:
        return api.Disposable()

    def on_session_ended(self, fn: Callable[[api.DebugSession], None]) -> api.Disposable:
        return api.Disposable()


class CadContext(FakeContext):
    """A plugin context with the API 1.2 parts of the CAD preview."""

    def __init__(self, window: CadWindow, settings: dict[str, Any] | None = None) -> None:
        super().__init__("ocp_cad_preview", window, settings)
        self.fake_backend = ScriptedBackend()
        self.backend_args: list[tuple[str, dict[str, Any]]] = []
        self.providers: dict[str, dict[str, Any]] = {}
        self.panes: dict[str, FakeSurface] = {}
        self.pane_args: dict[str, dict[str, Any]] = {}
        self.context: dict[tuple[str, int | None], Any] = {}
        self.executed: list[tuple[str, dict[str, Any] | None]] = []
        self._storage = FakeStorage()
        self._project_storage = FakeStorage()
        self.collections: dict[str, FakeDiagnostics] = {}
        self._debug = FakeDebug()
        self.watches: list[FakeWatch] = []

        def execute(command_id: str, args: dict[str, Any] | None = None) -> bool:
            self.executed.append((command_id, args))
            if command_id == "plugins.toggle_pane" and args:  # the pane shows / hides
                pane = self.panes.get(str(args.get("pane", "")).rsplit(".", 1)[-1])
                if pane is not None:
                    pane.set_visible(not pane.visible)
            return True

        self._commands.execute = execute  # type: ignore[method-assign]

    def backend(self, name: str = "main", **kwargs: Any) -> api.Backend:
        self.backend_args.append((name, kwargs))
        return self.fake_backend

    @property
    def path(self) -> Path:
        return PLUGIN_DIR

    @property
    def storage(self) -> FakeStorage:
        return self._storage

    @property
    def project_storage(self) -> FakeStorage | None:
        return self._project_storage

    def project_storage_for(self, project_root: Path) -> api.Storage:
        return self._project_storage

    def diagnostics(self, name: str) -> FakeDiagnostics:
        return self.collections.setdefault(name, FakeDiagnostics(name))

    @property
    def debug(self) -> FakeDebug:
        return self._debug

    def watch(
        self,
        paths_or_globs: str | Path | Sequence[str | Path],
        fn: Callable[[Sequence[api.FileEvent]], None],
        **kwargs: Any,
    ) -> api.Disposable:
        items = [paths_or_globs] if isinstance(paths_or_globs, str | Path) else paths_or_globs
        w = FakeWatch([Path(p) for p in items], fn, kwargs)
        self.watches.append(w)
        return w

    def live_watches(self) -> list[FakeWatch]:
        return [w for w in self.watches if not w.disposed]

    def preview_provider(self, provider_id: str, **kwargs: Any) -> api.PreviewProvider:
        self.providers[provider_id] = kwargs
        return FakePreviewProvider(provider_id, **kwargs)

    def web_pane(self, pane_id: str, **kwargs: Any) -> api.WebSurface:
        self.pane_args[pane_id] = kwargs
        surface = self.panes.setdefault(
            pane_id, FakeSurface(f"ocp_cad_preview.{pane_id}", visible=False)
        )
        return surface

    def set_context(
        self, key: str, value: api.ContextValue | None, *, view: api.View | None = None
    ) -> None:
        self.context[(key, view.id if view is not None else None)] = value

    def run_all(self, limit: int = 50) -> None:
        """Run queued work until nothing is left (callbacks may queue more)."""
        for _ in range(limit):
            if not self.pending:
                return
            self.drain()
        raise AssertionError("work keeps coming")

    def discard(self) -> None:
        for p in self.pending:
            close = getattr(p.work, "close", None)
            if close is not None:
                close()
        self.pending.clear()

    def run_cmd(self, command_id: str, view: api.View | None = None, **args: Any) -> None:
        cmd = self._commands.registered[command_id]
        cmd.fn(api.CommandContext(self.window, view, "palette"), **args)

    def is_trusted(self, path: Any = None) -> bool:  # editor 0.6.0: trusted unless a test says no
        return True

    def open_preview(self, view: api.View) -> FakeSurface:
        """The tab shows its 3D preview: the factory runs, the page says hello."""
        surface = FakeSurface(f"ocp_cad_preview.viewer.{view.id}")
        session = self.providers["viewer"]["factory"](view, surface)
        session.shown()
        surface.send({"kind": "hello", "webgl2": True, "version": "5.2.1"})
        return surface


async def done(value: Any = None) -> Any:
    await asyncio.sleep(0)
    return value
