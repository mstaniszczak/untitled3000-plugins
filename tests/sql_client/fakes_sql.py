"""In-memory stand-ins for the editor's API 1.2 parts the SQL client uses: secrets, web
surfaces and dialogs, the tab toolbar, preview providers, and a backend that runs the real
backend handlers in this process (``Handlers`` with the ``FakeServer`` of ``conftest``)."""

from __future__ import annotations

import asyncio
import concurrent.futures
import inspect
import json
import os
from collections.abc import Callable, Iterable, Sequence
from pathlib import Path
from typing import Any

from untitled3000 import api
from untitled3000.api.backend import BACKEND_STOPPED

from sql_client.backend.server import Handlers, setup
from tests.fakes import FakeContext, FakeSettings, FakeView, FakeWindow

from .conftest import FakeServer, RpcError


class SqlView(FakeView):
    """A view that remembers its decorations."""

    def __init__(self, text: str = "", **kwargs: Any) -> None:
        super().__init__(text, **kwargs)
        self.highlights: dict[str, tuple[list[api.Region], str]] = {}
        self.annotations: dict[str, tuple[int, str | None]] = {}
        self.activated: list[bool] = []  # View.activate(focus=…) calls
        self.window_of: SqlWindow | None = None

    def activate(self, *, focus: bool = True) -> bool:
        """Like the editor: the tab becomes the active one of its window."""
        if not self.is_alive:
            return False
        self.activated.append(focus)
        w = self.window_of
        if w is not None and self in w._views:
            w._views.remove(self)
            w._views.append(self)
        return True

    def highlight(
        self,
        key: str,
        regions: Iterable[api.Region],
        *,
        style: api.HighlightStyle = "box",
        color: str | None = None,
    ) -> None:
        self.highlights[key] = (list(regions), style)

    def annotate(self, key: str, line: int, text: str | None) -> None:
        self.annotations[key] = (line, text)

    def clear_decorations(self, key: str | None = None) -> None:
        for d in (self.highlights, self.annotations):
            if key is None:
                d.clear()
            else:
                d.pop(key, None)


class FakeSecrets(api.Secrets):
    def __init__(self) -> None:
        self.values: dict[str, str] = {}
        self.answers: list[str | None] = []  # what the next prompts return
        self.prompts: list[tuple[str, str, str]] = []

    @property
    def available(self) -> bool:
        return True

    async def get(self, key: str) -> str | None:
        return self.values.get(key)

    async def set(self, key: str, value: str) -> None:
        self.values[key] = value

    async def delete(self, key: str) -> bool:
        return self.values.pop(key, None) is not None

    async def prompt(
        self, key: str, title: str, *, message: str = "", remember: bool = True
    ) -> str | None:
        self.prompts.append((key, title, message))
        answer = self.answers.pop(0) if self.answers else None
        if answer is not None and remember:
            self.values[key] = answer
        return answer


class FakeSurface(api.WebSurface):
    def __init__(self, sid: str = "sql_client.results.1") -> None:
        self._id = sid
        self.posted: list[Any] = []
        self.handlers: list[Callable[[Any], None]] = []
        self._state: Any = None
        self.shown = True

    @property
    def id(self) -> str:
        return self._id

    def post(self, message: Any) -> None:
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

    def on_blob(self, handler: Callable[[str, bytes], None]) -> api.Disposable:
        return api.Disposable()

    def on_visible(self, handler: Callable[[bool], None]) -> api.Disposable:
        return api.Disposable()

    def kinds(self) -> list[str]:
        return [str(m.get("kind")) for m in self.posted if isinstance(m, dict)]

    def of(self, kind: str) -> list[dict[str, Any]]:
        return [m for m in self.posted if isinstance(m, dict) and m.get("kind") == kind]


class FakeDialog(FakeSurface, api.WebDialog):
    def __init__(self, entry: str, title: str, data: Any) -> None:
        super().__init__(f"sql_client.dialog.{entry}")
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


