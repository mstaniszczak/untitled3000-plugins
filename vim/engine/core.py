"""The Vim engine: modes, the command grammar, operators, registers, visual mode, dot repeat.

Pure Python: it works on a :class:`Buffer` (line-based access, character offsets) and
returns :class:`Effects` — what the glue must do with the editor (run a command, scroll,
open / close an insert-mode undo group). Every key is testable with a fake buffer.

Normal mode grammar (``:help normal``)::

    ["x] [count] operator [count] (motion | text-object | operator-again)
    ["x] [count] (motion | action)

Insert-mode typing never reaches the engine (the editor handles it); only the keys that
leave insert mode do. What was typed is recovered for ``.`` and macros from the text
between the insert's start and the caret (see :meth:`Engine._leave_insert`).

Edits go through :class:`Tracked`, which moves the marks (``marks.py``) with every replace.
"""

from __future__ import annotations

import re
import textwrap
from dataclasses import dataclass, field
from typing import Literal, Protocol

from . import ex
from .maps import MAX_DEPTH as MAP_DEPTH
from .maps import MapMode, Mapping, Maps
from .marks import (
    GLOBAL,
    LOCAL,
    Edit,
    JumpList,
    Marks,
    Spot,
    keys_to_text,
    text_to_keys,
    typed_keys,
)
from .marks import shift as shift_pos
from .motions import (
    CHAR_MOTIONS,
    MOTIONS,
    MotionCtx,
    Pos,
    Target,
    find_in_line,
    first_nonblank,
    motion,
)
from .search import PatternError, all_matches, compile_pattern, search, word_pattern
from .textobjects import OBJECTS, Span, text_object

Mode = Literal["normal", "insert", "visual", "visual_line", "visual_block", "cmdline", "confirm"]
VISUAL_MODES = ("visual", "visual_line", "visual_block")
INDENT = "    "


class Buffer(Protocol):
    def line_count(self) -> int: ...
    def line(self, n: int) -> str:
        """Line ``n`` without its line break."""
        ...

    def line_start(self, n: int) -> int: ...
    def line_of(self, pos: int) -> int: ...
    def length(self) -> int: ...
    def eol(self) -> str: ...
    def text_range(self, a: int, b: int) -> str: ...
    def text(self) -> str: ...
    def caret(self) -> int: ...
    def set_caret(self, pos: int) -> None: ...
    def set_selection(self, anchor: int, caret: int) -> None: ...
    def set_selections(self, ranges: list[tuple[int, int]]) -> None:
        """Several selections (visual block: one per line)."""
        ...

    def replace(self, a: int, b: int, text: str) -> None: ...
    def visible(self) -> tuple[int, int] | None:
        """First and last visible line (None: unknown)."""
        ...


@dataclass
class Effects:
    """What one key asks the glue to do."""

    handled: bool = True
    commands: list[str] = field(default_factory=list)  # editor command ids, in order
    mode: Mode | None = None  # new mode, when it changed
    message: str | None = None
    scroll: tuple[str, int] | None = None  # ("top"|"center"|"bottom"|"lines"|"half"|"page", n)
    highlight: list[tuple[int, int]] | None = None  # search matches ([] clears, None: as is)
    show_text: tuple[str, str] | None = None  # (title, text) for a new tab (:reg, :g//p)
    open_path: str | None = None  # :e path
    goto: tuple[str, int, int] | None = None  # (buffer key, line, column; -1: first non-blank)
    failed: bool = False  # a motion / search / mark failed: a macro stops (Vim beeps)
    shell: ex.Shell | None = None  # a shell command to run in the background (:!, :r !)
    window: str | None = None  # go to another tab group: next prev left right up down …

    def fails(self) -> bool:
        return self.failed or bool(self.message and re.match(r"E\d+", self.message))


@dataclass
class Register:
    text: str = ""
    linewise: bool = False
    block: bool = False  # blockwise (visual block): one line of text per line of the block


class Registers:
    """``"`` (the last used), ``0`` (last yank), ``1`` to ``9`` (big deletes, shifted), ``-``
    (small delete), ``a`` to ``z`` (``A`` to ``Z`` append), ``_`` (black hole)."""

    def __init__(self) -> None:
        self.regs: dict[str, Register] = {}

    def get(self, name: str | None) -> Register:
        name = (name or '"').lower()
        return self.regs.get(name, Register())

    def put(
        self, name: str | None, text: str, linewise: bool, op: str, *, block: bool = False
    ) -> None:
        if name == "_":
            return
        reg = Register(text, linewise, block)
        if name and name.isalpha():
            if name.isupper() and name.lower() in self.regs:
                old = self.regs[name.lower()]
                sep = "" if old.linewise or not linewise else "\n"
                reg = Register(old.text + sep + text, old.linewise or linewise, old.block)
            self.regs[name.lower()] = reg
        elif op == "y":
            self.regs["0"] = reg
        elif linewise or block or "\n" in text:
            for i in range(9, 1, -1):
                if str(i - 1) in self.regs:
                    self.regs[str(i)] = self.regs[str(i - 1)]
            self.regs["1"] = reg
        else:
            self.regs["-"] = reg
        self.regs['"'] = reg


OPERATORS = ("d", "c", "y", ">", "<", "=", "g~", "gu", "gU", "g?", "gq", "gw", "!")
PREFIXES = frozenset(["g", "z", "Z", "<C-w>"])  # two-key commands
# CTRL-W window commands (:help CTRL-W) → (editor commands, tab group to go to). A Vim window is
# a tab group here; a split moves the tab into a new group (the editor shows a file once).
WINDOW_COMMANDS: dict[str, tuple[tuple[str, ...], str | None]] = {
    "s": (("view.split_down",), None), "S": (("view.split_down",), None),
    "v": (("view.split_right",), None), "o": (("view.unsplit_all",), None),
    "c": (("file.close",), None), "q": (("file.close",), None),
    "n": (("file.new", "view.split_down"), None),
    "w": ((), "next"), "W": ((), "prev"), "p": ((), "last"), "t": ((), "top"),
    "b": ((), "bottom"), "h": ((), "left"), "j": ((), "down"), "k": ((), "up"),
    "l": ((), "right"), "<Left>": ((), "left"), "<Down>": ((), "down"), "<Up>": ((), "up"),
    "<Right>": ((), "right"),
}  # fmt: skip
for _k in "svowpthjklqn":  # CTRL-W CTRL-S … do the same
    WINDOW_COMMANDS[f"<C-{_k}>"] = WINDOW_COMMANDS[_k]
# actions: complete commands without a motion
ACTIONS = frozenset(
    "x X D C s S Y p P J u i a I A o O ~ . v V <Del> <C-r> <C-a> <C-x> <C-e> <C-y> <C-d> "
    "<C-u> <C-f> <C-b> <PageUp> <PageDown> gp gP gJ gi gI zz zt zb z. z<CR> z- ZZ ZQ gv : "
    "& <C-o> <C-i> <Tab> g; g, R <C-v> <C-q>".split()
) | {f"<C-w>{k}" for k in WINDOW_COMMANDS}
CHAR_ACTIONS = frozenset("rmq@")
CHANGES = frozenset("x X D C s S p P J ~ <Del> <C-a> <C-x> gp gP gJ r o O i a I A gi gI R".split())


@dataclass
class Cmd:
    reg: str | None = None
    count: int | None = None
    op: str | None = None
    motion: str | None = None
    char: str | None = None
    obj: tuple[str, str] | None = None  # ("i"|"a", object)
    action: str | None = None
    doubled: bool = False  # dd, cc, >>, g~~ …


class Incomplete(Exception):
    pass


def parse(keys: list[str]) -> Cmd | None:
    """Parse a normal-mode command; None if invalid, :class:`Incomplete` if it needs more."""
    i = 0
    cmd = Cmd()

    def need(n: int = 1) -> None:
        if i + n > len(keys):
            raise Incomplete

    def count() -> int | None:
        nonlocal i
        digits = ""
        while i < len(keys) and keys[i].isdigit() and (keys[i] != "0" or digits):
            digits += keys[i]
            i += 1
        return int(digits) if digits else None

    def token() -> str:
        nonlocal i
        need()
        k = keys[i]
        i += 1
        if k in PREFIXES:
            need()
            k += keys[i]
            i += 1
        return k

    need()
    if keys[0] == '"':
        need(2)
        cmd.reg = keys[1]
        i = 2
    c1 = count()
    k = token()
    if k in OPERATORS:
        cmd.op = k
        c2 = count()
        cmd.count = c1 * c2 if c1 and c2 else (c1 or c2)
        k2 = token()
        if k2 == k or k2 == k[-1] or (k[0] == "g" and k2 == "g" + k[-1]):
            cmd.doubled = True
            return cmd
        if k2 in ("i", "a"):
            need()
            if keys[i] not in OBJECTS:
                return None
            cmd.obj = (k2, keys[i])
            return cmd
        return _motion_into(cmd, k2, keys, i)
    cmd.count = c1
    if k in ACTIONS:
        cmd.action = k
        return cmd
    if k in CHAR_ACTIONS:
        need()
        cmd.action, cmd.char = k, keys[i]
        return cmd
    return _motion_into(cmd, k, keys, i)


VISUAL_ACTIONS = frozenset(
    "d x X D y Y c s C S R > < ~ u U J p P o O v V = <Del> g~ gu gU g? gq gw gv : I A "
    "<C-v> <C-q> !".split()
)


def parse_visual(keys: list[str]) -> Cmd | None:
    """Visual mode: an operator acts on the selection at once; ``i``/``a`` + object extends
    the selection to a text object; motions move the cursor."""
    i = 0
    cmd = Cmd()
    if not keys:
        raise Incomplete
    if keys[0] == '"':
        if len(keys) < 2:
            raise Incomplete
        cmd.reg, i = keys[1], 2
    digits = ""
    while i < len(keys) and keys[i].isdigit() and (keys[i] != "0" or digits):
        digits += keys[i]
        i += 1
    cmd.count = int(digits) if digits else None
    if i >= len(keys):
        raise Incomplete
    k = keys[i]
    i += 1
    if k in PREFIXES:
        if i >= len(keys):
            raise Incomplete
        k += keys[i]
        i += 1
    if k in ("i", "a"):
        if i >= len(keys):
            raise Incomplete
        if keys[i] not in OBJECTS:
            return None
        cmd.obj = (k, keys[i])
        return cmd
    if k == "r":
        if i >= len(keys):
            raise Incomplete
        cmd.action, cmd.char = "r", keys[i]
        return cmd
    if k in VISUAL_ACTIONS:
        cmd.action = k
        return cmd
    return _motion_into(cmd, k, keys, i)


