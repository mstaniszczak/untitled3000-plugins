"""The base of the pack's go to definition: what a lookup may read, and how much of it is kept.

* :class:`Snapshot` — the project as the GUI thread saw it: the editor's file list
  (``ctx.project_files()``, relative paths) and the unsaved text of the open tabs. Immutable,
  handed to the worker thread; nothing in a lookup walks the disk.
* :class:`Index` — one lookup's view of a snapshot: the project's files by extension, file
  texts and parsed files (kept between lookups while their mtime and size hold), an open
  tab's unsaved text first. A file outside the project folder is never read.
* :class:`Budget` — a deadline and a cancel flag, checked by every read, so a lookup that was
  cancelled or ran out of time stops at the next file.
* the :class:`Location` a lookup returns and small text helpers.

What is kept between lookups is small and bounded: at most :data:`MAX_CACHED_CHARS`
characters of text (and of what was parsed from it) in all, files over
:data:`MAX_FILE_BYTES` are not read, and everything of a project goes when it closes
(:func:`forget`; the plugin does it when the editor no longer has the folder open) or when
nothing was asked for :data:`IDLE_S` seconds (one reused timer).

Pure Python on strings and paths, thread-safe; no editor import.
"""

from __future__ import annotations

import os
import re
import stat
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from functools import lru_cache

#: folders never searched for project files (the editor's list may hold them when the
#: project does not ignore them); ``vendor`` is a PHP project's
PRUNE_DIRS = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        ".idea",
        ".vscode",
        ".cache",
        ".venv",
        "venv",
        "__pycache__",
        "node_modules",
        "vendor",
        "var",
    }
)
#: generated output, relative to the project root (compiled CSS / JS, installed assets)
PRUNE_REL = ("public/build/", "public/bundles/", "public/assets/")
MAX_FILE_BYTES = 1_000_000  # larger files (bundles, dumps, generated classes) are not read
MAX_CACHED_CHARS = 8_000_000  # text kept in all (and what was parsed from it, by its size)
MAX_ROOTS = 2  # projects whose files are kept
IDLE_S = 60.0  # everything kept is dropped when nobody asked for this long


class Cancelled(Exception):
    """The lookup was cancelled or ran out of time."""


@dataclass
class Budget:
    """A deadline (``time.monotonic()``) and a cancel flag."""

    deadline: float = float("inf")
    cancel: threading.Event = field(default_factory=threading.Event)

    def check(self) -> None:
        if self.cancel.is_set() or time.monotonic() > self.deadline:
            raise Cancelled


NO_LIMIT = Budget()


@dataclass(frozen=True, slots=True)
class Location:
    """A definition: ``line`` 0-based, ``col`` 0-based in characters (the plugin API's
    :class:`Location` is built from it), ``title`` for the list shown when there are
    several."""

    path: str
    line: int
    col: int = 0
    title: str = ""


@dataclass(frozen=True, slots=True)
class Snapshot:
    """What a lookup knows of the project; taken on the GUI thread. ``root`` None: no
    project (only the open tabs' text is searched). ``paths``: the project's files relative
    to ``root`` with ``/``; ``overrides``: path → unsaved text of the open tabs."""

    root: str | None = None
    paths: tuple[str, ...] = ()
    version: int = 0
    overrides: Mapping[str, str] = field(default_factory=dict)


def path_key(path: str) -> str:
    """A path as it is compared: normalised, and on Windows case-folded with ``\\``."""
    return os.path.normcase(os.path.normpath(path))


def same_path(a: str, b: str) -> bool:
    return bool(a) and bool(b) and (a == b or path_key(a) == path_key(b))


def inside(root: str | None, path: str) -> bool:
    """Is ``path`` the project folder or below it (``vendor/`` included)? Lexical, after
    ``..`` is resolved: an absolute folder or ``../..`` in an import must not make a
    click read files elsewhere on the disk."""
    if root is None:
        return False
    r = path_key(root).rstrip("\\/")
    p = path_key(path)
    return p == r or p.startswith(r + os.sep)


# -- what is kept between lookups -------------------------------------------------------------
@dataclass
class _Entry:
    stamp: tuple[int, int]
    value: object
    weight: int


@dataclass
class _Root:
    listings: dict[tuple[int, tuple[str, ...]], list[str]] = field(default_factory=dict)
    weight: int = 0  # characters in ``listings`` (counted in the cache's total)