class FakeToolbar(api.TabToolbar):
    def __init__(self, items: Sequence[api.ToolbarItem]) -> None:
        self.items = list(items)
        self.values: dict[tuple[int, str], Any] = {}
        self.updates = 0

    @property
    def id(self) -> str:
        return "sql_client.sql"

    def update(self, view: api.View | None = None) -> None:
        self.updates += 1

    def set_value(self, view: api.View, item_id: str, value: Any) -> None:
        if item_id not in {i.id for i in self.items}:
            raise ValueError(item_id)
        self.values[(view.id, item_id)] = value

    def dispose(self) -> None: ...

    def item(self, item_id: str) -> Any:
        return next(i for i in self.items if i.id == item_id)


class FakePreviewProvider(api.PreviewProvider):
    """The layout of an ``always`` / ``toggle`` preview per tab (API 1.3): expanded until
    hidden; ``show`` / ``hide`` tell the tab's session (``layout_changed``)."""

    def __init__(self, pid: str, mode: api.PreviewMode) -> None:
        self._id = pid
        self.mode: api.PreviewMode = mode
        self.collapsed: dict[int, bool] = {}
        self.sessions: dict[int, Any] = {}
        self.calls: list[tuple[str, int]] = []
        self.foreign: set[int] = set()  # tabs that show another provider's preview

    @property
    def id(self) -> str:
        return self._id

    def state(self, view: api.View) -> api.PreviewLayoutState | None:
        if view.id in self.foreign:
            return None
        collapsed = self.collapsed.get(view.id, False)
        return api.PreviewLayoutState(
            provider=self._id,
            mode=self.mode,
            layout="split",
            shown="preview",
            collapsed=collapsed,
            editor_visible=True,
            preview_visible=not collapsed,
        )

    def _set(self, view: api.View, collapsed: bool, call: str) -> bool:
        if view.id in self.foreign:
            return False
        self.calls.append((call, view.id))
        changed = self.collapsed.get(view.id, False) != collapsed
        self.collapsed[view.id] = collapsed
        session = self.sessions.get(view.id)
        if changed and session is not None:
            (session.hidden if collapsed else session.shown)()
            state = self.state(view)
            assert state is not None
            session.layout_changed(state)
        return True

    def show(self, view: api.View, *, layout: api.PreviewLayout | None = None) -> bool:
        return self._set(view, False, "show")

    def hide(self, view: api.View) -> bool:
        return self._set(view, True, "hide")


class DonePending[T](api.Pending[T]):
    """A :class:`api.Pending` that is already there."""

    def __init__(self, value: T) -> None:
        self.value = value

    @property
    def done(self) -> bool:
        return True

    def result(self) -> T:
        return self.value

    def then(
        self, fn: Callable[[T], None], on_error: Callable[[BaseException], None] | None = None
    ) -> None:
        fn(self.value)

    def future(self) -> concurrent.futures.Future[T]:
        f: concurrent.futures.Future[T] = concurrent.futures.Future()
        f.set_result(self.value)
        return f


class FailedPending[T](api.Pending[T]):
    """A :class:`api.Pending` that failed."""

    def __init__(self, error: BaseException) -> None:
        self.error = error

    @property
    def done(self) -> bool:
        return True

    def result(self) -> T:
        raise self.error

    def then(
        self, fn: Callable[[T], None], on_error: Callable[[BaseException], None] | None = None
    ) -> None:
        if on_error is not None:
            on_error(self.error)

    def future(self) -> concurrent.futures.Future[T]:
        f: concurrent.futures.Future[T] = concurrent.futures.Future()
        f.set_exception(self.error)
        return f


def user_settings_path() -> Path:
    """The user settings file of the tests (``<U3K_HOME>/config/settings.jsonc``)."""
    return Path(os.environ["U3K_HOME"]) / "config" / "settings.jsonc"


def project_settings_path(root: Path) -> Path:
    return root / ".untitled" / "project.json"