SEARCH_MOTIONS = frozenset(["n", "N", "*", "#", "g*", "g#"])
MARK_MOTIONS = frozenset("'`")
# motions that are jumps: the position before them goes to the jumplist and the ' mark
JUMPS = frozenset("G gg / ? n N * # g* g# % ( ) { } H M L ' `".split())
MACRO_DEPTH = 100


def _motion_into(cmd: Cmd, k: str, keys: list[str], i: int) -> Cmd | None:
    if k in ("/", "?"):  # the pattern is typed into the command's keys, up to <CR>
        try:
            end = keys.index("<CR>", i)
        except ValueError:
            raise Incomplete from None
        cmd.motion, cmd.char = k, "".join(keys[i:end])
        return cmd
    if k in SEARCH_MOTIONS:
        cmd.motion = k
        return cmd
    if k in CHAR_MOTIONS or k in MARK_MOTIONS:
        if i >= len(keys):
            raise Incomplete
        cmd.motion, cmd.char = k, keys[i]
        return cmd
    if k in MOTIONS or k in (";", ","):
        cmd.motion = k
        return cmd
    return None


class Tracked:
    """A :class:`Buffer` that tells the engine about every replace (marks move with it)."""

    def __init__(self, buf: Buffer, eng: Engine) -> None:
        self._buf = buf
        self._eng = eng
        self.first: int | None = None  # offsets of the command's edits: earliest start,
        self.last = 0  # the latest start
        self.end = 0  # and the latest end

    # -- the rest of Buffer, as the wrapped buffer has it
    def line_count(self) -> int:
        return self._buf.line_count()

    def line(self, n: int) -> str:
        return self._buf.line(n)

    def line_start(self, n: int) -> int:
        return self._buf.line_start(n)

    def line_of(self, pos: int) -> int:
        return self._buf.line_of(pos)

    def length(self) -> int:
        return self._buf.length()

    def eol(self) -> str:
        return self._buf.eol()

    def text_range(self, a: int, b: int) -> str:
        return self._buf.text_range(a, b)

    def text(self) -> str:
        return self._buf.text()

    def caret(self) -> int:
        return self._buf.caret()

    def set_caret(self, pos: int) -> None:
        self._buf.set_caret(pos)

    def set_selection(self, anchor: int, caret: int) -> None:
        self._buf.set_selection(anchor, caret)

    def set_selections(self, ranges: list[tuple[int, int]]) -> None:
        self._buf.set_selections(ranges)

    def visible(self) -> tuple[int, int] | None:
        return self._buf.visible()

    def replace(self, a: int, b: int, text: str) -> None:
        buf = self._buf
        la, lb = buf.line_of(a), buf.line_of(b)
        whole = lb > la and a == buf.line_start(la) and b == buf.line_start(lb)
        breaks = text.count("\n") or text.count("\r")
        buf.replace(a, b, text)
        self._eng._edits += 1
        self._eng._moved(Edit(la, lb, breaks - (lb - la), whole))
        # a linewise put after a line inserts "\nlines": the change starts after the break
        lead = 2 if text.startswith("\r\n") else 1 if text[:1] in ("\n", "\r") else 0
        start = a + lead if lead < len(text) else a
        self.first = start if self.first is None else min(self.first, start)
        self.last, self.end = start, a + len(text)


class TextBuffer:
    """A :class:`Buffer` on a string (the vimrc runs on one: it has no editor view)."""

    def __init__(self, text: str = "") -> None:
        self.content = text
        self.pos = 0

    def line_count(self) -> int:
        return self.content.count("\n") + 1

    def line(self, n: int) -> str:
        return self.content.split("\n")[n]

    def line_start(self, n: int) -> int:
        return sum(len(s) + 1 for s in self.content.split("\n")[:n])

    def line_of(self, pos: int) -> int:
        return self.content[:pos].count("\n")

    def length(self) -> int:
        return len(self.content)

    def eol(self) -> str:
        return "\n"

    def text_range(self, a: int, b: int) -> str:
        return self.content[a:b]

    def text(self) -> str:
        return self.content

    def caret(self) -> int:
        return self.pos

    def set_caret(self, pos: int) -> None:
        self.pos = pos

    def set_selection(self, anchor: int, caret: int) -> None:
        self.pos = caret

    def set_selections(self, ranges: list[tuple[int, int]]) -> None:
        if ranges:
            self.pos = ranges[-1][1]

    def replace(self, a: int, b: int, text: str) -> None:
        self.content = self.content[:a] + text + self.content[b:]

    def visible(self) -> tuple[int, int] | None:
        return None


class Shared:
    """State Vim keeps for the whole editor, not per buffer: registers, the last search and
    substitute, histories, options, the last ``f``/``t``, the search highlight."""

    def __init__(self) -> None:
        self.registers = Registers()
        self.options: dict[str, bool | int] = {
            "ignorecase": True, "smartcase": True, "wrapscan": True, "hlsearch": True,
            "incsearch": True, "textwidth": 79,
        }  # fmt: skip
        self.hl_on = False
        self.last_search: tuple[str, bool] | None = None  # (pattern, forward)
        self.last_substitute: tuple[str, str, str] | None = None  # (pattern, replacement, flags)
        self.last_find: tuple[str, str] | None = None  # (f/F/t/T, char) for ; and ,
        self.search_history: list[str] = []
        self.ex_history: list[str] = []
        self.global_marks: dict[str, Spot] = {}  # A-Z
        self.jumps = JumpList()
        self.recording: str | None = None  # the register a macro is being recorded into
        self.macro: list[str] = []  # the keys recorded so far
        self.last_macro: str | None = None  # for @@
        self.last_shell: str | None = None  # the last :! command (! in the next one)
        self.maps = Maps()  # :map, :nnoremap … and <Leader>


def _shared(name: str) -> property:
    return property(
        lambda self: getattr(self.shared, name),
        lambda self, value: setattr(self.shared, name, value),
    )


@dataclass
class Change:
    """What ``.`` repeats: the command's keys and the text its insert typed."""

    keys: list[str]
    count: int | None
    inserted: str | None = None
    replace: bool = False  # R: the text overwrote as many characters