class _Cache:
    """One LRU of entries for every project, bounded by the weight (characters) of what it
    holds, and the per-project file listings."""

    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.entries: OrderedDict[tuple[str, str, str], _Entry] = OrderedDict()
        self.weight = 0
        self.roots: OrderedDict[str, _Root] = OrderedDict()
        self.timer: threading.Timer | None = None
        self.last_used = 0.0

    def root(self, key: str) -> _Root:
        with self.lock:
            r = self.roots.get(key)
            if r is None:
                while len(self.roots) >= MAX_ROOTS:
                    oldest = next(iter(self.roots))
                    self._drop(oldest)
                r = self.roots[key] = _Root()
            self.roots.move_to_end(key)
            self.last_used = time.monotonic()
            if self.timer is None:  # one timer, reused: it re-arms itself while in use
                self._start_timer(IDLE_S)
            return r

    def _start_timer(self, delay: float) -> None:
        t = threading.Timer(delay, self._idle)
        t.daemon = True
        self.timer = t
        t.start()

    def _idle(self) -> None:
        with self.lock:
            self.timer = None
            left = self.last_used + IDLE_S - time.monotonic()
            if left > 0:  # asked meanwhile: wait for the rest of the time
                self._start_timer(left)
                return
            self.clear()

    def _drop(self, key: str) -> None:
        root = self.roots.pop(key, None)
        if root is not None:
            self.weight -= root.weight
        for k in [k for k in self.entries if k[0] == key]:
            self.weight -= self.entries.pop(k).weight

    def add_listing(
        self, key: str, state: _Root, slot: tuple[int, tuple[str, ...]], paths: list[str]
    ) -> None:
        with self.lock:
            if self.roots.get(key) is not state:  # the project was forgotten meanwhile
                return
            if len(state.listings) > 16:
                self.weight -= state.weight
                state.listings.clear()
                state.weight = 0
            w = sum(map(len, paths))
            state.listings[slot] = paths
            state.weight += w
            self.weight += w
            self._evict()

    def _evict(self) -> None:
        while self.weight > MAX_CACHED_CHARS and len(self.entries) > 1:
            _, dropped = self.entries.popitem(last=False)
            self.weight -= dropped.weight

    def get(self, key: tuple[str, str, str], stamp: tuple[int, int]) -> _Entry | None:
        with self.lock:
            e = self.entries.get(key)
            if e is None or e.stamp != stamp:
                return None
            self.entries.move_to_end(key)
            return e

    def put(self, key: tuple[str, str, str], stamp: tuple[int, int], value: object, w: int) -> None:
        with self.lock:
            if key[0] not in self.roots:  # a lookup of a project that was forgotten meanwhile
                return
            old = self.entries.pop(key, None)
            if old is not None:
                self.weight -= old.weight
            self.entries[key] = _Entry(stamp, value, w)
            self.weight += w
            self._evict()

    def forget(self, key: str | None) -> None:
        with self.lock:
            if key is None:
                self.clear()
            else:
                self._drop(key)

    def clear(self) -> None:
        with self.lock:
            self.entries.clear()
            self.roots.clear()
            self.weight = 0
            if self.timer is not None:
                self.timer.cancel()
                self.timer = None


_cache = _Cache()


def forget(root: str | None = None) -> None:
    """Drop what is kept of ``root`` (of every project: None)."""
    _cache.forget(None if root is None else path_key(root))


def kept_roots() -> list[str]:
    """The projects something is kept of (their :func:`path_key`)."""
    with _cache.lock:
        return list(_cache.roots)


def kept_chars() -> int:
    """How many characters are kept in all."""
    return _cache.weight