def _load(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


class SqlSettings(FakeSettings):
    """API 1.3 settings of the plugin's own keys: ``inspect`` reads the user settings
    file (``U3K_HOME``) and the window's project file, ``set`` / ``unset`` write them — as
    plain JSON: keeping comments is the editor's part. Every write is recorded;
    ``fail_with`` makes the next ones fail."""

    def __init__(self, own: dict[str, Any] | None, window: FakeWindow) -> None:
        super().__init__(own)
        self.window = window
        self.writes: list[tuple[str, str, Any]] = []  # (scope, key, value | None = unset)
        self.fail_with: BaseException | None = None

    def _target(self, key: str, scope: str) -> tuple[Path, list[str]]:
        if "." in key and not key.startswith("sql_client."):
            raise ValueError(f"{key!r} is not this plugin's setting")
        if scope == "project":
            root = self.window.project_root
            if root is None:
                raise ValueError("no project")
            return project_settings_path(root), ["settings", "sql_client"]
        return user_settings_path(), ["sql_client"]

    def inspect(self, key: str) -> api.SettingLayers:
        short = key.removeprefix("sql_client.")
        values: dict[str, tuple[bool, Any]] = {}
        for scope in ("user", "project"):
            if (scope == "project" and self.window.project_root is None) or (
                scope == "user" and "U3K_HOME" not in os.environ
            ):
                values[scope] = (False, None)
                continue
            path, prefix = self._target(short, scope)
            node: Any = _load(path)
            for k in prefix:
                node = node.get(k) if isinstance(node, dict) else None
            has = isinstance(node, dict) and short in node
            values[scope] = (has, node[short] if has else None)
        (has_user, user), (has_project, project) = values["user"], values["project"]
        top = project if has_project else user if has_user else []
        return api.SettingLayers(
            f"sql_client.{short}",
            value=top,
            default=[],
            user=user,
            project=project,
            has_default=True,
            has_user=has_user,
            has_project=has_project,
        )

    def _change(
        self, key: str, value: Any, scope: str, *, remove: bool = False
    ) -> api.Pending[None]:
        path, prefix = self._target(key, scope)
        short = key.removeprefix("sql_client.")
        self.writes.append((scope, short, None if remove else value))
        if self.fail_with is not None:
            return FailedPending(self.fail_with)
        data = _load(path)
        node = data
        for k in prefix:
            node = node.setdefault(k, {})
        if remove:
            node.pop(short, None)
        else:
            node[short] = value
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, indent=2), encoding="utf-8", newline="\n")
        return DonePending(None)

    def set(self, key: str, value: Any, *, scope: api.SettingScope = "user") -> api.Pending[None]:
        return self._change(key, value, scope)

    def unset(self, key: str, *, scope: api.SettingScope = "user") -> api.Pending[None]:
        return self._change(key, None, scope, remove=True)


class FakeDiagnostics(api.DiagnosticCollection):
    def __init__(self, name: str) -> None:
        self._name = name
        # a view by its id, a file by its absolute path (str); [] clears, like the editor
        self.items: dict[int | str, list[api.Diagnostic]] = {}

    @property
    def name(self) -> str:
        return self._name

    @staticmethod
    def _key(target: api.View | Path | str) -> int | str:
        if isinstance(target, api.View):
            return target.id
        assert Path(target).is_absolute(), target
        return str(target)

    def set(self, target: api.View | Path | str, items: Sequence[api.Diagnostic]) -> None:
        if items:
            self.items[self._key(target)] = list(items)
        else:
            self.items.pop(self._key(target), None)

    def clear(self, target: api.View | Path | str | None = None) -> None:
        if target is None:
            self.items.clear()
        else:
            self.items.pop(self._key(target), None)

    def dispose(self) -> None:
        self.items.clear()


class FakeClipboard(api.Clipboard):
    def __init__(self) -> None:
        self.text: str | None = None
        self.fail_with: OSError | None = None

    def set_text(self, text: str) -> None:
        if self.fail_with is not None:
            raise self.fail_with
        self.text = text

    def get_text(self) -> str | None:
        return self.text