class Engine:
    registers = _shared("registers")
    options = _shared("options")
    hl_on = _shared("hl_on")
    last_search = _shared("last_search")
    last_substitute = _shared("last_substitute")
    last_find = _shared("last_find")
    search_history = _shared("search_history")
    ex_history = _shared("ex_history")
    recording = _shared("recording")

    def __init__(self, indent: str = INDENT, shared: Shared | None = None) -> None:
        self.shared = shared or Shared()
        self.mode: Mode = "normal"
        self.keys: list[str] = []  # the unfinished command
        self.curswant: int | None = None  # wanted column for j / k (-1: end of line)
        self.indent = indent
        self.last_change: Change | None = None
        self.vanchor: Pos = (0, 0)  # visual mode: the other end of the selection
        self.vcursor: Pos = (0, 0)  # visual mode: the cursor
        self.last_visual: tuple[Mode, Pos, Pos] | None = None  # for gv
        self._insert_start: tuple[int, int] | None = None  # (offset, buffer length)
        self._pending_change: Change | None = None  # a change waiting for its insert text
        self._replaying = False
        # search and the command line
        self.cmdline = ""  # the ":" line while in cmdline mode
        self._cmd_prev: Mode = "normal"
        self._hist_index: int | None = None
        self._hist_prefix = ""
        self._note: str | None = None  # a message from a motion (search wrapped …)
        # marks and macros
        self.buffer_key = ""  # names this buffer in global marks and the jumplist
        self.marks = Marks()
        self._depth = 0  # feed() nesting: only the outermost call records and tracks
        self._macro_level = 0
        self._last_insert_text: str | None = None
        self._edits = 0  # replaces through Tracked
        self._insert_edits = 0  # _edits when insert mode began
        self.replace_mode = False  # R: insert mode overwrites (the editor's overtype)
        # visual block I / A / c: (lines below the first, column or -1 for the line end, pad)
        self._block_insert: tuple[list[int], int, bool] | None = None
        self.confirm: ex.Confirm | None = None  # :s///c waiting for y / n / a / q / l
        # mappings: keys typed that may still become a longer mapping's lhs; no-remap depth
        self._typeahead: list[str] = []
        self._no_maps = 0
        self._map_depth = 0

    # -- positions ----------------------------------------------------------------------------
    @staticmethod
    def off(buf: Buffer, p: Pos) -> int:
        return buf.line_start(p[0]) + p[1]

    @staticmethod
    def pos(buf: Buffer, offset: int) -> Pos:
        line = buf.line_of(offset)
        return line, offset - buf.line_start(line)

    def cursor(self, buf: Buffer) -> Pos:
        if self.mode in VISUAL_MODES:
            return self.vcursor
        return self.pos(buf, buf.caret())

    def goto(self, buf: Buffer, p: Pos, *, normal: bool = True) -> None:
        line = max(0, min(p[0], buf.line_count() - 1))
        text = buf.line(line)
        limit = max(len(text) - 1, 0) if normal else len(text)
        buf.set_caret(buf.line_start(line) + max(0, min(p[1], limit)))

    def clamp(self, buf: Buffer) -> None:
        """Normal mode: the caret is on a character, never after the last one."""
        if self.mode == "normal":
            self.goto(buf, self.pos(buf, buf.caret()))

    @property
    def pending(self) -> str:
        return "".join(self.keys + self._typeahead)

    def reset(self) -> None:
        self.keys = []
        self._typeahead = []

    # -- entry --------------------------------------------------------------------------------
    def feed(self, key: str, buf: Buffer) -> Effects:
        """One key. Nested calls (``.``, ``:normal``, macros) go straight to the grammar; the
        outermost one tracks edits for the marks and records the key into a macro."""
        if self._depth:
            return self._feed(key, buf)
        tracked = Tracked(buf, self)
        self._depth += 1
        try:
            eff = self._macro_key(key, tracked)
        finally:
            self._depth -= 1
        if tracked.first is not None:
            self._changed(buf, tracked)
        return eff

    def _feed(self, key: str, buf: Buffer) -> Effects:
        if self.mode == "insert":
            return self._insert_key(key, buf)
        if self.mode == "cmdline":
            return self._cmdline_key(key, buf)
        if self.mode == "confirm":
            return ex.confirm_key(self, key, buf)
        if self._maps_apply():
            return self._map_key(key, buf)
        return self._command_key(key, buf)

    def _command_key(self, key: str, buf: Buffer) -> Effects:
        """A key of a normal or visual mode command (after mappings)."""
        if self.keys and self.in_search():
            edited = self._search_input_key(key)
            if edited is not None:
                return edited
        if key == "<Esc>" and not self.keys:
            if self.mode in VISUAL_MODES:
                return self._leave_visual(buf)
            return Effects()
        if key == "<Esc>":
            self.reset()
            return Effects()
        self.keys.append(key)
        visual = self.mode in VISUAL_MODES
        try:
            cmd = parse_visual(self.keys) if visual else parse(self.keys)
        except Incomplete:
            return Effects()
        keys, self.keys = self.keys, []
        if cmd is None:
            return Effects(handled=False, message=f"{''.join(keys)!r} is not supported yet")
        self._note = None
        if cmd.motion in ("/", "?"):
            _remember(self.search_history, cmd.char or "")
        if self.mode in VISUAL_MODES:
            eff = self._visual(cmd, keys, buf)
        else:
            eff = self._normal(cmd, keys, buf)
        if self._note and not eff.message:
            eff.message = self._note
        if eff.highlight is None and self.hl_on and cmd.motion in ("/", "?", *SEARCH_MOTIONS):
            eff.highlight = self.search_highlights(buf)
        return eff

    # -- mappings -----------------------------------------------------------------------------
    def _maps_apply(self) -> bool:
        if self._no_maps or self.mode not in ("normal", *VISUAL_MODES):
            return False
        if not any(self.shared.maps.tables.values()):
            return False
        return not (self.keys and (self.in_search() or self._awaits_char()))

    def _awaits_char(self) -> bool:
        """The next key is an argument (``f`` / ``r`` / ``m`` / ``"`` …, the second key of
        ``g`` / ``z`` / ``Z``, a text object's letter): it is never mapped."""
        ks = self.keys
        last = ks[-1]
        if ks == ['"'] or last in PREFIXES:
            return True
        if last in ("f", "F", "t", "T", "r", "m", "q", "@", "'", "`"):
            return True
        return last in ("i", "a") and self._map_mode() == "o"

    def _map_mode(self) -> MapMode:
        if self.mode in VISUAL_MODES:
            return "x"
        ks = self.keys
        i = 2 if ks[:1] == ['"'] else 0
        while i < len(ks) and ks[i].isdigit():
            i += 1
        size = 2 if i < len(ks) and ks[i] in PREFIXES else 1
        token = "".join(ks[i : i + size])
        return "o" if token in OPERATORS else "n"

    def _map_key(self, key: str, buf: Buffer) -> Effects:
        seq = [*self._typeahead, key]
        kind, lhs, mapping = self.shared.maps.lookup(self._map_mode(), seq)
        if kind == "wait":
            self._typeahead = seq
            return Effects()
        self._typeahead = []
        if kind == "none" or mapping is None:
            effs = [self._unmapped(seq[0], buf)]  # the first key as it is, the rest again
            effs += [self._feed(k, buf) for k in seq[1:]]
            return _merge(effs)
        effs = [self._run_map(lhs, mapping, buf)]
        effs += [self._feed(k, buf) for k in seq[len(lhs) :]]
        return _merge(effs)

    def _unmapped(self, key: str, buf: Buffer) -> Effects:
        self._no_maps += 1
        try:
            return self._command_key(key, buf)
        finally:
            self._no_maps -= 1

    def _run_map(self, lhs: tuple[str, ...], mapping: Mapping, buf: Buffer) -> Effects:
        if self._map_depth >= MAP_DEPTH:
            self.reset()
            return Effects(message="E223: Recursive mapping", failed=True)
        rhs = list(mapping.rhs)
        # :map ab abc — a rhs starting with its lhs does not map that part again
        raw = len(lhs) if not mapping.noremap and tuple(rhs[: len(lhs)]) == lhs else 0
        effs: list[Effects] = []
        self._map_depth += 1
        try:
            for i, k in enumerate(rhs):
                plain = mapping.noremap or i < raw
                self._no_maps += plain
                try:
                    eff = self._type_key(k, buf)
                finally:
                    self._no_maps -= plain
                if eff is not None:
                    effs.append(eff)
                    if eff.message == "E223: Recursive mapping":
                        break
        finally:
            self._map_depth -= 1
        return _merge(effs)

    def _type_key(self, k: str, buf: Buffer) -> Effects | None:
        """One key as if typed: in insert mode the engine types the text itself (the editor
        would); otherwise the key goes to the engine (None: text was typed)."""
        if self.mode == "insert" and k not in ("<Esc>", "<C-c>"):
            at = buf.caret()
            if k == "<CR>":
                buf.replace(at, at, buf.eol())
                buf.set_caret(at + len(buf.eol()))
            elif k == "<BS>":
                if at > 0:
                    buf.replace(at - 1, at, "")
                    buf.set_caret(at - 1)
            elif len(k) == 1:
                line = buf.line_of(at)
                end = buf.line_start(line) + len(buf.line(line))
                buf.replace(at, at + 1 if self.replace_mode and at < end else at, k)
                buf.set_caret(at + 1)
            return None
        return self.feed(k, buf)

    def push_no_maps(self, on: bool, *, pop: bool = False) -> None:
        """``:normal!``: keys typed without mappings (``pop``: the end of it)."""
        if on:
            self._no_maps += -1 if pop else 1

    def source_text(self, text: str, buf: Buffer | None = None) -> list[str]:
        """A vimrc / ``:source``: every line is an Ex command (``"`` starts a comment line).
        The lines that failed, with their messages."""
        buf = buf if buf is not None else TextBuffer()
        errors: list[str] = []
        for n, raw in enumerate(text.splitlines(), 1):
            line = raw.lstrip()  # trailing blanks belong to a mapping's rhs
            if not line.strip() or line.startswith('"'):
                continue
            eff = ex.run(self, buf, line.lstrip(": \t"))
            msg = eff.message or ""
            if re.match(r"E\d+", msg) or "not supported" in msg or ":let is" in msg:
                errors.append(f"line {n}: {line}\n    {msg}")
            if self.mode == "confirm":
                ex.confirm_key(self, "<Esc>", buf)
            if self.mode != "normal":
                self.mode, self.cmdline = "normal", ""
            self.reset()
        return errors

    # -- insert mode --------------------------------------------------------------------------
    def _insert_key(self, key: str, buf: Buffer) -> Effects:
        if key in ("<Esc>", "<C-c>"):
            return self._leave_insert(buf)
        return Effects(handled=False)

    def enter_insert(self, buf: Buffer, change: Change | None = None) -> Effects:
        self.mode = "insert"
        self.reset()
        self._insert_start = (buf.caret(), buf.length())
        self._insert_edits = self._edits
        self._pending_change = change
        return Effects(mode="insert")

    def _leave_insert(self, buf: Buffer) -> Effects:
        caret = buf.caret()
        self._last_insert_text = None
        replacing, self.replace_mode = self.replace_mode, False
        if replacing and self._insert_start is not None:
            start = self._insert_start[0]
            if caret >= start:  # R: what was typed is what lies before the caret
                self._last_insert_text = buf.text_range(start, caret)
                if self._last_insert_text:
                    self.marks.note_change(self.pos(buf, max(caret - 1, start)))
            if self._pending_change is not None:
                self._pending_change.replace = True
        elif self._insert_start is not None:
            start, length = self._insert_start
            typed = caret - start
            # plain typing (no edits elsewhere): the inserted text is what lies before the caret
            if typed >= 0 and buf.length() - length == typed:
                self._last_insert_text = text = buf.text_range(start, caret)
                if text and self._edits == self._insert_edits:  # typed by the editor
                    line = buf.line_of(start)
                    breaks = text.count("\n") or text.count("\r")
                    self._moved(Edit(line, line, breaks, False))
                    self.marks.note_change(self.pos(buf, max(caret - 1, start)))
        if self._pending_change is not None:
            self._pending_change.inserted = self._last_insert_text
            if not self._replaying:
                self.last_change = self._pending_change
        self._pending_change = None
        self._insert_start = None
        block, self._block_insert = self._block_insert, None
        text = self._last_insert_text
        if block is not None and text and "\n" not in text and "\r" not in text:
            self._block_replicate(buf, block, text)
        self.mode = "normal"
        line, col = self.pos(buf, caret)
        self.marks.local["^"] = (line, col)
        self.goto(buf, (line, col - 1))
        self.curswant = None
        return Effects(mode="normal")

    # -- normal mode --------------------------------------------------------------------------
    def _normal(self, cmd: Cmd, keys: list[str], buf: Buffer) -> Effects:
        cur = self.cursor(buf)
        if cmd.op is not None:
            span = self._op_span(cmd, cur, buf)
            if span is None:
                return Effects(failed=True)
            if cmd.op == "!":  # !{motion}: the command line with the lines' range (:.,.+2!)
                first, last = buf.line_of(span[0]), buf.line_of(max(span[0], span[1] - 1))
                self.goto(buf, (first, cur[1] if first == cur[0] else 0))
                rng = "." if last == first else f".,.+{last - first}"
                return self.enter_cmdline(buf, rng + "!")
            eff = self._apply_op(cmd.op, cmd.reg, span, buf, count=1)
            if cmd.op not in ("y",):
                self._record(cmd, keys, eff)
            return eff
        if cmd.motion is not None:
            if cmd.motion in MARK_MOTIONS:
                return self._mark_jump(cmd, cur, buf)
            t = self._motion(cmd, cur, buf)
            if t is None:
                return Effects(failed=True)
            if cmd.motion in JUMPS:
                self.push_jump(cur)
            if not t.keep_want:
                self.curswant = None
            elif cmd.motion in ("$", "<End>"):
                self.curswant = -1
            elif self.curswant is None:
                self.curswant = cur[1]
            self.goto(buf, t.pos)
            return Effects()
        eff = self._action(cmd, cur, buf)
        if cmd.action in CHANGES or (cmd.action == "r"):
            self._record(cmd, keys, eff)
        return eff

    def _record(self, cmd: Cmd, keys: list[str], eff: Effects) -> None:
        if self._replaying:
            return
        change = Change(_strip_count(keys), cmd.count)
        if eff.mode == "insert":
            self._pending_change = change  # completed when insert mode ends
        else:
            self.last_change = change

    def _motion(self, cmd: Cmd, cur: Pos, buf: Buffer) -> Target | None:
        if cmd.motion in ("/", "?", *SEARCH_MOTIONS):
            return self._search_motion(cmd, cur, buf)
        name, char = cmd.motion or "", cmd.char
        repeat = False
        if name in (";", ","):
            if self.last_find is None:
                return None
            kind, char = self.last_find
            if name == ",":
                kind = {"f": "F", "F": "f", "t": "T", "T": "t"}[kind]
            name, repeat = kind, True
        elif name in CHAR_MOTIONS and char:
            self.last_find = (name, char)
        if name in MARK_MOTIONS:
            spot = self.get_mark(char or "")
            if spot is None or spot[0] != self.buffer_key:
                return None
            line = max(0, min(spot[1][0], buf.line_count() - 1))
            if name == "'":
                return Target((line, first_nonblank(buf.line(line))), "linewise")
            return Target((line, spot[1][1]), "exclusive")
        n = cmd.count or 1
        if name in CHAR_MOTIONS and char:
            text = buf.line(cur[0])
            col = find_in_line(text, cur[1], char, n, name, repeat=repeat)
            if col is None:
                return None
            return Target((cur[0], col), "inclusive" if name in ("f", "t") else "exclusive")
        ctx = MotionCtx(buf, cur, n, cmd.count is not None, char, self.curswant, buf.visible())
        return motion(name, ctx)

    def _op_span(self, cmd: Cmd, cur: Pos, buf: Buffer) -> tuple[int, int, bool] | None:
        """The operator's range as offsets ``[a, b)`` and whether it is linewise."""
        n = cmd.count or 1
        last = buf.line_count() - 1
        if cmd.doubled:
            return self._line_range(buf, cur[0], min(cur[0] + n - 1, last))
        if cmd.obj is not None:
            span = text_object(cmd.obj[0], cmd.obj[1], buf, cur, n)
            if span is None:
                return None
            if span.linewise:
                return self._line_range(buf, span.start[0], span.end[0])
            return self.off(buf, span.start), self.off(buf, span.end), False
        mcmd = cmd
        if cmd.op == "c" and cmd.motion in ("w", "W"):
            text = buf.line(cur[0])
            if cur[1] < len(text) and not text[cur[1]].isspace():
                mcmd = Cmd(count=cmd.count, motion="e" if cmd.motion == "w" else "E")  # cw = ce
        t = self._motion(mcmd, cur, buf)
        if t is None:
            return None
        a, b = sorted([cur, t.pos])
        if t.kind == "linewise":
            return self._line_range(buf, a[0], b[0])
        if t.kind == "inclusive":
            b = (b[0], min(b[1] + 1, len(buf.line(b[0]))))
        elif b[1] == 0 and b[0] > a[0] and mcmd.motion not in ("<BS>", "h"):
            # :help exclusive-linewise — an exclusive motion ending in column 0
            if a[1] <= first_nonblank(buf.line(a[0])):
                return self._line_range(buf, a[0], b[0] - 1)
            b = (b[0] - 1, len(buf.line(b[0] - 1)))
        return self.off(buf, a), self.off(buf, b), False

    def _line_range(self, buf: Buffer, first: int, last_line: int) -> tuple[int, int, bool]:
        a = buf.line_start(first)
        b = buf.line_start(last_line + 1) if last_line + 1 < buf.line_count() else buf.length()
        return a, b, True

    # -- operators ----------------------------------------------------------------------------
    def _apply_op(
        self, op: str, reg: str | None, span: tuple[int, int, bool], buf: Buffer, count: int
    ) -> Effects:
        a, b, linewise = span
        eol = buf.eol()
        first, last_line = buf.line_of(a), buf.line_of(max(a, b - 1)) if b > a else buf.line_of(a)
        text = buf.text_range(a, b)
        if linewise and not text.endswith(("\n", "\r")):
            text += eol  # the last line of the buffer: yanked / deleted as a full line
        if op == "y":
            self.registers.put(reg, text, linewise, "y")
            if not linewise:
                self.goto(buf, self.pos(buf, a))
            return Effects(message=_yank_message(text, linewise))
        if op == "d":
            self.registers.put(reg, text, linewise, "d")
            if linewise:
                ra, rb = a, b
                if b >= buf.length() and first > 0:  # the last lines: their break before them
                    ra = buf.line_start(first - 1) + len(buf.line(first - 1))
                buf.replace(ra, rb, "")
                target = min(first, buf.line_count() - 1)
                self.goto(buf, (target, first_nonblank(buf.line(target))))
            else:
                buf.replace(a, b, "")
                self.goto(buf, self.pos(buf, a))
            return Effects()
        if op == "c":
            self.registers.put(reg, text, linewise, "d")
            if linewise:
                indent = buf.line(first)[: first_nonblank(buf.line(first))]
                end = buf.line_start(last_line) + len(buf.line(last_line))
                buf.replace(a, end, indent)
                buf.set_caret(a + len(indent))
            else:
                buf.replace(a, b, "")
                buf.set_caret(a)
            return self.enter_insert(buf)
        if op in (">", "<"):
            for line in range(first, last_line + 1):
                self._shift(buf, line, op, count)
            self.goto(buf, (first, first_nonblank(buf.line(first))))
            return Effects()
        if op in ("g~", "gu", "gU", "g?"):
            buf.replace(a, b, _transform(op, buf.text_range(a, b)))
            self.goto(buf, self.pos(buf, a))
            return Effects()
        if op == "=":
            buf.set_selection(a, b)
            return Effects(commands=["lsp.format_selection"])
        if op in ("gq", "gw"):
            cur = self.cursor(buf)
            width = int(self.options.get("textwidth", 79) or 79)
            lines = [buf.line(i) for i in range(first, last_line + 1)]
            out = format_lines(lines, width)
            ra = buf.line_start(first)
            rb = buf.line_start(last_line) + len(buf.line(last_line))
            buf.replace(ra, rb, buf.eol().join(out))
            if op == "gw":
                self.goto(buf, cur)
            else:
                end = first + len(out) - 1
                self.goto(buf, (end, first_nonblank(buf.line(end))))
            return Effects()
        return Effects(handled=False)

    def _shift(self, buf: Buffer, line: int, op: str, count: int) -> None:
        text = buf.line(line)
        start = buf.line_start(line)
        if op == ">":
            if text.strip():
                buf.replace(start, start, self.indent * count)
            return
        lead = text[: first_nonblank(text)]
        width = len(self.indent.expandtabs()) * count
        remove = 0
        cols = 0
        for ch in lead:
            if cols >= width:
                break
            cols += 4 if ch == "\t" else 1
            remove += 1
        buf.replace(start, start + remove, "")

    # -- actions ------------------------------------------------------------------------------
    def _action(self, cmd: Cmd, cur: Pos, buf: Buffer) -> Effects:
        act, n, reg = cmd.action or "", cmd.count or 1, cmd.reg
        line, col = cur
        text = buf.line(line)
        start = buf.line_start(line)
        eol = buf.eol()
        self.curswant = None
        aliases = {
            "x": ("d", "l"),
            "<Del>": ("d", "l"),
            "X": ("d", "h"),
            "D": ("d", "$"),
            "C": ("c", "$"),
            "s": ("c", "l"),
            "Y": ("y", None),
            "S": ("c", None),
        }
        if act.startswith("<C-w>"):
            return self.window_command(act[len("<C-w>") :])
        if act in aliases:
            op, mot = aliases[act]
            sub = Cmd(reg=reg, count=cmd.count, op=op, motion=mot, doubled=mot is None)
            if act in ("x", "<Del>", "s") and not text:
                return self.enter_insert(buf) if act == "s" else Effects()
            span = self._op_span(sub, cur, buf)
            if span is None:
                return self.enter_insert(buf) if op == "c" else Effects()
            return self._apply_op(op, reg, span, buf, 1)
        if act in ("i", "a", "I", "A", "gi", "gI"):
            if act == "a":
                buf.set_caret(start + min(col + 1, len(text)))
            elif act == "I":
                buf.set_caret(start + first_nonblank(text))
            elif act == "gI":
                buf.set_caret(start)
            elif act == "A":
                buf.set_caret(start + len(text))
            return self.enter_insert(buf)
        if act in ("o", "O"):
            indent = text[: first_nonblank(text)]
            if act == "o":
                at = start + len(text)
                buf.replace(at, at, eol + indent)
                buf.set_caret(at + len(eol) + len(indent))
            else:
                buf.replace(start, start, indent + eol)
                buf.set_caret(start + len(indent))
            return self.enter_insert(buf)
        if act in ("J", "gJ"):
            for _ in range(max(n - 1, 1)):
                if line >= buf.line_count() - 1:
                    break
                cur_text, nxt = buf.line(line), buf.line(line + 1)
                a = buf.line_start(line) + len(cur_text)
                if act == "gJ":
                    buf.replace(a, buf.line_start(line + 1), "")
                    continue
                b = buf.line_start(line + 1) + first_nonblank(nxt)
                sep = "" if not nxt.strip() or nxt.lstrip().startswith(")") else " "
                if cur_text.endswith((" ", "\t")) or not cur_text:
                    sep = ""
                buf.replace(a, b, sep)
                buf.set_caret(a)
            return Effects()
        if act in ("p", "P", "gp", "gP"):
            return self._put(act, reg, n, cur, buf)
        if act == "r" and cmd.char:
            if col + n > len(text):
                return Effects()
            ch = cmd.char
            if ch == "<CR>":
                buf.replace(start + col, start + col + n, eol)
                self.goto(buf, (line + 1, 0))
                return Effects()
            if len(ch) != 1:
                return Effects()
            buf.replace(start + col, start + col + n, ch * n)
            self.goto(buf, (line, col + n - 1))
            return Effects()
        if act == "~":
            if not text:
                return Effects()
            end = min(col + n, len(text))
            buf.replace(start + col, start + end, text[col:end].swapcase())
            self.goto(buf, (line, end))
            return Effects()
        if act in ("<C-a>", "<C-x>"):
            return self._increment(buf, cur, n if act == "<C-a>" else -n)
        if act == "u":
            return Effects(commands=["editor.undo"] * n)
        if act == "<C-r>":
            return Effects(commands=["editor.redo"] * n)
        if act == ".":
            return self._repeat(cmd, buf)
        if act in ("v", "V"):
            return self._enter_visual(buf, cur, "visual" if act == "v" else "visual_line")
        if act == "gv" and self.last_visual:
            mode, anchor, cursor = self.last_visual
            self.vanchor = anchor
            return self._enter_visual(buf, cursor, mode, anchor=anchor)
        if act == "m":
            return self.set_mark(cmd.char or "", cur)
        if act == "q":
            return self._start_recording(cmd.char or "")
        if act == "R":
            eff = self.enter_insert(buf)
            self.replace_mode = True
            return eff
        if act in ("<C-v>", "<C-q>"):
            return self._enter_visual(buf, cur, "visual_block")
        if act == "@":
            return self._run_macro(cmd.char or "", n, buf)
        if act == "<C-o>":
            return self._go_spot(self.shared.jumps.older((self.buffer_key, cur), n), buf)
        if act in ("<C-i>", "<Tab>"):
            return self._go_spot(self.shared.jumps.newer(n), buf)
        if act in ("g;", "g,"):
            p = self.marks.walk_changes(-n if act == "g;" else n)
            if p is None:
                return Effects(message="E662: At start of changelist" if act == "g;" else
                               "E663: At end of changelist")  # fmt: skip
            self.goto(buf, p)
            return Effects()
        if act == ":":
            return self.enter_cmdline(buf, f".,.+{n - 1}" if cmd.count and n > 1 else "")
        if act == "&":
            return ex.run(self, buf, "&")
        scroll = {
            "zz": ("center", 0),
            "z.": ("center", 0),
            "zt": ("top", 0),
            "z<CR>": ("top", 0),
            "zb": ("bottom", 0),
            "z-": ("bottom", 0),
            "<C-e>": ("lines", n),
            "<C-y>": ("lines", -n),
            "<C-d>": ("half", n),
            "<C-u>": ("half", -n),
            "<C-f>": ("page", n),
            "<PageDown>": ("page", n),
            "<C-b>": ("page", -n),
            "<PageUp>": ("page", -n),
        }
        if act in scroll:
            return Effects(scroll=scroll[act])
        if act == "ZZ":
            return Effects(commands=["file.save", "file.close"])
        if act == "ZQ":
            return Effects(commands=["file.close"])
        return Effects(handled=False, message=f"{act!r} is not supported yet")

    def _put(self, act: str, reg: str | None, n: int, cur: Pos, buf: Buffer) -> Effects:
        r = self.registers.get(reg)
        if not r.text:
            return Effects(message=f"register {reg or chr(34)} is empty")
        line, col = cur
        text = buf.line(line)
        start = buf.line_start(line)
        after = act in ("p", "gp")
        if r.block:  # one part per line, from the cursor's column down
            parts = r.text.split("\n")
            width = max(len(p) for p in parts)
            at_col = min(col + 1, len(text)) if after and text else col
            eol = buf.eol()
            for i, part in enumerate(parts):
                target = line + i
                if target >= buf.line_count():
                    end = buf.length()
                    buf.replace(end, end, eol)
                piece = part.ljust(width) * n
                rest = len(buf.line(target)) > at_col
                at = _pad_to(buf, target, at_col)
                buf.replace(at, at, piece if rest else piece.rstrip())
            self.goto(buf, (line, at_col))
            return Effects()
        if r.linewise:
            block = r.text * n
            last = buf.line_count() - 1
            if after and line == last:
                eol = buf.eol()
                at = start + len(text)
                body = block[: -len(eol)] if block.endswith(eol) else block.rstrip("\r\n")
                buf.replace(at, at, eol + body)
                target = line + 1
            else:
                at = buf.line_start(line + 1) if after else start
                buf.replace(at, at, block)
                target = line + 1 if after else line
            end_line = target + block.count("\n")
            if act in ("gp", "gP"):
                self.goto(buf, (min(end_line, buf.line_count() - 1), 0))
            else:
                self.goto(buf, (target, first_nonblank(buf.line(target))))
            return Effects()
        block = r.text * n
        at = start + (min(col + 1, len(text)) if after else col)
        buf.replace(at, at, block)
        if act in ("gp", "gP"):
            buf.set_caret(at + len(block))
        else:
            buf.set_caret(at + len(block) - 1)
        return Effects()

    def _increment(self, buf: Buffer, cur: Pos, delta: int) -> Effects:
        import re

        line, col = cur
        text = buf.line(line)
        for m in re.finditer(r"-?\d+", text):
            if m.end() > col:
                value = int(m.group()) + delta
                start = buf.line_start(line)
                buf.replace(start + m.start(), start + m.end(), str(value))
                self.goto(buf, (line, m.start() + len(str(value)) - 1))
                return Effects()
        return Effects()

    def _repeat(self, cmd: Cmd, buf: Buffer) -> Effects:
        change = self.last_change
        if change is None:
            return Effects()
        count = cmd.count or change.count
        body = change.keys
        reg = body[:2] if len(body) >= 2 and body[0] == '"' else []
        keys = reg + ([*str(count)] if count else []) + body[len(reg) :]
        self._replaying = True
        self._no_maps += 1  # the keys were recorded after mappings
        try:
            eff = Effects()
            for k in keys:
                eff = self.feed(k, buf)
            if self.mode == "insert":
                if change.inserted:
                    at = buf.caret()
                    end = at
                    if self.replace_mode:  # R: overwrite, not past the line's end
                        line = buf.line_of(at)
                        end = min(
                            at + len(change.inserted), buf.line_start(line) + len(buf.line(line))
                        )
                    buf.replace(at, end, change.inserted)
                    buf.set_caret(at + len(change.inserted))
                eff = self._leave_insert(buf)
        finally:
            self._replaying = False
            self._no_maps -= 1
        eff.mode = None  # the mode did not change in the end
        return eff

    # -- search -------------------------------------------------------------------------------
    def compile(self, pattern: str) -> re.Pattern[str]:
        return compile_pattern(
            pattern, ignorecase=self.options["ignorecase"], smartcase=self.options["smartcase"]
        ).regex

    def in_search(self) -> bool:
        """The pending keys are a ``/`` or ``?`` pattern being typed."""
        try:
            cmd = (
                parse_visual([*self.keys, "<CR>"])
                if self.mode in VISUAL_MODES
                else parse([*self.keys, "<CR>"])
            )
        except Incomplete:
            return False
        return cmd is not None and cmd.motion in ("/", "?") and "<CR>" not in self.keys

    def search_input(self) -> str:
        """The pattern typed so far, with its ``/`` or ``?`` (for the status bar)."""
        for i in range(len(self.keys) - 1, -1, -1):
            if self.keys[i] in ("/", "?"):
                head = "".join(self.keys[:i])
                return head + self.keys[i] + "".join(self.keys[i + 1 :])
        return ""

    def _search_input_key(self, key: str) -> Effects | None:
        """Editing keys while a pattern is typed; None: an ordinary key (appended)."""
        start = max(i for i, k in enumerate(self.keys) if k in ("/", "?"))
        typed = self.keys[start + 1 :]
        if key in ("<Esc>", "<C-c>"):
            self.reset()
            return Effects()
        if key == "<BS>" or key == "<C-h>":
            self.keys.pop()  # popping the "/" itself cancels the search
            if len(self.keys) <= start:
                self.reset()
            return Effects()
        if key == "<C-u>":
            del self.keys[start + 1 :]
            return Effects()
        if key == "<C-w>":
            text = "".join(typed).rstrip()
            cut = len(re.sub(r"(\w+|\W)$", "", text))
            del self.keys[start + 1 :]
            self.keys.extend(text[:cut])
            return Effects()
        if key in ("<Up>", "<Down>"):
            pattern = _history_step(self.search_history, "".join(typed), key == "<Up>", self)
            del self.keys[start + 1 :]
            self.keys.extend(pattern)
            return Effects()
        if key == "<CR>" or len(key) == 1:
            self._hist_index = None
            return None
        return Effects()  # other special keys: ignored while typing a pattern

    def search_preview(self, buf: Buffer) -> tuple[int, int] | None:
        """``incsearch``: the match the pattern typed so far would jump to."""
        if not self.options["incsearch"] or not self.keys or not self.in_search():
            return None
        start = max(i for i, k in enumerate(self.keys) if k in ("/", "?"))
        pattern = "".join(self.keys[start + 1 :])
        if not pattern:
            return None
        try:
            rx = self.compile(pattern)
        except PatternError:
            return None
        cur = self.off(buf, self.cursor(buf))
        hit = search(
            buf.text(), rx, cur, forward=self.keys[start] == "/", wrapscan=self.options["wrapscan"]
        )
        return (hit.start, hit.end) if hit else None

    def search_highlights(self, buf: Buffer) -> list[tuple[int, int]]:
        if not (self.hl_on and self.options["hlsearch"] and self.last_search):
            return []
        try:
            rx = self.compile(self.last_search[0])
        except PatternError:
            return []
        return all_matches(buf.text(), rx)

    def _search_motion(self, cmd: Cmd, cur: Pos, buf: Buffer) -> Target | None:
        name = cmd.motion or ""
        text = buf.text()
        offset = self.off(buf, cur)
        if name in ("/", "?"):
            pattern = cmd.char or ""
            if not pattern:  # "//" repeats the last pattern
                if self.last_search is None:
                    self._note = "E35: No previous regular expression"
                    return None
                pattern = self.last_search[0]
            self.last_search = (pattern, name == "/")
            forward = name == "/"
        elif name in ("*", "#", "g*", "g#"):
            word = _word_at(buf.line(cur[0]), cur[1])
            if not word:
                self._note = "E348: No string under cursor"
                return None
            word_text, word_start = word
            pattern = word_pattern(word_text, whole=name in ("*", "#"))
            forward = name in ("*", "g*")
            self.last_search = (pattern, forward)
            _remember(self.search_history, pattern)
            offset = buf.line_start(cur[0]) + word_start  # from the word's start
        else:  # n / N
            if self.last_search is None:
                self._note = "E35: No previous regular expression"
                return None
            pattern, forward = self.last_search
            if name == "N":
                forward = not forward
        try:
            rx = self.compile(pattern)
        except PatternError as e:
            self._note = str(e)
            return None
        self.hl_on = True
        hit = search(
            text,
            rx,
            offset,
            forward=forward,
            count=cmd.count or 1,
            wrapscan=self.options["wrapscan"],
        )
        if hit is None:
            self._note = f"E486: Pattern not found: {pattern}"
            return None
        if hit.wrapped:
            self._note = (
                "search hit BOTTOM, continuing at TOP"
                if forward
                else "search hit TOP, continuing at BOTTOM"
            )
        return Target(self.pos(buf, hit.start), "exclusive")

    # -- command line -------------------------------------------------------------------------
    def enter_cmdline(self, buf: Buffer, initial: str = "") -> Effects:
        self._cmd_prev = self.mode if self.mode != "cmdline" else "normal"
        if self.mode in VISUAL_MODES:
            self.last_visual = (self.mode, self.vanchor, self.vcursor)
            self.mode = "normal"
            self.goto(buf, self.vcursor)
            initial = "'<,'>" + initial
        self.mode = "cmdline"
        self.cmdline = initial
        self._hist_index = None
        return Effects(mode="cmdline")

    def _cmdline_key(self, key: str, buf: Buffer) -> Effects:
        if key in ("<Esc>", "<C-c>"):
            self.mode, self.cmdline = "normal", ""
            return Effects(mode="normal")
        if key in ("<BS>", "<C-h>"):
            if not self.cmdline:
                self.mode = "normal"
                return Effects(mode="normal")
            self.cmdline = self.cmdline[:-1]
            return Effects()
        if key == "<C-u>":
            self.cmdline = ""
            return Effects()
        if key == "<C-w>":
            self.cmdline = re.sub(r"(\w+|\W)\s*$", "", self.cmdline)
            return Effects()
        if key in ("<Up>", "<Down>"):
            self.cmdline = _history_step(self.ex_history, self.cmdline, key == "<Up>", self)
            return Effects()
        if key == "<Tab>":
            m = re.match(r"^(.*?)([A-Za-z]+)$", self.cmdline)
            if m:
                names = ex.complete(m.group(2))
                if names:
                    self.cmdline = m.group(1) + names[0]
            return Effects()
        if key == "<CR>":
            line = self.cmdline
            self.mode, self.cmdline = "normal", ""
            _remember(self.ex_history, line)
            eff = ex.run(self, buf, line)
            if self.mode == "normal":
                self.clamp(buf)
            if eff.mode is None:
                eff.mode = self.mode
            return eff
        if len(key) == 1:
            self.cmdline += key
            self._hist_index = None
        return Effects()

    def accepts_text(self) -> bool:
        """A typed character (Option / AltGr letters too) is input for the engine: the
        command line, a search pattern, the character of f / t / r."""
        if self.mode == "cmdline":
            return True
        if not self.keys:
            return False
        return self.in_search() or self.keys[-1] in ("f", "F", "t", "T", "r")

    # -- for ex commands ----------------------------------------------------------------------
    def line_range(self, buf: Buffer, first: int, last: int) -> tuple[int, int, bool]:
        return self._line_range(buf, first, last)

    def apply_op(
        self, op: str, reg: str | None, span: tuple[int, int, bool], buf: Buffer, count: int
    ) -> Effects:
        return self._apply_op(op, reg, span, buf, count)

    def run_action(self, cmd: Cmd, buf: Buffer) -> Effects:
        return self._action(cmd, self.cursor(buf), buf)

    def type_keys(
        self, keys: list[str], buf: Buffer, *, finish: bool = True, stop_on_failure: bool = False
    ) -> bool:
        """``:normal`` and macros: keys as if typed — in insert mode the engine types the text
        itself (the editor would); ``finish`` ends an unfinished insert at the end;
        ``stop_on_failure``: a failing command ends it (macros). False when it stopped."""
        ok = True
        for k in keys:
            eff = self._type_key(k, buf)
            if eff is None:
                continue
            if stop_on_failure and eff.fails():
                ok = False
                self.reset()
                break
        if self.mode == "insert" and finish:
            self._leave_insert(buf)
        if self.mode == "confirm" and finish:  # :normal ends a :s///c it started
            ex.confirm_key(self, "<Esc>", buf)
        if self.mode == "cmdline":
            self.mode, self.cmdline = "normal", ""
        self.reset()
        return ok

    def window_command(self, key: str) -> Effects:
        """``CTRL-W {key}`` and ``:wincmd {key}``."""
        found = WINDOW_COMMANDS.get(key)
        if found is None:
            return Effects(message=f"CTRL-W {key} is not supported", failed=True)
        commands, where = found
        return Effects(commands=list(commands), window=where)

    def finish_shell(self, buf: Buffer, req: ex.Shell, status: int, output: str) -> Effects:
        """A background shell command (``:!``, a filter, ``:r !``) finished: its result,
        with the marks moving as with a typed command."""
        tracked = Tracked(buf, self)
        self._depth += 1
        try:
            eff = ex.finish_shell(self, tracked, req, status, output)
        finally:
            self._depth -= 1
        if tracked.first is not None:
            self._changed(buf, tracked)
        return eff

    # -- marks and jumps ----------------------------------------------------------------------
    def set_buffer_key(self, key: str) -> None:
        """The buffer got a (new) name — a file was saved under a path: global marks and
        the jumplist follow it."""
        old, self.buffer_key = self.buffer_key, key
        if old and old != key:
            for name, (k, p) in list(self.shared.global_marks.items()):
                if k == old:
                    self.shared.global_marks[name] = (key, p)
            self.shared.jumps.rekey(old, key)

    def set_mark(self, name: str, cur: Pos) -> Effects:
        if name in GLOBAL:
            self.shared.global_marks[name] = (self.buffer_key, cur)
        elif name in ("'", "`"):
            self.marks.local["'"] = cur
        elif name in LOCAL:
            self.marks.local[name] = cur
        elif name in ("<", ">") and self.last_visual is not None:
            mode, a, c = self.last_visual
            first, last = sorted([a, c])
            self.last_visual = (mode, cur, last) if name == "<" else (mode, first, cur)
        else:
            return Effects(message="E191: Argument must be a letter or forward/backward quote")
        return Effects()

    def get_mark(self, name: str) -> Spot | None:
        if name in GLOBAL:
            return self.shared.global_marks.get(name)
        if name in ("<", ">"):
            if self.last_visual is None:
                return None
            mode, a, c = self.last_visual
            first, last = sorted([a, c])
            if mode == "visual_line":
                first, last = (first[0], 0), (last[0], 0)
            return self.buffer_key, first if name == "<" else last
        p = self.marks.local.get("'" if name == "`" else name)
        return (self.buffer_key, p) if p is not None else None

    def push_jump(self, cur: Pos) -> None:
        self.marks.local["'"] = cur
        self.shared.jumps.push((self.buffer_key, cur))

    def _mark_jump(self, cmd: Cmd, cur: Pos, buf: Buffer) -> Effects:
        spot = self.get_mark(cmd.char or "")
        if spot is None:
            return Effects(message="E20: Mark not set")
        self.push_jump(cur)
        self.curswant = None
        key, (line, col) = spot
        if key != self.buffer_key:
            return Effects(goto=(key, line, col if cmd.motion == "`" else -1))
        line = max(0, min(line, buf.line_count() - 1))
        self.goto(buf, (line, col if cmd.motion == "`" else first_nonblank(buf.line(line))))
        return Effects()

    def _go_spot(self, spot: Spot | None, buf: Buffer) -> Effects:
        if spot is None:
            return Effects()
        key, (line, col) = spot
        self.curswant = None
        if key != self.buffer_key:
            return Effects(goto=(key, line, col))
        self.goto(buf, (line, col))
        return Effects()

    def _moved(self, e: Edit) -> None:
        """An edit of this buffer: marks, global marks and jumps here move with it."""
        self.marks.adjust(e)
        for name, (k, p) in list(self.shared.global_marks.items()):
            if k == self.buffer_key:
                moved = shift_pos(p, e)
                if moved is None:
                    del self.shared.global_marks[name]
                else:
                    self.shared.global_marks[name] = (k, moved)
        self.shared.jumps.adjust(self.buffer_key, e)

    def _changed(self, buf: Buffer, tracked: Tracked) -> None:
        """A command changed text: the ``.`` ``[`` ``]`` marks and the changelist."""
        size = buf.length()
        first = min(tracked.first or 0, size)
        last = min(tracked.last, size)
        end = min(tracked.end, size)
        self.marks.note_change(self.pos(buf, last))
        self.marks.local["["] = self.pos(buf, first)
        self.marks.local["]"] = self.pos(buf, max(min(end - 1, size - 1), first))

    # -- macros -------------------------------------------------------------------------------
    def _macro_key(self, key: str, buf: Buffer) -> Effects:
        if self.recording is None:
            return self._feed(key, buf)
        if self.mode == "insert":
            if key not in ("<Esc>", "<C-c>"):
                return self._feed(key, buf)  # typing is the editor's; it is read at the end
            eff = self._feed(key, buf)
            text = self._last_insert_text
            self.shared.macro.extend(typed_keys(text or ""))
            self.shared.macro.append(key)
            if text is None:
                eff.message = eff.message or "the text of this insert was not recorded"
            return eff
        if key == "q" and not self.keys and self.mode != "cmdline":
            return self._stop_recording()
        self.shared.macro.append(key)
        return self._feed(key, buf)

    def _start_recording(self, name: str) -> Effects:
        if not (name.isalnum() or name == '"'):
            return Effects(message=f"E354: Invalid register name: '{name}'")
        self.recording = name
        self.shared.macro = []
        return Effects()

    def _stop_recording(self) -> Effects:
        name, self.recording = self.recording or '"', None
        text = keys_to_text(self.shared.macro)
        regs = self.registers.regs
        if name.isupper() and name.lower() in regs:
            text = regs[name.lower()].text + text
        regs[name.lower()] = Register(text)
        self.shared.macro = []
        return Effects()

    def _run_macro(self, name: str, n: int, buf: Buffer) -> Effects:
        if name == ":":
            if not self.ex_history:
                return Effects(message="E30: No previous command line")
            eff = Effects()
            for _ in range(n):
                eff = ex.run(self, buf, self.ex_history[-1])
            return eff
        if name == "@":
            if self.shared.last_macro is None:
                return Effects(message="E748: No previously used register")
            name = self.shared.last_macro
        reg = self.registers.get(name)
        if not reg.text:
            return Effects()
        if self._macro_level >= MACRO_DEPTH:
            return Effects(message="E132: Function call depth is higher than 'maxfuncdepth'")
        self.shared.last_macro = name
        before = self.mode
        self._macro_level += 1
        try:
            self.type_keys(text_to_keys(reg.text) * n, buf, finish=False, stop_on_failure=True)
        finally:
            self._macro_level -= 1
        return Effects(mode=self.mode if self.mode != before else None)

    # -- visual mode --------------------------------------------------------------------------
    def _enter_visual(
        self, buf: Buffer, cur: Pos, mode: Mode, *, anchor: Pos | None = None
    ) -> Effects:
        self.mode = mode
        self.vanchor = anchor if anchor is not None else cur
        self.vcursor = cur
        self.show_visual(buf)
        return Effects(mode=mode)

    def _leave_visual(self, buf: Buffer, cursor: Pos | None = None) -> Effects:
        self.last_visual = (self.mode, self.vanchor, self.vcursor)
        self.mode = "normal"
        self.goto(buf, cursor if cursor is not None else self.vcursor)
        return Effects(mode="normal")

    def block(self) -> tuple[int, int, int, int, bool]:
        """Visual block: (top, bottom, left, right — inclusive —, to each line's end ($))."""
        (l1, c1), (l2, c2) = self.vanchor, self.vcursor
        if self.curswant is not None and self.curswant >= 0:
            c2 = self.curswant  # the wanted column, also on a line too short for it
        return min(l1, l2), max(l1, l2), min(c1, c2), max(c1, c2), self.curswant == -1

    def block_ranges(self, buf: Buffer) -> list[tuple[int, int, int]]:
        """Visual block: (line, start offset, end offset) of each line's part."""
        top, bottom, left, right, to_end = self.block()
        out = []
        for line in range(top, bottom + 1):
            start, size = buf.line_start(line), len(buf.line(line))
            a = start + min(left, size)
            b = start + (size if to_end else min(right + 1, size))
            out.append((line, a, max(a, b)))
        return out

    def show_visual(self, buf: Buffer) -> None:
        a, c = self.vanchor, self.vcursor
        if self.mode == "visual_block":
            ranges = [(x, y) for _, x, y in self.block_ranges(buf)]
            if self.vcursor[0] < self.vanchor[0]:
                ranges.reverse()  # the cursor's line is the main selection: the last one
            buf.set_selections(ranges)
            return
        if self.mode == "visual_line":
            if c >= a:
                buf.set_selection(buf.line_start(a[0]), buf.line_start(c[0]) + len(buf.line(c[0])))
            else:
                buf.set_selection(buf.line_start(a[0]) + len(buf.line(a[0])), buf.line_start(c[0]))
            return
        ao, co = self.off(buf, a), self.off(buf, c)
        if co >= ao:
            buf.set_selection(ao, min(co + 1, buf.line_start(c[0]) + len(buf.line(c[0]))))
        else:
            buf.set_selection(min(ao + 1, buf.line_start(a[0]) + len(buf.line(a[0]))), co)

    def visual_span(self, buf: Buffer) -> tuple[int, int, bool]:
        a, c = sorted([self.vanchor, self.vcursor])
        if self.mode == "visual_line":
            return self._line_range(buf, a[0], c[0])
        end = (c[0], min(c[1] + 1, len(buf.line(c[0]))))
        if not buf.line(c[0]) and c[0] + 1 < buf.line_count():
            end = (c[0] + 1, 0)  # an empty line: its line break
        return self.off(buf, a), self.off(buf, end), False

    def _visual(self, cmd: Cmd, keys: list[str], buf: Buffer) -> Effects:
        if cmd.motion is not None:
            t = self._motion(cmd, self.vcursor, buf)
            if t is not None:
                line = max(0, min(t.pos[0], buf.line_count() - 1))
                col = max(0, min(t.pos[1], max(len(buf.line(line)) - 1, 0)))
                if not t.keep_want:
                    self.curswant = None
                elif cmd.motion in ("$", "<End>"):
                    self.curswant = -1
                elif self.curswant is None:
                    self.curswant = self.vcursor[1]
                self.vcursor = (line, col)
                self.show_visual(buf)
                return Effects()
            return Effects(failed=True)
        if cmd.obj is not None:  # extend the selection to the text object
            span = text_object(cmd.obj[0], cmd.obj[1], buf, self.vcursor, cmd.count or 1)
            if span is None:
                return Effects()
            if span.linewise:
                if self.mode == "visual":
                    self.mode = "visual_line"
                self.vanchor, self.vcursor = (span.start[0], 0), (span.end[0], 0)
            else:
                end_off = self.off(buf, span.end) - 1
                self.vanchor, self.vcursor = (
                    span.start,
                    self.pos(buf, max(end_off, self.off(buf, span.start))),
                )
            self.show_visual(buf)
            return Effects(mode=self.mode)
        act = cmd.action or ""
        if act in ("v", "V", "<C-v>", "<C-q>"):
            want: Mode = {"v": "visual", "V": "visual_line"}.get(act, "visual_block")  # type: ignore[assignment]
            if self.mode == want:
                return self._leave_visual(buf)
            self.mode = want
            self.show_visual(buf)
            return Effects(mode=want)
        if act == "o":
            self.vanchor, self.vcursor = self.vcursor, self.vanchor
            self.show_visual(buf)
            return Effects()
        if act == "O" and self.mode == "visual_block":  # the other corner on the same line
            (l1, c1), (l2, c2) = self.vanchor, self.vcursor
            self.vanchor, self.vcursor = (l1, c2), (l2, c1)
            self.show_visual(buf)
            return Effects()
        if act == "O":
            act = "o"
        if act == "o":
            self.vanchor, self.vcursor = self.vcursor, self.vanchor
            self.show_visual(buf)
            return Effects()
        if act == ":":
            return self.enter_cmdline(buf)
        if act == "!":  # filter the selected lines: :'<,'>!
            return self.enter_cmdline(buf, "!")
        if self.mode == "visual_block":
            return self._block_action(cmd, act, buf)
        if act in ("I", "A"):  # characterwise / linewise: at the selection's start / end
            span = self.visual_span(buf)
            self.last_visual = (self.mode, self.vanchor, self.vcursor)
            self.mode = "normal"
            line = buf.line_of(span[0] if act == "I" else max(span[0], span[1] - 1))
            if act == "I":
                buf.set_caret(span[0] if self.last_visual[0] == "visual" else buf.line_start(line))
            else:
                end = buf.line_start(line) + len(buf.line(line))
                buf.set_caret(min(span[1], end) if self.last_visual[0] == "visual" else end)
            return self.enter_insert(buf)
        span = self.visual_span(buf)
        a_pos = self.pos(buf, span[0])
        op_map = {
            "d": "d",
            "x": "d",
            "<Del>": "d",
            "X": "d",
            "D": "d",
            "y": "y",
            "Y": "y",
            "c": "c",
            "s": "c",
            "C": "c",
            "S": "c",
            "R": "c",
            ">": ">",
            "<": "<",
            "~": "g~",
            "u": "gu",
            "U": "gU",
            "g~": "g~",
            "gu": "gu",
            "gU": "gU",
            "g?": "g?",
            "=": "=",
            "gq": "gq",
            "gw": "gw",
        }
        if act in op_map:
            op = op_map[act]
            if act in ("X", "D", "Y", "C", "S", "R") and not span[2]:  # these are linewise
                first, last = buf.line_of(span[0]), buf.line_of(max(span[0], span[1] - 1))
                span = self._line_range(buf, first, last)
            self.last_visual = (self.mode, self.vanchor, self.vcursor)
            self.mode = "normal"
            eff = self._apply_op(op, cmd.reg, span, buf, cmd.count or 1)
            if op == "y":
                self.goto(buf, a_pos)
            if eff.mode is None:
                eff.mode = "normal" if self.mode == "normal" else eff.mode
            return eff
        if act == "J":
            first, last = buf.line_of(span[0]), buf.line_of(max(span[0], span[1] - 1))
            self.last_visual = (self.mode, self.vanchor, self.vcursor)
            self.mode = "normal"
            self.goto(buf, (first, 0))
            self._action(Cmd(action="J", count=max(last - first + 1, 2)), (first, 0), buf)
            return Effects(mode="normal")
        if act == "r" and cmd.char and len(cmd.char) == 1:
            a, b, _ = span
            text = buf.text_range(a, b)
            buf.replace(a, b, "".join(ch if ch in "\r\n" else cmd.char for ch in text))
            return self._leave_visual(buf, a_pos)
        if act in ("p", "P"):
            reg = self.registers.get(cmd.reg)
            a, b, linewise = span
            old = buf.text_range(a, b)
            buf.replace(a, b, "")
            self.mode = "normal"
            self.goto(buf, self.pos(buf, a), normal=False)
            if reg.linewise and not linewise:
                eol = buf.eol()
                buf.replace(a, a, eol + reg.text)
            else:
                buf.replace(a, a, reg.text)
            if act == "p":  # P keeps the register (:help v_P)
                self.registers.put(None, old, linewise, "d")
            # characterwise: the cursor ends on the last character put, as after p
            end = a + len(reg.text) - 1 if not reg.linewise and reg.text else a
            self.goto(buf, self.pos(buf, end))
            return Effects(mode="normal")
        return Effects(handled=False, message=f"{''.join(keys)!r} is not supported in visual mode")

    def _block_action(self, cmd: Cmd, act: str, buf: Buffer) -> Effects:
        """Visual block (``:help visual-block``): operators on the rectangle, ``I`` / ``A``
        / ``c`` type on the first line and repeat the text on the others at ``<Esc>``."""
        top, bottom, left, right, to_end = self.block()
        ranges = self.block_ranges(buf)
        self.last_visual = (self.mode, self.vanchor, self.vcursor)
        self.mode = "normal"
        parts = [buf.text_range(a, b) for _, a, b in ranges]
        below = list(range(top + 1, bottom + 1))
        # I / c: only lines that reach into the block get the text (:help v_b_I)
        reaching = [ln for ln in below if left == 0 or len(buf.line(ln)) > left]
        if act in ("y", "Y"):
            self.registers.put(cmd.reg, "\n".join(parts), False, "y", block=True)
            self.goto(buf, (top, left))
            return Effects(mode="normal")
        if act in ("d", "x", "<Del>", "X", "D", "c", "s", "C", "S", "R"):
            whole_line = act in ("D", "C", "X", "S", "R")
            if whole_line:  # D / C: to the end of every line
                ranges = [(ln, a, buf.line_start(ln) + len(buf.line(ln))) for ln, a, _ in ranges]
                parts = [buf.text_range(a, b) for _, a, b in ranges]
            self.registers.put(cmd.reg, "\n".join(parts), False, "d", block=True)
            for _, a, b in reversed(ranges):
                buf.replace(a, b, "")
            if act in ("c", "s", "C", "S", "R"):
                start = buf.line_start(top) + min(left, len(buf.line(top)))
                buf.set_caret(start)
                eff = self.enter_insert(buf)
                self._block_insert = (below if whole_line else reaching, -1 if whole_line else left,
                                      False)  # fmt: skip
                return eff
            self.goto(buf, (top, left))
            return Effects(mode="normal")
        if act in ("I", "A"):
            if act == "I":
                buf.set_caret(buf.line_start(top) + min(left, len(buf.line(top))))
                eff = self.enter_insert(buf)
                self._block_insert = (reaching, left, False)
                return eff
            if to_end:
                buf.set_caret(buf.line_start(top) + len(buf.line(top)))
                eff = self.enter_insert(buf)
                self._block_insert = (below, -1, False)
                return eff
            buf.set_caret(_pad_to(buf, top, right + 1))
            eff = self.enter_insert(buf)
            self._block_insert = (below, right + 1, True)
            return eff
        if act == "r" and cmd.char and len(cmd.char) == 1:
            for _, a, b in ranges:
                buf.replace(a, b, cmd.char * (b - a))
            self.goto(buf, (top, left))
            return Effects(mode="normal")
        transform = {"~": "g~", "u": "gu", "U": "gU", "g~": "g~", "gu": "gu", "gU": "gU",
                     "g?": "g?"}  # fmt: skip
        if act in transform:
            for (_, a, b), part in zip(ranges, parts, strict=True):
                buf.replace(a, b, _transform(transform[act], part))
            self.goto(buf, (top, left))
            return Effects(mode="normal")
        if act in (">", "<", "J", "gq", "gw", "="):
            self.mode = "visual_line"
            self.vanchor, self.vcursor = (top, 0), (bottom, 0)
            return self._visual(Cmd(reg=cmd.reg, count=cmd.count, action=act), [act], buf)
        if act in ("p", "P"):
            return self._block_put(cmd, act, ranges, parts, buf)
        return Effects(handled=False, message=f"{act!r} is not supported in visual block mode")

    def _block_put(
        self, cmd: Cmd, act: str, ranges: list[tuple[int, int, int]], parts: list[str], buf: Buffer
    ) -> Effects:
        """``p`` / ``P`` over a visual block (``:help v_p``): the block is deleted, then
        a one-line characterwise register goes on every line of it, a blockwise or
        multi-line one is put as a block at its corner, a linewise one below it. ``p`` puts
        the deleted block in the unnamed register, ``P`` keeps the register as it was."""
        top, left = ranges[0][0], self.block()[2]
        bottom = ranges[-1][0]
        reg = self.registers.get(cmd.reg)
        if not reg.text:
            return Effects(mode="normal", message=f"register {cmd.reg or chr(34)} is empty")
        count = cmd.count or 1
        for _, a, b in reversed(ranges):
            buf.replace(a, b, "")
        if reg.linewise:
            body = reg.text * count
            eol = buf.eol()
            if bottom == buf.line_count() - 1:
                end = buf.length()
                buf.replace(end, end, eol + (body[: -len(eol)] if body.endswith(eol) else body))
            else:
                at = buf.line_start(bottom + 1)
                buf.replace(at, at, body)
            self.goto(buf, (bottom + 1, first_nonblank(buf.line(bottom + 1))))
        elif reg.block or "\n" in reg.text:
            lines = reg.text.split("\n")
            width = max(len(s) for s in lines)
            for i, part in enumerate(lines):
                line = top + i
                if line >= buf.line_count():
                    end = buf.length()
                    buf.replace(end, end, buf.eol())
                piece = part.ljust(width) * count
                rest = len(buf.line(line)) > left
                at = _pad_to(buf, line, left)
                buf.replace(at, at, piece if rest else piece.rstrip())
            self.goto(buf, (top, left))
        else:
            piece = reg.text * count
            for line, _, _ in reversed(ranges):
                if len(buf.line(line)) < left:
                    continue  # a line that does not reach the block (as I does)
                at = buf.line_start(line) + left
                buf.replace(at, at, piece)
            self.goto(buf, (top, left))
        if act == "p":
            self.registers.put(None, "\n".join(parts), False, "d", block=True)
        return Effects(mode="normal")

    def _block_replicate(self, buf: Buffer, block: tuple[list[int], int, bool], text: str) -> None:
        """Visual block I / A / c: the text typed on the first line, on the other lines
        (``lines``: those that get it; ``col`` -1: each line's end; ``pad``: A pads)."""
        lines, col, pad = block
        for line in reversed(lines):
            size = len(buf.line(line))
            if col < 0:
                at = buf.line_start(line) + size
            elif size < col:
                if not pad:
                    continue
                at = _pad_to(buf, line, col)
            else:
                at = buf.line_start(line) + col
            buf.replace(at, at, text)


