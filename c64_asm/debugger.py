"""Debugging in VICE: breakpoints on source lines, run / pause / step, the registers, a
memory window and the disassembly at PC — through VICE's binary monitor, spoken to by the
``debugger`` backend. Assembly programs map lines to addresses with the assembler's
listing; C programs (cc65) and ca65 programs with ld65's debug file, which also gives
stepping by C lines (the backend's ``c_step``) and the global variables. In a program of C
and ca65 ``.s`` files, a stop in an ``.s`` file steps by instructions.

Beyond lines: a breakpoint can have a condition (VICE's monitor grammar, checked by VICE)
and a number of hits to ignore; watchpoints stop on reads, writes or execution of an
address range (an address, a label, a C variable), and the pane tells which instruction
made the access; the memory view edits bytes while stopped and lights up the ones changed
since the last stop; the Screen tab draws the C64's screen from memory (``vic`` in the
backend) and decodes the VIC's registers; VICE's cycle counter (its text monitor's
stopwatch; opt-in, c64_asm.cycle_counter) gives the cycles between two stops.

The plugin API lets plugins start the editor's own debugger only for its adapters, so the
C64 debugger has its own keys (F5 / F9 / F10 / F11 … in assembly files and while a session
runs, ``when`` clauses beat the editor's defaults), breakpoint marks and its Debug pane.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import socket
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING, Any

from untitled3000 import api

from . import assemblers as asm
from . import dbgfile, disasm
from . import watch as wt
from .dbg_backend import vicemon
from .listing import SourceMap, norm_path, parse_acme_report, parse_tass_listing

if TYPE_CHECKING:
    from .main import C64

BP_KEY = "c64_asm.breakpoints"
BP_NOTE_KEY = "c64_asm.breakpoint_notes"
PC_KEY = "c64_asm.pc"
BP_COLOR = "#e51400"
PC_COLOR = "#ffd700"
PANE = "debug"
HOST = "127.0.0.1"
# The listing is read and parsed in a worker thread; a bigger one is refused (a program
# fits in 64 K, so this is a generated data include gone wrong).
MAX_LISTING = 32 * 1024 * 1024
# a C step can run thousands of single steps before it stops
C_STEP_TIMEOUT = 120.0
# the variables read at each stop (the pane lists them)
MAX_SHOWN_VARIABLES = 64
MAX_WATCHES = 64
MAX_IGNORE = 0xFFFF
MEMORY_LENGTH = 256
# the Screen tab's picture: a fixed size, palette indices (base64 of WIDTH * HEIGHT bytes)
SCREEN_SIZE = (384, 272)
MAX_INFO_ROWS = 40
WATCH_CHOICES = (("w", "Write"), ("r", "Read"), ("rw", "Read or write"), ("x", "Execute"))


def monitor_port(wanted: int) -> int | None:
    """The port for VICE's binary monitor: ``wanted`` if it is free, a free one the system
    picks for 0; None when ``wanted`` is taken (another VICE, say: the debugger would attach
    to it)."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind((HOST, wanted))
        except OSError:
            return None
        return int(s.getsockname()[1])


def breakpoint_id(path: str, line: int) -> str:
    """A short, stable id of a breakpoint (the backend echoes it in its hits)."""
    return "b" + hashlib.sha1(path.encode("utf-8")).hexdigest()[:10] + f":{line}"


def caret_word(view: api.View) -> str:
    """The selection (one line, at most 64 characters), else the word at the caret: what
    C64: Add Watchpoint watches."""
    sel = view.selections()
    if not sel:
        return ""
    if not sel[0].empty:
        text = view.substr(sel[0])
        if len(text) > wt.MAX_EXPR or "\n" in text or "\r" in text:
            return ""
        return text.strip()
    pos = sel[0].b
    line = view.line_region(view.line_of(pos))
    if line.end - line.begin > 4096:
        return ""
    text = view.substr(line)
    i = j = pos - line.begin

    def word(ch: str) -> bool:
        return ch.isalnum() or ch in "_$.@%"

    while i > 0 and word(text[i - 1]):
        i -= 1
    while j < len(text) and word(text[j]):
        j += 1
    return text[i:j][: wt.MAX_EXPR]


def valid_screen(data: Any) -> dict[str, Any] | None:
    """The backend's picture, checked before it goes to the page: the fixed size, base64 of
    exactly that many palette indices, 16 colours, rows of short strings."""
    if not isinstance(data, dict) or (data.get("width"), data.get("height")) != SCREEN_SIZE:
        return None
    pixels, palette = data.get("pixels"), data.get("palette")
    if not isinstance(pixels, str) or len(pixels) > SCREEN_SIZE[0] * SCREEN_SIZE[1] * 2:
        return None
    try:
        raw = base64.b64decode(pixels, validate=True)
    except (binascii.Error, ValueError):
        return None
    if len(raw) != SCREEN_SIZE[0] * SCREEN_SIZE[1] or max(raw, default=0) > 15:
        return None
    if not (
        isinstance(palette, list)
        and len(palette) == 16
        and all(isinstance(c, str) and len(c) == 7 and c[0] == "#" for c in palette)
    ):
        return None
    info = [
        [str(r[0])[:40], str(r[1])[:200]]
        for r in (data.get("info") or [])[:MAX_INFO_ROWS]
        if isinstance(r, list) and len(r) == 2
    ]
    sprites = []
    for sp in (data.get("sprites") or [])[:8]:
        if not isinstance(sp, dict):
            continue
        sprites.append({k: int(sp.get(k, 0)) & 0xFFFF for k in ("n", "x", "y", "color",
                                                               "pointer", "address")}
                       | {k: bool(sp.get(k)) for k in ("enabled", "multicolor", "expand_x",
                                                       "expand_y", "behind")})  # fmt: skip
    return {"kind": "screen", "width": SCREEN_SIZE[0], "height": SCREEN_SIZE[1],
            "pixels": pixels, "palette": palette, "info": info, "sprites": sprites}  # fmt: skip