class FakeTreeView(api.TreeView):
    """A tree view: the provider, the refreshes asked for, a selection and the message."""

    def __init__(self, view_id: str, provider: api.TreeDataProvider, **kwargs: Any) -> None:
        self._id = f"sql_client.{view_id}"
        self.provider = provider
        self.kwargs = kwargs
        self.refreshed: list[str | None] = []
        self.selected: api.TreeItem | None = None
        self.message: str | None = None
        self._title = "Databases"

    @property
    def id(self) -> str:
        return self._id

    @property
    def title(self) -> str:
        return self._title

    @title.setter
    def title(self, value: str) -> None:
        self._title = value

    def refresh(self, item: api.TreeItem | str | None = None) -> api.Pending[None]:
        self.refreshed.append(item.id if isinstance(item, api.TreeItem) else item)
        return DonePending(None)

    def reveal(
        self, item: api.TreeItem | str | Sequence[str], *, select: bool = True, expand: bool = True
    ) -> api.Pending[api.TreeItem | None]:
        return DonePending(None)

    @property
    def selection(self) -> api.TreeItem | None:
        return self.selected

    def set_message(self, text: str | None) -> None:
        self.message = text

    def focus(self) -> None: ...

    @property
    def visible(self) -> bool:
        return True

    def on_visible(self, handler: Callable[[bool], None]) -> api.Disposable:
        return api.Disposable()

    def dispose(self) -> None: ...

    def children(self, parent: api.TreeItem | None = None) -> list[api.TreeItem]:
        """The provider's answer (a coroutine is run to its end)."""
        out = self.provider.children(parent)
        if inspect.isawaitable(out):
            out = asyncio.run(_wait(out))
        return list(out)

    def find(self, *labels: str) -> api.TreeItem:
        """The item at the path of ``labels`` from the top (each level asked for)."""
        item: api.TreeItem | None = None
        for label in labels:
            item = next(i for i in self.children(item) if i.label == label)
        assert item is not None
        return item


async def _wait(aw: Any) -> Any:
    return await aw


class FakeBackend(api.Backend):
    """The real handlers, in this process (requests run one at a time)."""

    def __init__(self) -> None:
        self.server = FakeServer()
        self.handlers: Handlers = setup(self.server)
        self.requests: list[tuple[str, Any]] = []
        self.stopped = 0
        self._state: api.BackendState = "stopped"
        self.state_handlers: list[Callable[[api.BackendState], None]] = []
        self.fail_with: dict[str, list[BaseException]] = {}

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
        self.requests.append((method, params))
        failures = self.fail_with.get(method)
        if failures:
            raise failures.pop(0)
        self.server.on_progress = on_progress
        try:
            return self.server.call(method, params)
        except RpcError as e:
            raise api.BackendError(e.code, e.message, e.data) from None
        finally:
            self.server.on_progress = None

    def notify(self, method: str, params: Any = None) -> None: ...

    def on_notification(self, method: str, fn: Callable[[Any], None]) -> api.Disposable:
        return api.Disposable()

    def on_state(self, fn: Callable[[api.BackendState], None]) -> api.Disposable:
        self.state_handlers.append(fn)
        return api.Disposable()

    def cancel_all(self) -> None: ...

    async def stop(self) -> None:
        self.stopped += 1
        self.handlers.sessions.close_all()
        for fn in self.state_handlers:
            fn("stopped")

    def local_path(self, remote: str) -> Path | None:
        return Path(remote)

    def remote_path(self, local: Path | str) -> str | None:
        return str(local)

    def methods(self) -> list[str]:
        return [m for m, _ in self.requests]


def stopped_error() -> api.BackendError:
    return api.BackendError(BACKEND_STOPPED, "stopped")


class SqlWindow(FakeWindow):
    def __init__(self, root: Path | None = None) -> None:
        super().__init__(root)
        self.dialogs: list[FakeDialog] = []
        self.panels: list[tuple[list[api.QuickItem], Callable[[api.QuickItem], None]]] = []
        self.save_dialogs: list[dict[str, Any]] = []
        self.save_answer: Path | None = None

    def new_file(
        self,
        text: str = "",
        *,
        title: str | None = None,
        syntax: str | None = None,
        state: dict[str, Any] | None = None,
    ) -> api.View:
        view = SqlView(text, syntax=syntax or "plain")
        view.window_of = self
        view.state = dict(state or {})
        self.titles = [*getattr(self, "titles", []), title]
        self._views.append(view)
        return view

    def add(self, view: FakeView) -> FakeView:
        self._views.append(view)
        if isinstance(view, SqlView):
            view.window_of = self
        return view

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

    def save_file_dialog(
        self,
        *,
        title: str = "Save As",
        default_path: str | Path | None = None,
        filters: Sequence[api.FileFilter] | None = None,
    ) -> api.Pending[Path | None]:
        """The user picks ``save_answer`` (None: cancelled)."""
        self.save_dialogs.append({"title": title, "default_path": default_path, "filters": filters})
        return DonePending(self.save_answer)

    def pick(self, text: str) -> None:
        items, fn = self.panels[-1]
        fn(next(i for i in items if i.text == text))