_LEADER = re.compile(r"(\s*)((?:#+|//+|--|;+|\*|>+)\s?)?")


def format_lines(lines: list[str], width: int) -> list[str]:
    """``gq``: reflow each paragraph (lines between blank ones) to ``width`` columns,
    keeping the first line's indent and comment leader (``#``, ``//``, ``--``, ``;``,
    ``*``, ``>``) on every line."""
    out: list[str] = []
    para: list[str] = []

    def flush() -> None:
        if not para:
            return
        m = _LEADER.match(para[0])
        indent, leader = m.group(1) if m else "", (m.group(2) or "") if m else ""
        prefix = indent + leader
        if leader and not leader.endswith(" "):
            prefix += " "
        words: list[str] = []
        for text in para:
            lm = _LEADER.match(text)
            body = text[lm.end() :] if lm and lm.group(2) == leader and leader else text.strip()
            words.extend(body.split())
        out.extend(
            textwrap.wrap(
                " ".join(words), width=max(width, len(prefix) + 1), initial_indent=prefix,
                subsequent_indent=prefix, break_long_words=False, break_on_hyphens=False,
            ) or [prefix.rstrip()]
        )  # fmt: skip
        para.clear()

    for text in lines:
        m = _LEADER.match(text)
        if not text.strip() or (m and m.end() == len(text)):  # blank, or a lone leader
            flush()
            out.append(text)
        else:
            para.append(text)
    flush()
    return out