POINT_MESSAGES = ("watch_add", "watch_remove", "watch_toggle", "watch_edit", "bp_edit",
                  "bp_remove")  # fmt: skip


class Session:
    def __init__(
        self,
        vice: subprocess.Popen[bytes],
        build: asm.Build,
        smap: SourceMap,
        info: dbgfile.DebugInfo | None = None,
        *,
        symbols: wt.Symbols | None = None,
        basic: Any = None,
    ) -> None:
        self.vice = vice
        self.basic = basic  # a BASIC program's lines (basicsupport.BasicInfo)
        self.build = build
        self.smap = smap
        self.info = info  # a C program's debug information: C stepping, variables
        self.symbols = symbols or wt.Symbols()  # labels and C variables (watchpoints)
        self.armed = False  # the autostart's own stops are over: the next resume is ours
        self.running = False  # VICE resumed after that: stops now are the program's
        self.stopped = False
        self.pc: int | None = None
        self.ready = False  # the start (connect … resume) is done: changes go to VICE at once
        self.dirty = False  # breakpoints / watchpoints changed while it started
        self.stops = 0  # how many times it stopped (the memory view's changed bytes)
        self.hit: list[str] = []  # the points that made the last stop
        self.clock: int | None = None  # VICE's cycle counter at the last stop
        self.clock_before: int | None = None  # … at the stop before
        self.clock_at = -1  # the stop ``clock`` was read at
        self.measure: tuple[int, int] | None = None  # run to cursor: from (PC, clock)
        self.memory_base: tuple[int, bytes] | None = None  # the window at the stop before
        self.memory_now: tuple[int, bytes, int] | None = None  # … and now (start, bytes, stop)


