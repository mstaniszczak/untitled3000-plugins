"""A plugin context and window with the parts of API 1.3 ESP Pin Doctor uses."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from untitled3000 import api

from tests.fakes import FakeContext, FakeView, FakeWindow


class Pending:
    def __init__(self, value: Any) -> None:
        self.value = value

    def then(self, fn: Callable[[Any], None], on_error: Any = None) -> Pending:
        fn(self.value)
        return self


class Diagnostics(api.DiagnosticCollection):
    def __init__(self, name: str) -> None:
        self._name = name
        self.items: dict[int, list[api.Diagnostic]] = {}

    @property
    def name(self) -> str:
        return self._name

    def set(self, target: Any, items: Sequence[api.Diagnostic]) -> None:
        self.items[target.id] = list(items)

    def clear(self, target: Any = None) -> None:
        if target is None:
            self.items.clear()
        else:
            self.items.pop(target.id, None)

    def dispose(self) -> None: ...


class Surface(api.WebSurface):
    def __init__(self, sid: str) -> None:
        self._id = sid
        self.posted: list[Any] = []
        self.handlers: list[Callable[[Any], None]] = []

    @property
    def id(self) -> str:
        return self._id

    def post(self, message: Any) -> None:
        self.posted.append(message)

    def on_message(self, handler: Callable[[Any], None]) -> api.Disposable:
        self.handlers.append(handler)
        return api.Disposable()

    def send(self, message: Any) -> None:
        for h in list(self.handlers):
            h(message)

    @property
    def state(self) -> Any:
        return None

    def set_state(self, state: Any) -> None: ...

    def reload(self) -> None: ...

    def focus(self) -> None: ...

    @property
    def visible(self) -> bool:
        return True

    def on_blob(self, handler: Any) -> api.Disposable:
        return api.Disposable()

    def on_visible(self, handler: Any) -> api.Disposable:
        return api.Disposable()


class Backend(api.Backend):
    def __init__(self, answers: dict[str, Any]) -> None:
        self.answers = answers
        self.calls: list[tuple[str, Any]] = []
        self.progress: list[Any] = []

    @property
    def name(self) -> str:
        return "flasher"

    @property
    def state(self) -> api.BackendState:  # type: ignore[override]
        return "running"  # type: ignore[return-value]

    async def request(self, method: str, params: Any = None, *, timeout: float | None = None,
                      on_progress: Callable[[Any], None] | None = None) -> Any:  # fmt: skip
        self.calls.append((method, params))
        for p in self.progress:
            if on_progress is not None:
                on_progress(p)
        answer = self.answers[method]
        if isinstance(answer, BaseException):
            raise answer
        return answer

    def notify(self, method: str, params: Any = None) -> None: ...

    def on_notification(self, method: str, fn: Any) -> api.Disposable:
        return api.Disposable()

    def on_state(self, fn: Any) -> api.Disposable:
        return api.Disposable()

    def cancel_all(self) -> None: ...

    async def stop(self) -> None: ...

    def local_path(self, remote: str) -> Path | None:
        return None

    def remote_path(self, local: Path | str) -> str | None:
        return None


class EspWindow(FakeWindow):
    def __init__(self) -> None:
        super().__init__(None)
        self.panels: list[tuple[list[api.QuickItem], Callable[[api.QuickItem], None], str]] = []
        self.dialog_answer: Any = None
        self.dialogs: list[dict[str, Any]] = []

    def open_py(self, text: str, name: str = "main.py") -> FakeView:
        view = FakeView(text, path=Path("/proj") / name, syntax="python")
        self._views.append(view)
        return view

    def quick_panel(self, items: Sequence[api.QuickItem], on_select: Any, *,
                    placeholder: str = "", on_cancel: Any = None) -> None:  # fmt: skip
        self.panels.append((list(items), on_select, placeholder))

    def pick(self, index: int) -> None:
        items, on_select, _ = self.panels[-1]
        on_select(items[index])

    def open_file_dialog(self, **kwargs: Any) -> Any:  # type: ignore[override]
        self.dialogs.append(kwargs)
        return Pending(self.dialog_answer)


class EspContext(FakeContext):
    def __init__(self, window: EspWindow, settings: dict[str, Any] | None = None) -> None:
        super().__init__("esp_pin_doctor", window, settings)
        self.diag = Diagnostics("pins")
        self.surface = Surface("esp_pin_doctor.pinout")
        self.hovers: list[Callable[..., Any]] = []
        self.set_settings: list[tuple[str, Any]] = []
        self.flasher = Backend({"ports": [], "flash": {"ok": True, "code": 0, "output": []}})
        self.executed: list[tuple[str, Any]] = []
        self.known_commands = {"micropython.disconnect", "micropython.connect"}

        def execute(command_id: str, args: dict[str, Any] | None = None) -> bool:
            self.executed.append((command_id, args))
            return True

        self._commands.execute = execute  # type: ignore[method-assign]
        self._commands.exists = lambda cid: cid in self.known_commands  # type: ignore[method-assign]

        def setting(key: str, value: Any, *, scope: Any = "user") -> Any:
            self.set_settings.append((key, value))
            self._settings.own[key.split(".", 1)[1]] = value
            return Pending(None)

        self._settings.set = setting  # type: ignore[method-assign]

    def diagnostics(self, name: str) -> api.DiagnosticCollection:
        return self.diag

    def web_pane(self, pane_id: str, **kwargs: Any) -> api.WebSurface:
        return self.surface

    def hover_provider(self, fn: Any, **kwargs: Any) -> api.Disposable:
        self.hovers.append(fn)
        return api.Disposable()

    def backend(self, name: str = "main", **kwargs: Any) -> api.Backend:
        return self.flasher

    def run_all(self) -> None:
        for _ in range(20):
            if not self.pending:
                return
            self.drain()

    def run_cmd(self, command_id: str, view: api.View | None = None) -> None:
        self._commands.registered[command_id].fn(api.CommandContext(self.window, view, "palette"))


def resolve(value: Any) -> Any:
    return asyncio.run(value) if asyncio.iscoroutine(value) else value