def _merge(effs: list[Effects]) -> Effects:
    """The effects of several keys (a mapping's rhs) as one."""
    if not effs:
        return Effects()
    if len(effs) == 1:
        return effs[0]
    out = Effects(handled=any(e.handled for e in effs))
    for e in effs:
        out.commands += e.commands
        out.mode = e.mode or out.mode
        out.message = e.message or out.message
        out.scroll = e.scroll or out.scroll
        out.highlight = e.highlight if e.highlight is not None else out.highlight
        out.show_text = e.show_text or out.show_text
        out.open_path = e.open_path or out.open_path
        out.goto = e.goto or out.goto
        out.failed = out.failed or e.failed
        out.shell = e.shell or out.shell
        out.window = e.window or out.window
    return out


def _pad_to(buf: Buffer, line: int, col: int) -> int:
    """The offset of column ``col`` in ``line``, padding the line with spaces to reach it."""
    start, size = buf.line_start(line), len(buf.line(line))
    if size < col:
        buf.replace(start + size, start + size, " " * (col - size))
    return start + col


def _strip_count(keys: list[str]) -> list[str]:
    """The command's keys without the leading count (``.`` with a count replaces it)."""
    out = list(keys)
    reg: list[str] = []
    if len(out) >= 2 and out[0] == '"':
        reg, out = out[:2], out[2:]
    while out and out[0].isdigit() and out[0] != "0":
        out.pop(0)
        while out and out[0].isdigit():
            out.pop(0)
        break
    return reg + out