class SqlContext(FakeContext):
    """A plugin context with the API 1.2 parts of the SQL client."""

    def __init__(self, window: SqlWindow, settings: dict[str, Any] | None = None) -> None:
        super().__init__("sql_client", window, settings)
        self._settings = SqlSettings(settings, window)
        self._secrets = FakeSecrets()
        self._clipboard = FakeClipboard()
        self.fake_backend = FakeBackend()
        self.providers: dict[str, dict[str, Any]] = {}
        self.preview_providers: dict[str, FakePreviewProvider] = {}
        self.toolbar: FakeToolbar | None = None
        self.hovers: list[Callable[..., Any]] = []
        self.completions: list[tuple[Callable[..., Any], dict[str, Any]]] = []
        self.trees: dict[str, FakeTreeView] = {}
        self.problems: dict[str, FakeDiagnostics] = {}
        self.context: dict[tuple[str, int | None], Any] = {}
        self.executed: list[str] = []

        def execute(command_id: str, args: dict[str, Any] | None = None) -> bool:
            self.executed.append(command_id)
            return True

        self._commands.execute = execute  # type: ignore[method-assign]

    def backend(self, name: str = "main", **kwargs: Any) -> api.Backend:
        return self.fake_backend

    @property
    def secrets(self) -> FakeSecrets:
        return self._secrets

    @property
    def clipboard(self) -> FakeClipboard:
        return self._clipboard

    @property
    def settings(self) -> SqlSettings:
        assert isinstance(self._settings, SqlSettings)
        return self._settings

    def preview_provider(self, provider_id: str, **kwargs: Any) -> api.PreviewProvider:
        self.providers[provider_id] = kwargs
        provider = FakePreviewProvider(f"sql_client.{provider_id}", kwargs.get("mode", "toggle"))
        self.preview_providers[provider_id] = provider
        return provider

    def tab_toolbar(self, toolbar_id: str, **kwargs: Any) -> api.TabToolbar:
        self.toolbar = FakeToolbar(kwargs["items"])
        self.toolbar_args = kwargs
        return self.toolbar

    def hover_provider(self, fn: Any, **kwargs: Any) -> api.Disposable:
        self.hovers.append(fn)
        return api.Disposable()

    def diagnostics(self, name: str) -> FakeDiagnostics:
        return self.problems.setdefault(name, FakeDiagnostics(name))

    def tree_view(self, view_id: str, **kwargs: Any) -> api.TreeView:
        self.trees[view_id] = FakeTreeView(view_id, **kwargs)
        return self.trees[view_id]

    def completion_provider(self, fn: Any, **kwargs: Any) -> api.Disposable:
        self.completions.append((fn, kwargs))
        return api.Disposable()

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
        """Drop the queued work (closing coroutines that will never run)."""
        for p in self.pending:
            close = getattr(p.work, "close", None)
            if close is not None:
                close()
        self.pending.clear()
        self.fake_backend.handlers.sessions.close_all()

    def run_cmd(self, command_id: str, view: api.View | None = None, **args: Any) -> None:
        cmd = self._commands.registered[command_id]
        cmd.fn(api.CommandContext(self.window, view, "palette"), **args)

    def open_results(self, view: api.View) -> FakeSurface:
        """The tab shows its results panel: the preview provider's factory runs."""
        surface = FakeSurface(f"sql_client.results.{view.id}")
        session = self.providers["results"]["factory"](view, surface)
        self.preview_providers["results"].sessions[view.id] = session
        session.shown()
        return surface


async def done(value: Any = None) -> Any:
    await asyncio.sleep(0)
    return value