class Debugger:
    def __init__(self, c64: C64) -> None:
        self.c64 = c64
        self.ctx = c64.ctx
        self.breakpoints: dict[str, set[int]] = {}  # normalised path → 1-based lines
        self.options: dict[tuple[str, int], wt.BreakOptions] = {}  # conditions, ignores
        self.watches: list[wt.Watch] = []
        self.next_watch = 1
        self.hits: dict[str, int] = {}  # point id → hits (the backend counts)
        self.errors: dict[str, str] = {}  # point id → what VICE refused
        self.screen_tab = False  # the pane shows the Screen tab: draw it at each stop
        self.session: Session | None = None
        self.pc_missing: set[str] = set()  # sources already reported as not openable
        self.memory_start = 0x0400
        self._backend: api.Backend | None = None
        self.pane = self.ctx.web_pane(PANE)
        self.pane.on_message(self.from_pane)

    def backend(self) -> api.Backend:
        if self._backend is None:
            self._backend = self.ctx.backend("debugger", module="dbg_backend.server", env="plugin")
            self._backend.on_notification("event", self.on_event)
        return self._backend

    # -- breakpoints --------------------------------------------------------------------------
    def toggle_breakpoint(self, view: api.View, line: int | None = None) -> None:
        """Toggle the breakpoint on ``line`` (1-based; default: the caret's line)."""
        if view.path is None:
            return
        if line is None:
            sel = view.selections()
            line = view.line_of(sel[0].b) + 1 if sel else 1
        elif not 1 <= line <= view.line_count():
            return
        path = norm_path(view.path)
        lines = self.breakpoints.setdefault(path, set())
        lines.symmetric_difference_update({line})
        if line not in lines:
            self.options.pop((path, line), None)
        self.breakpoints_changed(view)

    def breakpoints_changed(self, view: api.View | None = None) -> None:
        if view is not None:
            self.show_breakpoints(view)
        else:
            window = self.ctx.window
            for v in window.views() if window is not None else []:
                if v.path is not None and norm_path(v.path) in self.breakpoints:
                    self.show_breakpoints(v)
        if self.session is not None:
            self.send_breakpoints()
        self.post_points()

    def show_breakpoints(self, view: api.View) -> None:
        if view.path is None:
            return
        path = norm_path(view.path)
        lines = self.breakpoints.get(path, set())
        # A dot in the plugin gutter column, not a line mark: highlight keys come from a pool
        # of 8 shared by all plugins, and the colours, the 6502 Code pane and the PC line
        # already use 7 of them. A click on the dot removes the breakpoint. A breakpoint
        # with a condition / ignore count is a diamond, and the note under the line says it.
        markers: dict[int, api.MarginMarker] = {}
        view.clear_decorations(BP_NOTE_KEY)
        for n in sorted(lines):
            opt = self.options.get((path, n))
            text = self.describe_options(opt) if opt else "breakpoint"
            tip = text.removeprefix("◆ ")
            markers[n - 1] = api.MarginMarker(
                icon="diamond" if opt else "dot", color=BP_COLOR,
                tooltip=f"{tip[0].upper()}{tip[1:]} (click to remove)",
                command="c64_asm.toggle_breakpoint",
            )  # fmt: skip
            if opt:
                view.annotate(BP_NOTE_KEY, n - 1, text)
        view.set_margin_markers(BP_KEY, markers)

    @staticmethod
    def describe_options(opt: wt.BreakOptions) -> str:
        parts = []
        if opt.condition:
            parts.append(f"if {opt.condition}")
        if opt.ignore:
            parts.append(f"ignore {opt.ignore} hit{'s' if opt.ignore != 1 else ''}")
        return "◆ breakpoint " + ", ".join(parts)

    def breakpoint_items(self, smap: SourceMap) -> tuple[list[dict[str, Any]], int]:
        """The breakpoints for the backend (one per address), and how many lines had no
        code."""
        items: dict[int, dict[str, Any]] = {}
        missing = 0
        for path, lines in sorted(self.breakpoints.items()):
            for line in sorted(lines):
                addr = smap.address.get((path, line))
                if addr is None:
                    missing += 1
                    continue
                opt = self.options.get((path, line)) or wt.BreakOptions()
                items.setdefault(
                    addr,
                    {
                        "id": breakpoint_id(path, line),
                        "address": addr,
                        "condition": opt.condition,
                        "ignore": opt.ignore,
                    },
                )
        return [items[a] for a in sorted(items)], missing

    def send_breakpoints(self) -> None:
        session = self.session
        if session is None:
            return
        if not session.ready:  # the start sends them; after it, the changed ones again
            session.dirty = True
            return
        if session.basic is not None:
            self.c64.basic.send_breakpoints(self, session.basic)
            return
        items, missing = self.breakpoint_items(session.smap)
        self.request("breakpoints", {"items": items}, then=self.got_errors("b"))
        if missing and self.ctx.window is not None:
            self.ctx.window.status_message(f"C64: {missing} breakpoint(s) on lines without code")

    def got_errors(self, prefix: str) -> Any:
        """The backend's answer to ``breakpoints`` / ``watchpoints``: its errors by id."""

        def done(answer: Any) -> None:
            errors = answer.get("errors") if isinstance(answer, dict) else None
            self.errors = {k: v for k, v in self.errors.items() if not k.startswith(prefix)}
            if isinstance(errors, dict):
                for k, v in list(errors.items())[:256]:
                    self.errors[str(k)[:200]] = str(v)[:300]
            if errors and self.ctx.window is not None:
                self.ctx.window.status_message(f"C64: {next(iter(errors.values()))}", 8.0)
            self.post_points()

        return done

    def find_breakpoint(self, pid: str) -> tuple[str, int] | None:
        for path, lines in self.breakpoints.items():
            for line in lines:
                if breakpoint_id(path, line) == pid:
                    return path, line
        return None

    def set_options(self, pid: str, condition: str, ignore: int) -> str | None:
        """A breakpoint's condition and hits to ignore; an error message, or None."""
        where = self.find_breakpoint(pid)
        if where is None:
            return "no such breakpoint"
        try:
            condition = vicemon.check_condition(condition)
        except ValueError as e:
            return str(e)
        self.options[where] = wt.BreakOptions(condition, max(0, min(ignore, MAX_IGNORE)))
        if not self.options[where]:
            del self.options[where]
        self.errors.pop(pid, None)
        self.breakpoints_changed()
        return None

    def remove_breakpoint(self, pid: str) -> None:
        where = self.find_breakpoint(pid)
        if where is None:
            return
        self.breakpoints[where[0]].discard(where[1])
        self.options.pop(where, None)
        self.breakpoints_changed()

    def edit_breakpoint(self, view: api.View) -> None:
        """C64: Breakpoint Condition…: the caret line's breakpoint (set if there is none)
        in the pane, its condition field focused."""
        if view.path is None:
            return
        sel = view.selections()
        line = view.line_of(sel[0].b) + 1 if sel else 1
        path = norm_path(view.path)
        lines = self.breakpoints.setdefault(path, set())
        if line not in lines:
            lines.add(line)
            self.breakpoints_changed(view)
        self.pane.focus()
        self.post_points()
        self.post({"kind": "edit_breakpoint", "id": breakpoint_id(path, line)})

    # -- watchpoints ----------------------------------------------------------------------------
    def symbols(self) -> wt.Symbols:
        return self.session.symbols if self.session is not None else wt.Symbols()

    def resolve(self, w: wt.Watch) -> None:
        try:
            w.start, w.end = wt.parse_expr(w.expr, self.symbols())
            w.error = ""
        except LookupError as e:
            w.start = w.end = None
            w.error = str(e).strip("'\"") if self.session is not None else "known when debugging"
        except ValueError as e:
            w.start = w.end = None
            w.error = str(e)

    def add_watch(self, expr: str, ops: str, condition: str = "", ignore: int = 0) -> str | None:
        """A new watchpoint; an error message, or None."""
        if len(self.watches) >= MAX_WATCHES:
            return f"at most {MAX_WATCHES} watchpoints"
        try:
            mask = wt.ops_from_text(ops)
            condition = vicemon.check_condition(condition)
        except ValueError as e:
            return str(e)
        try:
            wt.parse_expr(expr, self.symbols())
        except LookupError as e:
            if self.session is not None:  # else: a label of the program, known when debugging
                return str(e).strip("'\"")
        except ValueError as e:
            return str(e)
        w = wt.Watch(self.next_watch, expr.strip(), mask, condition=condition,
                     ignore=max(0, min(ignore, MAX_IGNORE)))  # fmt: skip
        self.next_watch += 1
        self.resolve(w)
        self.watches.append(w)
        self.watches_changed()
        return None

    def find_watch(self, wid: Any) -> wt.Watch | None:
        return next((w for w in self.watches if w.id == wid), None)

    def watches_changed(self) -> None:
        if self.session is not None:
            self.send_watchpoints()
        self.post_points()

    def send_watchpoints(self) -> None:
        if self.session is None:
            return
        if not self.session.ready:
            self.session.dirty = True
            return
        items = []
        for w in self.watches:
            self.resolve(w)
            if w.enabled and w.start is not None and w.end is not None:
                items.append({"id": w.key, "start": w.start, "end": w.end, "ops": w.ops,
                              "condition": w.condition, "ignore": w.ignore})  # fmt: skip
        self.request("watchpoints", {"items": items}, then=self.got_errors("w"))

    def cmd_add_watch(self, view: api.View | None) -> None:
        """C64: Add Watchpoint: the selection or the word at the caret (an address, a range,
        a label, a C variable), the access picked in a list; with nothing usable there, the
        pane's watchpoint field."""
        window = self.ctx.window
        text = caret_word(view) if view is not None else ""
        try:
            start, end = wt.parse_expr(text, self.symbols()) if text else (None, None)
        except (ValueError, LookupError):
            start = end = None
        if start is None or end is None or window is None:
            self.pane.focus()
            self.post_points()
            self.post({"kind": "watch_focus", "text": text})
            return
        where = f"${start:04X}" if start == end else f"${start:04X}-${end:04X}"
        items = [api.QuickItem(f"{label}: {text}", where, ops) for ops, label in WATCH_CHOICES]

        def pick(item: api.QuickItem) -> None:
            error = self.add_watch(text, str(item.payload))
            if error and self.ctx.window is not None:
                self.ctx.window.status_message(f"C64: {error}", 6.0)
            elif self.ctx.window is not None:
                self.ctx.window.status_message(f"C64: watching {text} ({where})")

        window.quick_panel(items, pick, placeholder=f"Stop on which access of {text}?")

    def post_points(self) -> None:
        """The breakpoint and watchpoint lists of the pane."""
        bps = []
        for path, lines in sorted(self.breakpoints.items()):
            for line in sorted(lines):
                pid = breakpoint_id(path, line)
                opt = self.options.get((path, line)) or wt.BreakOptions()
                bps.append(
                    {
                        "id": pid,
                        "file": Path(path).name,
                        "line": line,
                        "condition": opt.condition,
                        "ignore": opt.ignore,
                        "hits": self.hits.get(pid, 0),
                        "error": self.errors.get(pid, ""),
                    }
                )
        watches = [
            {"id": w.id, "expr": w.expr, "range": w.range_text(), "ops": wt.ops_text(w.ops),
             "condition": w.condition, "ignore": w.ignore, "enabled": w.enabled,
             "hits": self.hits.get(w.key, 0), "error": self.errors.get(w.key, w.error)}
            for w in self.watches
        ]  # fmt: skip
        self.post({"kind": "points", "breakpoints": bps[:512], "watches": watches})

    # -- the session ----------------------------------------------------------------------------
    def start(self, view: api.View) -> None:
        window = self.ctx.window
        if self.session is not None:
            if self.session.stopped:
                self.request("resume")
            elif window is not None:
                window.status_message("C64: the program is running (F6 pauses, Shift+F5 stops)")
            return
        self.c64.build(view, then=self.launch)

    def launch(self, build: asm.Build) -> None:
        window = self.ctx.window
        if build.kind == "basic":  # stops on BASIC lines: no listing, see basicsupport
            self.open_session(build, SourceMap(), basic=self.c64.basic.info_for(build))
            return
        if build.kind in ("cc65", "ca65"):
            self.launch_c(build)
            return
        if build.listing is None or not build.listing.exists():
            if window is not None:
                window.show_error(
                    "C64: debugging needs ACME, 64tass or cc65 (a listing of addresses per "
                    "line, or ld65's debug file)"
                )
            return
        listing = build.listing
        base = build.source.parent if build.source is not None else build.prg.parent
        parse = parse_acme_report if build.kind == "acme" else parse_tass_listing

        def work() -> tuple[SourceMap, wt.Symbols]:
            size = listing.stat().st_size
            if size > MAX_LISTING:
                raise ValueError(
                    f"{listing.name} is {size // (1024 * 1024)} MB, over the "
                    f"{MAX_LISTING // (1024 * 1024)} MB a listing may have"
                )
            smap = parse(listing.read_text(encoding="utf-8", errors="replace"), base)
            symbols = wt.read_labels(build.labels)
            symbols.start = wt.read_sys_address(build.prg)
            return smap, symbols

        def failed(exc: BaseException) -> None:
            if window is not None:
                window.show_error(f"C64: could not read the listing: {exc}")

        self.ctx.run_async(work, on_done=lambda r: self.open_session(build, r[0], symbols=r[1]),
                           on_error=failed)  # fmt: skip

    def launch_c(self, build: asm.Build) -> None:
        """A cc65 or ca65 build: ld65's debug file read and parsed in a worker (lines of the
        library's modules and of the build's generated assembly left out)."""
        window = self.ctx.window
        dbg = build.debug_info
        if dbg is None or not dbg.exists():
            if window is not None:
                window.show_error("C64: the build wrote no debug file (ld65 --dbgfile)")
            return
        base = build.source.parent if build.source is not None else build.prg.parent
        skip = build.prg.parent / "obj"

        def work() -> tuple[SourceMap, dbgfile.DebugInfo, wt.Symbols]:
            info = dbgfile.read(dbg, base, skip=skip)
            symbols = wt.Symbols()
            for v in info.variables:  # C globals first: a name means the variable
                symbols.addresses.setdefault(v.name, v.address)
                symbols.sizes.setdefault(v.name, max(1, v.size))
            symbols = wt.read_labels(build.labels, symbols)
            symbols.start = wt.read_sys_address(build.prg)
            return info.source_map(), info, symbols

        def failed(exc: BaseException) -> None:
            if window is not None:
                window.show_error(f"C64: could not read the debug file: {exc}")

        def done(r: tuple[SourceMap, dbgfile.DebugInfo, wt.Symbols]) -> None:
            self.open_session(build, r[0], r[1], symbols=r[2])

        self.ctx.run_async(work, on_done=done, on_error=failed)

    def open_session(
        self,
        build: asm.Build,
        smap: SourceMap,
        info: dbgfile.DebugInfo | None = None,
        *,
        symbols: wt.Symbols | None = None,
        basic: Any = None,
    ) -> None:
        """Start VICE under the debugger for ``build`` (its lines mapped by ``smap``)."""
        window = self.ctx.window
        if self.session is not None:  # F5 pressed twice while building
            return
        vice = str(self.c64.get("vice", "x64sc"))
        exe = asm.find_program(vice)
        if exe is None:
            if window is not None:
                window.show_error(f"C64: VICE not found (setting c64_asm.vice): {vice}")
            return
        self.c64.stop()  # a VICE started by Run
        try:
            wanted = int(self.c64.get("monitor_port", 0))
        except (TypeError, ValueError):
            wanted = 0
        port = monitor_port(wanted if 0 < wanted < 65536 else 0)
        if port is None:
            if window is not None:
                window.show_error(
                    f"C64: port {wanted} is in use (another VICE?); close that program or set "
                    "c64_asm.monitor_port to 0 for a free port"
                )
            return
        extra = self.c64.get("vice_args", [])
        argv = [exe, "-binarymonitor", "-binarymonitoraddress", f"ip4://{HOST}:{port}"]
        text_port = self.text_monitor_port(port)
        if text_port:
            argv += ["-remotemonitor", "-remotemonitoraddress", f"ip4://{HOST}:{text_port}"]
        argv += asm.REAL_SPEED
        argv += [str(x) for x in extra] if isinstance(extra, list) else []
        if build.labels is not None and build.labels.exists():
            argv += ["-moncommands", str(build.labels)]
        try:
            proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL)  # fmt: skip
        except OSError as e:
            if window is not None:
                window.show_error(f"C64: VICE did not start: {e}")
            return
        session = self.session = Session(proc, build, smap, info, symbols=symbols, basic=basic)
        self.hits, self.errors = {}, {}
        self.ctx.set_context("c64_asm.debugging", True)
        self.pane.focus()
        self.post({"kind": "status", "text": "Starting VICE…", "running": True})
        backend = self.backend()
        items, _ = self.breakpoint_items(smap)
        watches = []
        for w in self.watches:
            self.resolve(w)
            if w.enabled and w.start is not None and w.end is not None:
                watches.append({"id": w.key, "start": w.start, "end": w.end, "ops": w.ops,
                                "condition": w.condition, "ignore": w.ignore})  # fmt: skip
        self.post_points()
        table = info.line_table() if info is not None else None
        connect = {"host": HOST, "port": port, "timeout": 20.0, "text_port": text_port}
        start = session.symbols.start

        async def go() -> tuple[Any, Any]:
            await backend.request("connect", connect, timeout=30.0)
            b = await backend.request("breakpoints", {"items": items}, timeout=10.0)
            if start is not None:  # the watchpoints wait for the program (not the KERNAL)
                await backend.request("start_at", {"address": start}, timeout=10.0)
            w = await backend.request("watchpoints", {"items": watches}, timeout=10.0)
            if table is not None:
                await backend.request("lines", table, timeout=10.0)
            if basic is not None:  # stops on BASIC lines (no addresses: ``items`` is empty)
                b = await backend.request("basic_breakpoints", self.c64.basic.breakpoint_params(
                    self, basic), timeout=10.0)  # fmt: skip
            await backend.request("autostart", {"path": str(build.prg)}, timeout=20.0)
            # the autostart resets the machine and VICE reports stops in the KERNAL; the
            # answer to a ping comes after every event before it (one pipe, in order), so
            # the stops and resumes that count are the ones after this
            await backend.request("pause", timeout=10.0)
            session.armed = True
            await backend.request("resume", timeout=10.0)
            return b, w

        def started(answers: tuple[Any, Any]) -> None:
            self.got_errors("b")(answers[0])
            self.got_errors("w")(answers[1])
            session.ready = True
            if session.dirty and self.session is session:
                session.dirty = False
                self.send_breakpoints()
                self.send_watchpoints()
            if self.session is session and not session.stopped:
                self.post({"kind": "status", "text": "Running", "running": True})

        def failed(exc: BaseException) -> None:
            if window is not None:
                window.show_error(f"C64: could not start debugging: {exc}")
            self.end()

        self.ctx.run_async(go(), on_done=started, on_error=failed)

    def text_monitor_port(self, binary: int) -> int:
        """A free port for VICE's text monitor (its stopwatch counts the cycles between
        stops), 0 when c64_asm.cycle_counter is off (the default: VICE's text monitor has
        no authentication and commands that write files, so it is opened only when the user
        turns the counter on in their own settings)."""
        if self.c64.get("cycle_counter", False) is not True:
            return 0
        for _ in range(3):
            port = monitor_port(0) or 0
            if port and port != binary:
                return port
        return 0

    def request(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        then: Any = None,
        timeout: float = 10.0,
    ) -> None:
        if self.session is None:
            return
        backend = self.backend()

        async def call() -> Any:
            return await backend.request(method, params, timeout=timeout)

        def failed(exc: BaseException) -> None:
            if self.ctx.window is not None:
                self.ctx.window.status_message(f"C64: {method} failed: {exc}", 6.0)

        self.ctx.run_async(call(), on_done=then, on_error=failed)

    def on_event(self, event: Any) -> None:
        session = self.session
        if session is None or not isinstance(event, dict):
            return
        kind = event.get("kind")
        if kind == "closed":
            self.end()
        elif kind == "errors" and isinstance(event.get("errors"), dict):
            self.got_errors("w")({"errors": event["errors"]})
        elif kind in ("stopped", "jam") and session.running:
            session.stopped, session.pc = True, event.get("pc")
            hits = event.get("hits")
            session.hit = [str(h)[:200] for h in hits[:16]] if isinstance(hits, list) else []
            session.stops += 1
            self.ctx.set_context("c64_asm.stopped", True)
            self.refresh(jam=kind == "jam")
        elif kind == "resumed" and session.armed:
            session.running = True
            session.stopped = False
            self.ctx.set_context("c64_asm.stopped", False)
            self.clear_pc()
            self.post({"kind": "status", "text": "Running", "running": True})

    def step(self, mode: str) -> None:
        """Step ``over`` / ``into`` / ``out``: by C lines in a C program (the backend's
        ``c_step``), else by instructions; ``instruction``: one instruction in both."""
        session = self.session
        if session is None or not session.stopped:
            return
        if mode == "instruction":
            self.request("step", {"over": False})
        elif session.basic is not None:
            self.c64.basic.step(self, mode)
        elif session.info is not None and session.info.c_lines and self.in_c(session):
            self.request("c_step", {"mode": mode}, timeout=C_STEP_TIMEOUT)
        elif mode == "out":
            self.request("step_out")
        else:
            self.request("step", {"over": mode == "over"})

    def run_to_cursor(self, view: api.View) -> None:
        """C64: Run to Cursor: on to the caret's line (a temporary checkpoint); the pane and
        the status bar then show the cycles it took (VICE's stopwatch)."""
        session = self.session
        window = self.ctx.window
        if session is None or not session.stopped or view.path is None:
            if window is not None:
                window.status_message("C64: stop the program first (a breakpoint, F6)")
            return
        sel = view.selections()
        line = view.line_of(sel[0].b) + 1 if sel else 1
        addr = session.smap.address.get((norm_path(view.path), line))
        if addr is None:
            if window is not None:
                window.status_message(f"C64: no code on line {line}")
            return
        if session.pc is not None and session.clock is not None:
            session.measure = (session.pc, session.clock)
        elif session.clock is None and window is not None:
            window.status_message(
                "C64: running to the caret; no cycle count (setting c64_asm.cycle_counter is off)",
                6.0,
            )
        self.request("run_to", {"address": addr})

    @staticmethod
    def in_c(session: Session) -> bool:
        """Whether the program stopped on a C line (or in library code): F10 / F11 /
        Shift+F11 step by C lines there, by instructions in the program's ``.s`` files."""
        info = session.info
        where = session.smap.line_of.get(session.pc) if session.pc is not None else None
        return info is None or where is None or where not in info.asm_lines

    def shown_variables(self) -> list[dbgfile.Variable]:
        session = self.session
        if session is None or session.info is None:
            return []
        return session.info.variables[:MAX_SHOWN_VARIABLES]

    def refresh(self, *, jam: bool = False) -> None:
        params: dict[str, Any] = {
            "memory_start": self.memory_start,
            "memory_length": MEMORY_LENGTH,
            "disasm_length": 48,
        }
        shown = self.shown_variables()
        if shown:
            params["variables"] = [[v.address, v.size] for v in shown]
        session = self.session
        if session is not None and any(h.startswith("w") for h in session.hit):
            params["zero_page"] = True  # a (zp),Y access: its pointer
        self.request("state", params, then=lambda st: self.show_state(st, jam))
        if self.screen_tab:
            self.request("screen", then=self.show_screen)

    def show_screen(self, data: Any) -> None:
        msg = valid_screen(data)
        if msg is not None and self.session is not None:
            self.post(msg)

    def changed_bytes(self, session: Session, start: int, mem: bytes) -> list[int]:
        """The offsets in the memory window whose bytes differ from the stop before."""
        now = session.memory_now
        if now is None:  # the first stop: its own first window is the base (pokes light up)
            session.memory_base = (start, mem)
        elif now[2] != session.stops:  # a new stop: the window at the last one is the base
            session.memory_base = (now[0], now[1])
        session.memory_now = (start, mem, session.stops)
        base = session.memory_base
        if base is None:
            return []
        b_start, b_mem = base
        out = []
        for i, value in enumerate(mem):
            j = start + i - b_start
            if 0 <= j < len(b_mem) and b_mem[j] != value:
                out.append(i)
        return out

    def describe_hit(self, session: Session, state: dict[str, Any], regs: dict[str, int]) -> str:
        """What stopped the program: a watchpoint's access (the instruction, read or
        write, its line), a breakpoint's condition / hit count."""
        parts = []
        pc = int(regs.get("PC", 0))
        try:
            before = bytes.fromhex(str(state.get("before") or ""))[-3:]
            zp = bytes.fromhex(str(state.get("zero_page") or ""))[:256]
        except ValueError:
            before, zp = b"", b""
        for pid in session.hit:
            if pid.startswith("w"):
                w = next((x for x in self.watches if x.key == pid), None)
                if w is None or w.start is None or w.end is None:
                    continue
                acc = wt.find_access(before, pc, regs, zp, w.start, w.end, w.ops)
                text = f"Watchpoint {w.expr} ({w.range_text()})"
                if acc is None:
                    parts.append(f"{text}: accessed by the instruction before ${pc:04X}")
                    continue
                where = session.smap.nearest_line(acc.pc)
                at = f" ({Path(where[0]).name}:{where[1]})" if where else ""
                if acc.kind == "execute":
                    parts.append(f"{text}: executed at ${acc.pc:04X}{at}")
                else:
                    parts.append(f"{text}: {acc.kind} of ${acc.address:04X} by {acc.text} "
                                 f"at ${acc.pc:04X}{at}")  # fmt: skip
            else:
                where = self.find_breakpoint(pid)
                if where is None:
                    continue
                opt = self.options.get(where)
                if opt:
                    n = self.hits.get(pid, 0)
                    parts.append(f"Breakpoint {Path(where[0]).name}:{where[1]} "
                                 f"({self.describe_options(opt)[13:]}; hit {n})")  # fmt: skip
        return "; ".join(parts)

    def show_state(self, state: Any, jam: bool = False) -> None:
        session = self.session
        if session is None or not isinstance(state, dict):
            return
        hits = state.get("hits")
        if isinstance(hits, dict):
            self.hits = {str(k)[:200]: int(v) for k, v in list(hits.items())[:1024]
                         if isinstance(v, int)}  # fmt: skip
        regs = state.get("registers", {})
        pc = int(regs.get("PC", session.pc or 0))
        mem = state.get("memory", {})
        try:
            mem_start = int(mem.get("start", self.memory_start)) & 0xFFFF
            mem_bytes = bytes.fromhex(str(mem.get("bytes", "")))[:1024]
        except ValueError:
            mem_start, mem_bytes = self.memory_start, b""
        changed = self.changed_bytes(session, mem_start, mem_bytes)
        clock = state.get("clock")
        cycles = None
        measured = ""
        if isinstance(clock, int):
            if session.clock_at != session.stops:  # the first state of this stop
                session.clock_before, session.clock = session.clock, clock
                session.clock_at = session.stops
                if session.measure is not None:
                    from_pc, from_clock = session.measure
                    if clock >= from_clock:
                        measured = f"{clock - from_clock} cycles from ${from_pc:04X} to ${pc:04X}"
                    session.measure = None
            now, before = session.clock, session.clock_before
            if now is not None and before is not None and now >= before:
                cycles = now - before
        hit = self.describe_hit(session, state, regs)
        self.post_points()  # the hit counts
        # the same for assembly, C and BASIC: changed bytes, cycles, what stopped it
        common = {
            "memory": {"start": mem_start, "bytes": mem_bytes.hex(), "changed": changed},
            "hit": hit, "cycles": cycles, "measured": measured,
        }  # fmt: skip
        if measured and self.ctx.window is not None:
            self.ctx.window.status_message(f"C64: {measured}", 10.0)
        if session.basic is not None:  # the BASIC line and variables (read from VICE first)
            self.c64.basic.show_state(self, session, state, jam, common)
            return
        where = session.smap.nearest_line(pc)
        code = state.get("code", {})
        rows = []
        for d in disasm.disassemble(
            bytes.fromhex(code.get("bytes", "")), int(code.get("start", pc)), 16
        ):
            line = session.smap.line_of.get(d.address)
            rows.append({"address": d.address, "bytes": d.bytes.hex(" "), "text": d.text,
                         "line": line[1] if line else None})  # fmt: skip
        values = state.get("variables") or []
        variables = []
        for v, raw in zip(self.shown_variables(), values, strict=False):
            data = bytes.fromhex(raw) if isinstance(raw, str) else b""
            variables.append(
                {
                    "name": v.name,
                    "address": v.address,
                    "size": v.size,
                    "bytes": data[:16].hex(" "),
                    "value": dbgfile.format_value(data),
                }
            )
        self.post({
            "kind": "state", "registers": regs, "code": rows, "jam": jam,
            "where": {"file": Path(where[0]).name, "line": where[1]} if where else None,
            "variables": variables, **common,
        })  # fmt: skip
        if where is not None:
            self.show_pc(Path(where[0]), where[1])

    def show_pc(self, path: Path, line: int) -> None:
        window = self.ctx.window
        if window is None:
            return

        def mark(view: api.View) -> None:
            self.clear_pc()
            view.mark_lines(PC_KEY, [line - 1], color=PC_COLOR)
            view.scroll_to_line(line - 1, at="center")

        view = next(
            (
                v
                for v in window.views()
                if v.path is not None and norm_path(v.path) == norm_path(path)
            ),
            None,
        )
        if view is not None:
            view.activate()
            mark(view)
        else:
            window.open_file(path, line=line - 1).then(mark, lambda err: self.pc_failed(path, err))

    def pc_failed(self, path: Path, err: BaseException) -> None:
        """The source of a stop could not be opened: said once per file and session."""
        key = norm_path(path)
        if key not in self.pc_missing:
            self.pc_missing.add(key)
            self.ctx.log.warning(f"debugger: cannot show {path}: {err}")

    def clear_pc(self) -> None:
        window = self.ctx.window
        for v in window.views() if window is not None else []:
            v.clear_decorations(PC_KEY)

    def stop(self) -> None:
        if self.session is None:
            return
        session = self.session
        self.request("quit")
        if session.vice.poll() is None:
            session.vice.terminate()
        self.end()

    def end(self) -> None:
        session, self.session = self.session, None
        self.pc_missing.clear()
        if session is not None and session.vice.poll() is None:
            session.vice.terminate()
        self.ctx.set_context("c64_asm.debugging", False)
        self.ctx.set_context("c64_asm.stopped", False)
        self.clear_pc()
        self.post(
            {
                "kind": "status",
                "text": "Not debugging (F5 in an assembly or C file starts)",
                "running": False,
            }
        )

    # -- the pane -------------------------------------------------------------------------------
    def post(self, msg: dict[str, Any]) -> None:
        self.pane.post(msg)

    def point_message(self, kind: str, msg: dict[str, Any]) -> None:
        """The pane's breakpoint and watchpoint lists: add, remove, enable, edit (every
        field checked: types, lengths, ranges)."""
        error: str | None = None
        condition = msg.get("condition", "")
        ignore = msg.get("ignore", 0)
        if not isinstance(condition, str) or len(condition) > 2 * vicemon.MAX_CONDITION:
            return
        if isinstance(ignore, bool) or not isinstance(ignore, int):
            return
        if kind == "watch_add":
            text, ops = msg.get("text"), msg.get("ops")
            if not isinstance(text, str) or not isinstance(ops, str):
                return
            error = self.add_watch(text, ops, condition, ignore)
        elif kind == "bp_edit" and isinstance(msg.get("id"), str):
            error = self.set_options(msg["id"], condition, ignore)
        elif kind == "bp_remove" and isinstance(msg.get("id"), str):
            self.remove_breakpoint(msg["id"])
        else:
            w = self.find_watch(msg.get("id")) if isinstance(msg.get("id"), int) else None
            if w is None:
                return
            if kind == "watch_remove":
                self.watches.remove(w)
            elif kind == "watch_toggle" and isinstance(msg.get("enabled"), bool):
                w.enabled = msg["enabled"]
            elif kind == "watch_edit":
                try:
                    w.condition = vicemon.check_condition(condition)
                except ValueError as e:
                    error = str(e)
                else:
                    w.ignore = max(0, min(ignore, MAX_IGNORE))
                    self.errors.pop(w.key, None)
            else:
                return
            if error is None:
                self.watches_changed()
        if error:
            self.post({"kind": "point_error", "text": error})

    def poke(self, msg: dict[str, Any]) -> None:
        """A byte typed into the memory view (only while stopped), then the state again."""
        address, value = msg.get("address"), msg.get("value")
        session = self.session
        if session is None or not session.stopped:
            return
        if not all(isinstance(v, int) and not isinstance(v, bool) for v in (address, value)):
            return
        if not (0 <= address <= 0xFFFF and 0 <= value <= 0xFF):  # type: ignore[operator]
            return
        self.request("poke", {"address": address, "bytes": [value]},
                     then=lambda _: self.refresh())  # fmt: skip

    def goto(self, text: str) -> None:
        """The memory view's go-to field: an address or a label (C variable)."""
        try:
            start, _ = wt.parse_expr(text[: wt.MAX_EXPR], self.symbols())
        except (ValueError, LookupError) as e:
            self.post({"kind": "point_error", "text": str(e).strip("'\"")})
            return
        self.memory_start = max(0, min(start, 0x10000 - MEMORY_LENGTH))
        if self.session is not None and self.session.stopped:
            self.refresh()

    def from_pane(self, msg: Any) -> None:
        if not isinstance(msg, dict):
            return
        kind = msg.get("kind")
        if kind == "ready":
            self.screen_tab = False
            if self.session is None:
                self.end()
            elif self.session.stopped:
                self.refresh()
            self.post_points()
        elif kind in POINT_MESSAGES:
            self.point_message(kind, msg)
        elif kind == "tab" and msg.get("tab") in ("memory", "screen"):
            self.screen_tab = msg["tab"] == "screen"
            if self.screen_tab and self.session is not None and self.session.stopped:
                self.request("screen", then=self.show_screen)
        elif kind == "poke":
            self.poke(msg)
        elif kind == "goto" and isinstance(msg.get("text"), str):
            self.goto(msg["text"])
        elif kind in ("resume", "pause"):
            self.request(kind)
        elif kind == "step_out":
            self.step("out")
        elif kind == "step":
            self.step("over" if msg.get("over") else "into")
        elif kind == "instruction":
            self.step("instruction")
        elif kind == "stop":
            self.stop()
        elif kind == "memory" and isinstance(msg.get("start"), int):
            self.memory_start = max(0, min(int(msg["start"]), 0x10000 - MEMORY_LENGTH))
            if self.session is not None and self.session.stopped:
                self.refresh()