def _transform(op: str, text: str) -> str:
    if op == "g~":
        return text.swapcase()
    if op == "gu":
        return text.lower()
    if op == "gU":
        return text.upper()
    import codecs

    return codecs.encode(text, "rot13")


def _yank_message(text: str, linewise: bool) -> str | None:
    lines = text.count("\n")
    if linewise and lines > 2:
        return f"{lines} lines yanked"
    return None


__all__ = ["Buffer", "Effects", "Engine", "Mode", "Register", "Registers", "Span", "parse"]


def _remember(history: list[str], entry: str) -> None:
    if not entry:
        return
    if entry in history:
        history.remove(entry)
    history.append(entry)
    del history[:-100]


def _history_step(history: list[str], current: str, older: bool, eng: Engine) -> str:
    """<Up> / <Down> on the command line: entries starting with what was typed first."""
    if eng._hist_index is None:
        eng._hist_prefix = current
        eng._hist_index = len(history)
    matches = [i for i, h in enumerate(history) if h.startswith(eng._hist_prefix)]
    idx = eng._hist_index
    if older:
        prev = [i for i in matches if i < idx]
        if prev:
            eng._hist_index = prev[-1]
            return history[prev[-1]]
        return current
    nxt = [i for i in matches if i > idx]
    if nxt:
        eng._hist_index = nxt[0]
        return history[nxt[0]]
    eng._hist_index = len(history)
    return eng._hist_prefix


def _word_at(text: str, col: int) -> tuple[str, int] | None:
    """The keyword under or after the cursor (``*``), else the non-blank run."""
    for m in re.finditer(r"\w+", text):
        if m.end() > col:
            return m.group(), m.start()
    for m in re.finditer(r"\S+", text):
        if m.end() > col:
            return m.group(), m.start()
    return None
