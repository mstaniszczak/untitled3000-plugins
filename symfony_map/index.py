"""The project's files for the lookups that read them (Twig extensions, translations,
Stimulus controllers, bundle templates).

* :class:`Location` - a found definition: path, 0-based line, column in characters and a
  title for the list shown when there are several.
* :class:`ProjectIndex` - the project's file list (the editor's own, handed in: this module
  never walks the disk), file texts (kept while their mtime and size hold; the open tab's
  unsaved text wins), parsed results of a file (``memo``) and a :class:`Budget` that ends
  a search whose time ran out or that the editor cancelled.
* small text helpers: :func:`location`, :func:`token_at`.

Every path that is read must lie inside the project folder after links are resolved (a
``composer.json`` or a symlink must not make a click read files elsewhere). Pure Python on
plain strings and paths, thread-safe: the lookups run in a worker thread.
"""

from __future__ import annotations

import asyncio
import os
import re
import stat
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any

MAX_FILE_BYTES = 1_000_000  # larger files (bundles, dumps) are not read
MAX_CACHED_CHARS = 24_000_000  # file texts kept per project; the least recently read go first
MAX_MEMO = 5_000  # parsed files kept per project
MAX_ROOTS = 4  # projects whose files are kept
#: folders of the editor's list that are never searched (it may list them when the project
#: does not ignore them); ``vendor`` is reached by the exact paths a lookup names
PRUNE_DIRS = frozenset({".git", "node_modules", "vendor", "var", "__pycache__", ".idea"})
STATIC_DEADLINE = 30.0  # the reading of a whole project stops after this
IDLE_SECONDS = 120.0  # what is kept of a project nobody asked about for this long is freed


class Cancelled(Exception):
    """The search ran out of time or the editor cancelled it."""

    def __str__(self) -> str:
        return "stopped (out of time or cancelled)"


@dataclass(slots=True)
class Budget:
    """A deadline (``time.monotonic()``) and a flag the caller sets to cancel."""

    deadline: float = float("inf")
    cancel: threading.Event = field(default_factory=threading.Event)

    def check(self) -> None:
        if self.cancel.is_set() or time.monotonic() > self.deadline:
            raise Cancelled


async def bounded[T](fn: Callable[..., T], *args: Any) -> T:
    """``fn(*args, budget)`` in a worker thread: the budget has a deadline and is cancelled
    when this coroutine is (the editor stopped waiting), so the reading stops at the next
    file instead of running on."""
    budget = Budget(time.monotonic() + STATIC_DEADLINE, threading.Event())
    try:
        return await asyncio.to_thread(fn, *args, budget)
    finally:
        budget.cancel.set()


def path_key(path: str) -> str:
    """A key that is the same for every spelling of one path (Windows: case, separators)."""
    return os.path.normcase(os.path.normpath(path))


@dataclass(frozen=True, slots=True)
class Location:
    """A definition: ``line`` 0-based, ``col`` in characters on that line."""

    path: str
    line: int
    col: int = 0
    title: str = ""


def location(path: str, text: str, start: int, end: int | None = None, title: str = "") -> Location:
    """The :class:`Location` of the character offset ``start`` in ``text`` (``end`` is
    accepted for symmetry with a match's span and not used)."""
    start = max(0, min(start, len(text)))
    line = text.count("\n", 0, start)
    bol = text.rfind("\n", 0, start) + 1
    return Location(path, line, start - bol, title)


def token_at(text: str, offset: int, chars: str = r"\w") -> tuple[int, int] | None:
    """The run of ``chars`` (a regex character-class body) around ``offset``: the caret
    may sit right after it. None when there is none."""
    one = re.compile(f"[{chars}]")

    def ok(i: int) -> bool:
        return 0 <= i < len(text) and one.match(text, i) is not None

    if not ok(offset):
        if ok(offset - 1):
            offset -= 1
        else:
            return None
    a = offset
    while ok(a - 1):
        a -= 1
    b = offset
    while ok(b):
        b += 1
    return a, b


def inside(root: str, path: str) -> bool:
    """Is ``path`` inside ``root`` once links are resolved?"""
    try:
        r = os.path.normcase(os.path.realpath(root))
        p = os.path.normcase(os.path.realpath(path))
    except (OSError, ValueError):
        return False
    return p == r or p.startswith(r.rstrip("\\/") + os.sep)


# -- the project's files ------------------------------------------------------------------------
@dataclass
class _Store:
    """What is kept of one project root between lookups (guarded by ``lock``)."""

    texts: OrderedDict[str, tuple[tuple[int, int], str]] = field(default_factory=OrderedDict)
    text_chars: int = 0
    memo: dict[tuple[str, str], tuple[tuple[int, int], object]] = field(default_factory=dict)
    touched: float = 0.0
    lock: threading.RLock = field(default_factory=threading.RLock)


