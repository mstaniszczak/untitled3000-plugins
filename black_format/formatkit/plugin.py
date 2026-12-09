"""The glue to ``untitled3000.api``: the manual command, the save participant, applying a
result as a minimal edit.

**Manual command**: snapshot the buffer, run :func:`engine.format_text` with
``ctx.run_async`` (the GUI never waits), and on the GUI thread apply the result — only if
the tab is still open and its text is still the snapshot (anything typed in the meantime
wins; the result is dropped, never merged). The result goes in with ``view.set_text(text,
minimal=True)`` (plugin API 1.1: one undo step, only the differing parts replaced; carets,
selections, folds and scroll stay). On an older API without ``set_text``,
:func:`apply_text` does the same with ``view.edit()`` and the selections mapped through
the changed line hunks.

**On save** (plugin API 1.1, ``ctx.on_will_save``): a participant with the tool's order
(isort 10 before black 20) for Python. It is off unless the setting ``<plugin>.on_save``
is true (globally or in the project's ``.untitled/project.json``). It returns the new full
text (the editor applies it as a minimal edit and saves) or None — also for every failure
(a missing tool, a syntax error, a timeout): it never raises, so the file is saved as it
is. The coroutine runs on the editor's asyncio loop, where the API must not be called, so a
failure is queued and written to the Plugins log (with a status bar message) on the GUI
thread: when the file has been saved (``file_saved``), or at the next save / command.
**Trust.** A folder's own files must not choose the program that runs on save. So in a
folder the editor does not trust (``ctx.is_trusted``, plugin API 1.4 / editor 0.6.0; an
older editor has no trust at all and counts as "not trusted") the plugin takes ``tool_path``
and ``extra_args`` from the user's settings only (``settings.inspect``; the manifest also
marks them ``"scope": "machine"``) and looks for the tool on ``PATH`` / ``uvx`` only — no
project interpreter (project.json ``python``), no ``.venv`` / ``venv`` (see
:mod:`lookup`). It says so once (log + status bar); ``trust_changed`` re-arms the message.
Trust is asked at every run, never cached.

Without ``on_will_save`` (an editor before 0.3.0) the plugin offers the command only —
re-saving from a ``file_saved`` handler would loop and fight the user, so it is
deliberately not done.
"""

from __future__ import annotations

import collections
import contextlib
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from untitled3000 import api

from .engine import (
    Failed,
    Formatted,
    Outcome,
    ToolSettings,
    ToolSpec,
    Unchanged,
    format_text,
)
from .textedit import line_hunks, map_selections


#: ``when`` of the commands (also in the manifests)
def when_clause(spec: ToolSpec) -> str:
    """The command's ``when``: one of the tool's syntaxes is the tab's."""
    return " || ".join(f"syntax == '{s}'" for s in spec.syntaxes)


#: The participant's own timeout given to the editor (seconds). The tool's limit is the
#: plugin's ``timeout_s`` setting (read at each save); this only keeps the editor's
#: per-participant default (5 s) from cutting a longer ``timeout_s`` short. The save's
#: overall budget (``plugins.save_budget_ms``) still caps it.
SAVE_TIMEOUT_S = 60.0


def apply_text(view: api.View, new_text: str) -> int:
    """Turn the view's text into ``new_text`` by replacing only the changed line hunks, in
    one undo step, with every selection mapped through the hunks. Returns the number of
    hunks (0: nothing changed). For editors without ``View.set_text`` (API 1.0)."""
    hunks = line_hunks(view.text(), new_text)
    if not hunks:
        return 0
    selections = [(r.a, r.b) for r in view.selections()]
    with view.edit():
        for h in reversed(hunks):  # last first: earlier offsets stay valid
            if h.start == h.end:
                view.insert(h.start, h.text)
            else:
                view.replace(api.Region(h.start, h.end), h.text)
    if selections:
        view.set_selections(map_selections(selections, hunks), 0)
    return len(hunks)


def set_text(view: api.View, new_text: str) -> int:
    """``view.set_text(new_text, minimal=True)`` (API 1.1), else :func:`apply_text`.
    Returns the number of changed line hunks (0: nothing changed)."""
    setter: Callable[..., Any] | None = getattr(view, "set_text", None)
    if not callable(setter):
        return apply_text(view, new_text)
    n = len(line_hunks(view.text(), new_text))
    if n:
        setter(new_text, minimal=True)
    return n