class Index:
    """The files of one project for one lookup."""

    def __init__(self, snap: Snapshot, budget: Budget = NO_LIMIT) -> None:
        self.snap = snap
        self.budget = budget
        self.root = os.path.normpath(snap.root) if snap.root is not None else None
        self._key = path_key(self.root) if self.root is not None else ""
        self._real_root = os.path.realpath(self.root) if self.root is not None else None
        self._overrides = {path_key(p): t for p, t in snap.overrides.items()}
        self._root_state = _cache.root(self._key) if self.root is not None else _Root()
        #: the open tab's file and text (set by the lookup): searched before the project
        self.active: tuple[str, str] | None = None
        #: answers worth keeping for this one lookup only (classes found or not, the class map)
        self.local: dict[str, object] = {}

    def contains(self, path: str) -> bool:
        """Is ``path`` in the project folder, also after links and junctions are followed?
        (A package linked into ``node_modules/`` from elsewhere is outside.)"""
        if not inside(self.root, path):
            return False
        return inside(self._real_root, os.path.realpath(path))

    def is_override(self, path: str) -> bool:
        return path_key(path) in self._overrides

    # -- listing ----------------------------------------------------------------------------
    def files(self, exts: Iterable[str]) -> list[str]:
        """The project's files ending in one of ``exts`` (``".scss"``; case-insensitive), as
        absolute paths, outside :data:`PRUNE_DIRS` / :data:`PRUNE_REL`; sorted."""
        if self.root is None:
            return []
        wanted = tuple(sorted(e.lower() for e in exts))
        state = self._root_state
        slot = (self.snap.version, wanted)
        with _cache.lock:
            hit = state.listings.get(slot)
        if hit is not None:
            return hit
        out: list[str] = []
        root = self.root
        for rel in self.snap.paths:
            if not rel.lower().endswith(wanted):
                continue
            if rel.startswith(PRUNE_REL) or not PRUNE_DIRS.isdisjoint(rel.split("/")[:-1]):
                continue
            out.append(os.path.join(root, *rel.split("/")))
        out.sort()
        _cache.add_listing(self._key, state, slot, out)
        return out

    # -- reading ----------------------------------------------------------------------------
    def read(self, path: str | os.PathLike[str]) -> str | None:
        """A file's text (an open tab's unsaved text first); None when unreadable, too
        large, or outside the project."""
        self.budget.check()
        p = os.fspath(path)
        override = self._overrides.get(path_key(p))
        if override is not None:
            return override if len(override) <= MAX_FILE_BYTES else None
        if not self.contains(p):
            return None
        try:
            fst = os.stat(p)
        except OSError:
            return None
        if fst.st_size > MAX_FILE_BYTES or not stat.S_ISREG(fst.st_mode):
            return None
        stamp = (fst.st_mtime_ns, fst.st_size)
        key = (self._key, "text", p)
        hit = _cache.get(key, stamp)
        if hit is not None:
            return hit.value  # type: ignore[return-value]
        try:
            with open(p, "rb") as f:
                data = f.read(MAX_FILE_BYTES + 1)
        except OSError:
            return None
        text = data.decode("utf-8", "replace")
        _cache.put(key, stamp, text, len(text))
        return text

    def memo[T](self, kind: str, path: str, build: Callable[[str], T]) -> T | None:
        """``build(text)`` of a file, kept while the file is unchanged (a parsed outline,
        a rule list …); an unsaved tab's text is built each time."""
        text = self.read(path)
        if text is None:
            return None
        if self.is_override(path):
            return build(text)
        try:
            fst = os.stat(path)
        except OSError:
            return build(text)
        stamp = (fst.st_mtime_ns, fst.st_size)
        key = (self._key, kind, path)
        hit = _cache.get(key, stamp)
        if hit is not None:
            return hit.value  # type: ignore[return-value]
        value = build(text)
        _cache.put(key, stamp, value, weight_of(value))
        return value


def weight_of(value: object) -> int:
    """About how many characters a kept value holds (a string: its length; a list or tuple: its
    items, each at least a few dozen for the object itself): what the cache's bound counts."""
    if isinstance(value, str):
        return len(value)
    if isinstance(value, (list, tuple)):
        return 64 + sum(weight_of(v) + 16 for v in value)
    return 48


# -- text helpers -----------------------------------------------------------------------------
def location(path: str, text: str, start: int, title: str = "") -> Location:
    """The :class:`Location` of the character offset ``start`` in ``text``."""
    start = max(0, min(start, len(text)))
    line = text.count("\n", 0, start)
    bol = text.rfind("\n", 0, start) + 1
    return Location(path, line, start - bol, title)


@lru_cache(maxsize=32)
def _char_class(chars: str) -> re.Pattern[str]:
    return re.compile(f"[{chars}]")


def token_at(text: str, offset: int, chars: str = r"\w") -> tuple[int, int] | None:
    """The run of ``chars`` (a regex character-class body) around ``offset``: the caret
    may sit right after it. None when there is none."""
    one = _char_class(chars)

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


def blank(m: re.Match[str]) -> str:
    """The match with every character but line breaks turned into a space (keeps offsets
    and line numbers)."""
    return re.sub(r"[^\n]", " ", m.group(0))


def args_end(text: str, i: int) -> int:
    """The offset of the bracket closing the call / list whose opening bracket is just
    before ``i`` (strings skipped); ``len(text)`` when it is never closed."""
    depth = 1
    quote = ""
    n = len(text)
    while i < n:
        ch = text[i]
        if quote:
            if ch == "\\":
                i += 1
            elif ch == quote:
                quote = ""
        elif ch in "'\"":
            quote = ch
        elif ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return n