class ProjectIndex:
    """Files of one project root (``None``: no project, only the open file is searched).

    One per lookup: ``paths`` (the editor's list, relative with ``/``), ``overrides`` (path
    -> unsaved text of an open tab) and ``budget`` belong to the request, the file texts to
    the root's shared store."""

    def __init__(
        self,
        root: str | None,
        paths: Sequence[str] = (),
        overrides: dict[str, str] | None = None,
        store: _Store | None = None,
        budget: Budget | None = None,
    ) -> None:
        self.root = os.path.normpath(root) if root is not None else None
        self.paths = paths
        self._overrides = {path_key(p): t for p, t in (overrides or {}).items()}
        self._store = store if store is not None else _Store()
        self.budget = budget or Budget()
        self._absolute: list[str] | None = None

    def is_override(self, path: str) -> bool:
        return path_key(path) in self._overrides

    # -- listing ----------------------------------------------------------------------------
    def files(self, exts: Iterable[str]) -> list[str]:
        """The project's files ending in one of ``exts`` (``".scss"``; case-insensitive),
        absolute, in the editor's order (sorted)."""
        if self.root is None:
            return []
        wanted = tuple(e.lower() for e in exts)
        root = self.root
        out = []
        for n, rel in enumerate(self.paths):
            if n % 2048 == 0:
                self.budget.check()
            if rel.lower().endswith(wanted) and not PRUNE_DIRS.intersection(rel.split("/")[:-1]):
                out.append(os.path.join(root, *rel.split("/")))
        return out

    # -- reading ----------------------------------------------------------------------------
    def is_file(self, path: str) -> bool:
        """A regular file inside the project (not a link out of it)."""
        if self.root is None:
            return False
        try:
            return stat.S_ISREG(os.stat(path).st_mode) and inside(self.root, path)
        except OSError:
            return False

    def read(self, path: str | os.PathLike[str]) -> str | None:
        """A file's text (an open tab's unsaved text first); None when unreadable, too large
        or outside the project."""
        self.budget.check()
        p = os.fspath(path)
        override = self._overrides.get(path_key(p))
        if override is not None:
            return override
        try:
            fst = os.stat(p)
        except OSError:
            return None
        if fst.st_size > MAX_FILE_BYTES or not stat.S_ISREG(fst.st_mode):
            return None
        if self.root is not None and not inside(self.root, p):
            return None
        stamp = (fst.st_mtime_ns, fst.st_size)
        st = self._store
        with st.lock:
            hit = st.texts.get(p)
            if hit is not None and hit[0] == stamp:
                st.texts.move_to_end(p)
                return hit[1]
        try:
            with open(p, "rb") as f:
                data = f.read(MAX_FILE_BYTES + 1)
        except OSError:
            return None
        text = data.decode("utf-8", "replace").replace("\r\n", "\n")
        with st.lock:
            old = st.texts.pop(p, None)
            if old is not None:
                st.text_chars -= len(old[1])
            st.texts[p] = (stamp, text)
            st.text_chars += len(text)
            while st.text_chars > MAX_CACHED_CHARS and len(st.texts) > 1:
                _, (_, dropped) = st.texts.popitem(last=False)
                st.text_chars -= len(dropped)
        return text

    def memo[T](self, kind: str, path: str, build: Callable[[str], T]) -> T | None:
        """``build(text)`` of a file, kept while the file is unchanged (parsed keys ...);
        an unsaved tab's text is built each time."""
        text = self.read(path)
        if text is None:
            return None
        if self.is_override(path):
            return build(text)
        try:
            fst = os.stat(path)
            stamp = (fst.st_mtime_ns, fst.st_size)
        except OSError:
            return build(text)
        key = (kind, path)
        st = self._store
        with st.lock:
            hit = st.memo.get(key)
            if hit is not None and hit[0] == stamp:
                return hit[1]  # type: ignore[return-value]
        value = build(text)
        with st.lock:
            if len(st.memo) >= MAX_MEMO:
                st.memo.clear()
            st.memo[key] = (stamp, value)
        return value


_stores: dict[str, _Store] = {}
_stores_lock = threading.Lock()
_timer: threading.Timer | None = None


def _sweep() -> None:
    """Free the stores nobody asked about for :data:`IDLE_SECONDS`; the one timer is armed
    again (reused, never one per request) while any store is left."""
    global _timer
    now = time.monotonic()
    with _stores_lock:
        for k in [k for k, s in _stores.items() if now - s.touched >= IDLE_SECONDS]:
            del _stores[k]
        _timer = None
        if _stores:
            _arm()


def _arm() -> None:
    """With ``_stores_lock`` held: make sure the idle timer is running."""
    global _timer
    if _timer is None:
        _timer = threading.Timer(IDLE_SECONDS, _sweep)
        _timer.daemon = True
        _timer.start()


def index_for(
    root: str | None,
    paths: Sequence[str] = (),
    overrides: dict[str, str] | None = None,
    budget: Budget | None = None,
) -> ProjectIndex:
    """A :class:`ProjectIndex` of ``root`` with this request's file list and unsaved
    texts, on the root's shared store. What is kept is freed by one reused timer after
    :data:`IDLE_SECONDS` without a request."""
    if root is None:
        return ProjectIndex(None, paths, overrides, budget=budget)
    key = path_key(root)
    with _stores_lock:
        store = _stores.get(key)
        if store is None:
            if len(_stores) >= MAX_ROOTS:
                _stores.clear()
            store = _stores[key] = _Store()
        store.touched = time.monotonic()
        _arm()
    return ProjectIndex(root, paths, overrides, store, budget)


def forget(root: str | None = None) -> None:
    """Drop what is kept of ``root`` (of every root: None); the timer stops with the last."""
    global _timer
    with _stores_lock:
        if root is None:
            _stores.clear()
        else:
            _stores.pop(path_key(root), None)
        if not _stores and _timer is not None:
            _timer.cancel()
            _timer = None
