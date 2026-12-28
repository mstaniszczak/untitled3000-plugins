"""In-memory stand-ins for the parts of the editor's API the Symfony map uses: providers,
the routes tree, quick panels, ``open_file``, new tabs."""

from __future__ import annotations

import asyncio
import inspect
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from untitled3000 import api

from tests.fakes import FakeContext, FakeView, FakeWindow


@dataclass(frozen=True)
class ProjectFiles:
    """Stand-in of ``api.ProjectFiles`` (API 1.9): this plugin's tests run on API 1.8."""

    root: Path
    paths: tuple[str, ...]
    version: int
    ready: bool


__all__ = ["FakeView", "SfContext", "SfWindow", "listing", "sf_args"]


def listing(root: Path) -> tuple[str, ...]:
    """The editor's file list of ``root``: relative paths with ``/`` (no ``vendor/`` and the
    like: the editor ignores what ``.gitignore`` names)."""
    skip = {"vendor", "var", "node_modules", ".git"}
    return tuple(
        sorted(
            p.relative_to(root).as_posix()
            for p in root.rglob("*")
            if p.is_file() and not skip.intersection(p.relative_to(root).parts)
        )
    )


def sf_args(root: Path, reader: str) -> tuple[Any, ...]:
    """The arguments after ``root`` that ``scan.<reader>`` takes (the autoload map, the list)."""
    from symfony_map import scan

    if reader == "read_templates":
        return (listing(root),)
    return (scan.Psr4.read(root), listing(root))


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
        self.fallbacks: list[Callable[..., Any]] = []
        self.files_version = 1
        self.hovers: list[Callable[..., Any]] = []
        self.completions: list[Callable[..., Any]] = []
        self.provider_args: dict[str, dict[str, Any]] = {}
        self.syntaxes: dict[str, list[list[str]]] = {}  # per kind, as registered
        self.trees: dict[str, FakeTree] = {}
        self.executed: list[tuple[str, Any]] = []

        def execute(command_id: str, args: dict[str, Any] | None = None) -> bool:
            self.executed.append((command_id, args))
            return True

        self._commands.execute = execute  # type: ignore[method-assign]
        self._commands.exists = lambda command_id: True  # type: ignore[method-assign]

    def definition_provider(self, fn: Any, **kwargs: Any) -> api.Disposable:
        key = "fallback" if kwargs.get("fallback") else "definition"
        (self.fallbacks if key == "fallback" else self.definitions).append(fn)
        self.provider_args[key] = kwargs
        self.syntaxes.setdefault(key, []).append(kwargs["syntaxes"])
        return api.Disposable()

    def project_files(self, root: Path | None = None) -> Any:
        """The editor's file list (API 1.9): every file below the project, like the editor's
        index would list it (without ``vendor`` and the like, which the plugin prunes anyway)."""
        base = root or (self._window.project_root if self._window else None)
        if base is None or not base.is_dir():
            return None
        paths = tuple(
            sorted(p.relative_to(base).as_posix() for p in base.rglob("*") if p.is_file())
        )
        return ProjectFiles(base, paths, self.files_version, True)

    def hover_provider(self, fn: Any, **kwargs: Any) -> api.Disposable:
        self.hovers.append(fn)
        self.syntaxes.setdefault("hover", []).append(kwargs["syntaxes"])
        return api.Disposable()

    def completion_provider(self, fn: Any, **kwargs: Any) -> api.Disposable:
        self.completions.append(fn)
        self.provider_args["completion"] = kwargs
        self.syntaxes.setdefault("completion", []).append(kwargs["syntaxes"])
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
