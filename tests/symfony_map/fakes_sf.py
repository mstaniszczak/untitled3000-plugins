"""In-memory stand-ins for the parts of the editor's API the Symfony map uses: providers,
the routes tree, quick panels, ``open_file``, new tabs."""

from __future__ import annotations

import asyncio
import inspect
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from untitled3000 import api

from tests.fakes import FakeContext, FakeView, FakeWindow

__all__ = ["FakeView", "SfContext", "SfWindow"]


class SfWindow(FakeWindow):
    def __init__(self, root: Path | None = None) -> None:
        super().__init__(root)
        self.opened: list[tuple[Path, int | None]] = []
        self.panels: list[tuple[list[api.QuickItem], Callable[[api.QuickItem], None], str]] = []
        self.new_files: list[tuple[str, str | None, str | None]] = []

    def add(self, view: FakeView) -> FakeView:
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
        self.opened.append((Path(path), line))

    def new_file(
        self,
        text: str = "",
        *,
        title: str | None = None,
        syntax: str | None = None,
        state: dict[str, Any] | None = None,
    ) -> api.View:
        self.new_files.append((text, title, syntax))
        return self.add(FakeView(text, syntax=syntax or "plain"))

    def quick_panel(
        self,
        items: Sequence[api.QuickItem],
        on_select: Callable[[api.QuickItem], None],
        *,
        placeholder: str = "",
        on_cancel: Callable[[], None] | None = None,
    ) -> None:
        self.panels.append((list(items), on_select, placeholder))

    def pick(self, text: str) -> None:
        """Choose the row of the last quick panel whose text starts with ``text``."""
        items, on_select, _ = self.panels[-1]
        on_select(next(i for i in items if i.text.startswith(text)))


class FakeTree:
    def __init__(self, provider: api.TreeDataProvider) -> None:
        self.provider = provider
        self.refreshes = 0

    def refresh(self, item: Any = None) -> None:
        self.refreshes += 1


class SfContext(FakeContext):
    def __init__(
        self,
        window: SfWindow,
        settings: dict[str, Any] | None = None,
        *,
        trusted: bool = True,
    ) -> None:
        super().__init__("symfony_map", window, settings, trusted=trusted)
        self.definitions: list[Callable[..., Any]] = []
        self.hovers: list[Callable[..., Any]] = []
        self.completions: list[Callable[..., Any]] = []
        self.provider_args: dict[str, dict[str, Any]] = {}
        self.trees: dict[str, FakeTree] = {}
        self.executed: list[tuple[str, Any]] = []

        def execute(command_id: str, args: dict[str, Any] | None = None) -> bool:
            self.executed.append((command_id, args))
            return True

        self._commands.execute = execute  # type: ignore[method-assign]
        self._commands.exists = lambda command_id: True  # type: ignore[method-assign]

    def definition_provider(self, fn: Any, **kwargs: Any) -> api.Disposable:
        self.definitions.append(fn)
        self.provider_args["definition"] = kwargs
        return api.Disposable()

    def hover_provider(self, fn: Any, **kwargs: Any) -> api.Disposable:
        self.hovers.append(fn)
        return api.Disposable()

    def completion_provider(self, fn: Any, **kwargs: Any) -> api.Disposable:
        self.completions.append(fn)
        self.provider_args["completion"] = kwargs
        return api.Disposable()

    def tree_view(self, view_id: str, **kwargs: Any) -> api.TreeView:
        tree = self.trees[view_id] = FakeTree(kwargs["provider"])
        return tree  # type: ignore[return-value]

    @staticmethod
    def resolve(value: Any) -> Any:
        """What the editor does with a provider's answer: await it when it is awaitable."""
        return asyncio.run(value) if inspect.isawaitable(value) else value

    def run_all(self, limit: int = 100) -> None:
        for _ in range(limit):
            if not self.pending:
                return
            self.drain()
        raise AssertionError("work keeps coming")

    def invoke(self, command_id: str, view: api.View | None = None, **args: Any) -> None:
        cmd = self._commands.registered[command_id]
        cmd.fn(api.CommandContext(self._window, view, "palette"), **args)
        self.run_all()