class Formatter:
    """One formatter plugin's runtime (created in ``activate``)."""

    def __init__(self, ctx: api.PluginContext, spec: ToolSpec) -> None:
        self.ctx = ctx
        self.spec = spec
        self._tasks: dict[int, api.Task] = {}
        self.save_participant: bool = False
        # on-save failures, appended on the editor's loop, written on the GUI thread
        # (deque.append / popleft are thread-safe)
        self._notes: collections.deque[Failed] = collections.deque()
        self._told_untrusted = False

    # -- lifecycle ----------------------------------------------------------------------------
    def activate(self) -> None:
        self.ctx.commands.register(
            self.spec.command_id, self.run_command, kind="text", when=when_clause(self.spec)
        )
        self.ctx.on_dispose(self._cancel_all)
        with contextlib.suppress(Exception):  # an editor that does not know the event
            self.ctx.events.on("trust_changed", self._on_trust_changed)
        hook: Callable[..., Any] | None = getattr(self.ctx, "on_will_save", None)
        if callable(hook):
            disposable = hook(
                self.will_save,
                order=self.spec.order,
                languages=list(self.spec.syntaxes),
                timeout=SAVE_TIMEOUT_S,
            )
            if isinstance(disposable, api.Disposable):
                self.ctx.subscriptions.add(disposable)
            self.ctx.events.on("file_saved", lambda _event: self.flush_notes())
            self.save_participant = True
            self.ctx.log.info(
                f"save participant registered (order {self.spec.order}); format on save is "
                f"{'on' if self.settings().on_save else 'off'} "
                f"(setting {self.spec.plugin}.on_save)"
            )
        else:
            self.ctx.log.info(
                f"format on save needs an editor with save participants (plugin API 1.1; this "
                f"is API {api.VERSION}) — use the command {self.spec.command_id}"
            )

    def _cancel_all(self) -> None:
        tasks, self._tasks = self._tasks, {}
        for task in tasks.values():
            task.cancel()
        self._notes.clear()

    def is_trusted(self, root: Path | None, path: Path | None = None) -> bool:
        """Whether the folder may choose the program: ``ctx.is_trusted`` (plugin API 1.4);
        an editor without it, or an error asking, counts as not trusted."""
        ask: Callable[..., Any] | None = getattr(self.ctx, "is_trusted", None)
        if not callable(ask):
            return False
        try:
            return ask(root if root is not None else path) is True
        except Exception:
            return False

    def _user_layer(self, key: str, default: Any) -> Any:
        """The user's value (else the default) of one of the plugin's settings, never the
        project's. An editor without ``settings.inspect`` (before 0.5.0) cannot tell the
        layers apart: the default."""
        try:
            layers = self.ctx.settings.inspect(key)
        except Exception:
            return default
        if layers.has_user:
            return layers.user
        return layers.default if layers.has_default else default

    def settings(self) -> ToolSettings:
        return ToolSettings.from_lookup(self.ctx.settings.get_own)

    def folder_trusted(self, root: Path | None, path: Path | None, trusted: bool) -> bool:
        """Trust of the folder the tool really runs in: the project root's (``trusted``)
        unless the file lies outside the root, then the file's own folder."""
        if path is None or root is None or path.is_relative_to(root):
            return trusted
        return self.is_trusted(None, path)

    def run_settings(self, root: Path | None, path: Path | None) -> tuple[ToolSettings, bool]:
        """The settings for a run in ``root`` (the folder of ``path`` when there is no
        project) and whether the folder is trusted: untrusted → ``tool_path`` /
        ``extra_args`` from the user layer only."""
        trusted = self.is_trusted(root, path)
        if trusted:
            return self.settings(), True
        get_own = self.ctx.settings.get_own

        def get(key: str, default: Any) -> Any:
            if key in ("tool_path", "extra_args"):
                return self._user_layer(key, default)
            return get_own(key, default)

        return ToolSettings.from_lookup(get), False

    def _tell_untrusted(self, window: api.Window | None, trusted: bool) -> None:
        """Once (until ``trust_changed``): this run does not use the project's tool."""
        if trusted or self._told_untrusted:
            return
        self._told_untrusted = True
        if self.spec.config_is_code:  # the run is refused: its Failed says why
            return
        label = self.spec.label
        known = callable(getattr(self.ctx, "is_trusted", None))
        why = (
            "this folder is not trusted"
            if known
            else "this editor cannot tell if a folder is trusted"
        )
        if self.spec.project_bin_dirs:  # not a Python tool
            own = " / ".join(self.spec.project_bin_dirs)
            used = f"using {label} from PATH, not the project's own ({own})"
        else:
            used = f"using {label} from PATH or uvx, not the project's interpreter or .venv"
        msg = (
            f"{label}: {why} — {used} (trust the folder, or set "
            f"{self.spec.plugin}.tool_path in your user settings)"
        )
        self.ctx.log.info(msg)
        self._status(window, msg)

    def _on_trust_changed(self, _event: Any) -> None:
        self._told_untrusted = False
        self.ctx.log.info(f"{self.spec.label}: trust changed; the tool is looked up again")

    # -- the command ----------------------------------------------------------------------
    def run_command(self, c: api.CommandContext) -> None:
        """Format the active Python file with the project's tool (one undo step)."""
        self.flush_notes()
        view, window = c.view, c.window
        if view is None:
            return
        label = self.spec.label
        if not self.spec.handles(view.syntax, view.path):
            self._status(window, f"{label}: not a {self.spec.noun} file")
            return
        text = view.text()
        root = window.project_root if window is not None else None
        settings, trusted = self.run_settings(root, view.path)
        self._tell_untrusted(window, trusted)
        folder_trusted = self.folder_trusted(root, view.path, trusted)
        previous = self._tasks.pop(view.id, None)
        if previous is not None:
            previous.cancel()
        coro = format_text(
            self.spec,
            text,
            path=view.path,
            root=root,
            settings=settings,
            trusted=trusted,
            folder_trusted=folder_trusted,
        )
        holder: list[api.Task] = []

        def done(outcome: Outcome) -> None:
            self._forget(view.id, holder)
            self._finish(view, window, text, outcome)

        def failed(exc: BaseException) -> None:
            self._forget(view.id, holder)
            self.ctx.log.error(f"{label}: {type(exc).__name__}: {exc}")
            self._error(window, f"{label} failed: {exc}")

        task = self.ctx.run_async(coro, on_done=done, on_error=failed)
        holder.append(task)
        if not task.done:
            self._tasks[view.id] = task

    def _forget(self, view_id: int, holder: list[api.Task]) -> None:
        if holder and self._tasks.get(view_id) is holder[0]:
            del self._tasks[view_id]

    def _finish(
        self, view: api.View, window: api.Window | None, snapshot: str, outcome: Outcome
    ) -> None:
        label = self.spec.label
        if not view.is_alive:
            return
        if isinstance(outcome, Failed):
            self._report(outcome)
            self._error(window, f"{label}: {outcome.message}")
            return
        if view.text() != snapshot:
            self.ctx.log.info(f"{label}: the buffer changed while {label} ran — result dropped")
            self._status(window, f"{label}: the file changed meanwhile — run it again")
            return
        if isinstance(outcome, Unchanged):
            self._status(window, f"{label}: {self.spec.unchanged_message}")
            return
        assert isinstance(outcome, Formatted)
        n = set_text(view, outcome.text)
        self.ctx.log.debug(f"{label}: {n} hunk(s) via {outcome.invocation.display}")
        self._status(window, f"{label}: {self.spec.done_message} ({n} change{'s' * (n != 1)})")

    def _report(self, outcome: Failed) -> None:
        line = f"{self.spec.label}: {outcome.message}"
        self.ctx.log.warning(f"{line}\n{outcome.detail}" if outcome.detail else line)

    @staticmethod
    def _status(window: api.Window | None, text: str) -> None:
        if window is not None:
            window.status_message(text)

    @staticmethod
    def _error(window: api.Window | None, text: str) -> None:
        if window is not None:
            window.show_error(text)

    # -- the save participant (plugin API 1.1) ---------------------------------------------
    def will_save(self, save: Any) -> Awaitable[str | None] | None:
        """``save``: the editor's ``WillSave`` (``view``, ``path``, ``text``, ``syntax``,
        ``reason``, ``project_root``). Called on the GUI thread: reads the settings here;
        the returned coroutine touches no editor object. None: nothing to do."""
        self.flush_notes()
        if not self.settings().on_save:  # on_save is only a switch: harmless from a project
            return None
        path = getattr(save, "path", None)
        path = Path(path) if path is not None else None
        if not self.spec.handles(getattr(save, "syntax", None), path):
            return None
        root = getattr(save, "project_root", None)
        if root is None:
            window = self.ctx.window
            root = window.project_root if window is not None else None
        settings, trusted = self.run_settings(root, path)
        self._tell_untrusted(self.ctx.window, trusted)
        folder_trusted = self.folder_trusted(root, path, trusted)
        return self.on_save(str(save.text), path, root, settings, trusted, folder_trusted)

    async def on_save(
        self,
        text: str,
        path: Path | None,
        root: Path | None,
        settings: ToolSettings,
        trusted: bool = True,
        folder_trusted: bool = False,
    ) -> str | None:
        """The new text, or None: unchanged or failed (queued for :meth:`flush_notes`).
        Never raises, except ``CancelledError`` when the editor gives up waiting."""
        try:
            outcome = await format_text(
                self.spec,
                text,
                path=path,
                root=root,
                settings=settings,
                trusted=trusted,
                folder_trusted=folder_trusted,
            )
        except Exception as e:  # a bug, not a tool failure: still never block the save
            outcome = Failed("error", f"{type(e).__name__}: {e}")
        if isinstance(outcome, Failed):
            self._notes.append(outcome)
            return None
        return outcome.text if isinstance(outcome, Formatted) else None

    def flush_notes(self) -> None:
        """Write the queued on-save failures to the Plugins log and show the last one in the
        status bar (GUI thread)."""
        label = self.spec.label
        last: Failed | None = None
        while self._notes:
            last = self._notes.popleft()
            line = f"{label} on save: {last.message}; saved without {label}"
            self.ctx.log.warning(f"{line}\n{last.detail}" if last.detail else line)
        if last is not None:
            self._status(self.ctx.window, f"{label}: {last.message} (saved without {label})")
