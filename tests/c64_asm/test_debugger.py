"""The debugger, sprite editor and disk image glue on a fake editor (a stand-in backend, VICE
and c1541)."""

from __future__ import annotations

import socket
from pathlib import Path
from typing import Any, ClassVar

import pytest
from untitled3000 import api

from c64_asm import assemblers as asm
from c64_asm import debugger as dbg
from c64_asm import listing, sprite
from c64_asm import main as plugin

from .test_debug_parts import ACME_REPORT, SPRITE_LINES
from .test_plugin import MANIFEST, View, start


class Marks(View):
    def __init__(self, text: str, path: Path) -> None:
        super().__init__(text, path)
        self.marks: dict[str, list[int]] = {}

    def mark_lines(self, key: str, lines: Any, *, color: str | None = None) -> None:
        self.marks[key] = list(lines)

    def clear_decorations(self, key: str | None = None) -> None:
        self.marks.pop(key or "", None)


SRC = (
    '!to "multi.prg", cbm\n*= $0801\n!byte 0\nstart   jsr sub\nloop    inc $d020\n'
    "        jmp loop\n"
)


def setup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Any, Any, Marks, plugin.C64]:
    ctx, window, _ = start(tmp_path)
    window._views.clear()
    path = tmp_path / "multi.asm"
    path.write_text(SRC)
    view = Marks(SRC, path)
    window._views.append(view)
    c64 = plugin.PLUGIN
    assert c64 is not None
    monkeypatch.setattr(dbg.asm, "find_program", lambda n: f"/bin/{n}")
    return ctx, window, view, c64


class FakeVice:
    started: ClassVar[list[list[str]]] = []

    def __init__(self, argv: list[str], **kw: Any) -> None:
        FakeVice.started.append(argv)
        self.alive = True

    def poll(self) -> int | None:
        return None if self.alive else 0

    def terminate(self) -> None:
        self.alive = False


def build_for(tmp_path: Path) -> asm.Build:
    out = tmp_path / "build"
    out.mkdir(exist_ok=True)
    (out / "multi.prg").write_bytes(b"\x01\x08")
    (out / "multi.lst").write_text(ACME_REPORT)
    (out / "multi.vs").write_text("al C:080d .start\n")
    return asm.Build("acme", [], out / "multi.prg", out / "multi.vs", out / "multi.lst",
                     tmp_path / "multi.asm")  # fmt: skip


def caret(view: Marks, line: int) -> None:
    at = view.line_region(line).a
    view.set_selections([api.Region(at, at)])


def test_breakpoints_are_marked(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ctx, window, view, _ = setup(tmp_path, monkeypatch)
    caret(view, 4)
    ctx._commands.registered["c64_asm.toggle_breakpoint"].fn(
        api.CommandContext(window, view, "key")
    )
    (dot,) = view.markers[dbg.BP_KEY].values()
    assert list(view.markers[dbg.BP_KEY]) == [4] and dot.icon == "dot"
    assert dot.command == "c64_asm.toggle_breakpoint" and dbg.BP_KEY not in view.marks
    toggle = ctx._commands.registered["c64_asm.toggle_breakpoint"].fn
    toggle(api.CommandContext(window, view, "key"))
    assert view.markers[dbg.BP_KEY] == {}
    # a click on a dot in the gutter passes its (0-based) line, wherever the caret is
    toggle(api.CommandContext(window, view, "gutter"), line=1)
    assert list(view.markers[dbg.BP_KEY]) == [1]
    toggle(api.CommandContext(window, view, "gutter"), line=1)
    assert view.markers[dbg.BP_KEY] == {}
    toggle(api.CommandContext(window, view, "gutter"), line=999)  # out of range: nothing
    toggle(api.CommandContext(window, view, "gutter"), line=True)  # not a line: the caret's
    assert list(view.markers[dbg.BP_KEY]) == [4]


def test_the_plugin_needs_few_highlight_slots() -> None:
    """The editor has 8 highlight slots shared by all plugins, and a key keeps its slot once
    used. Only the syntax colours and the PC line may take one; everything else uses margin
    or region markers."""
    import ast

    folder = Path(plugin.__file__).parent
    keys: set[str] = set()
    for file in folder.rglob("*.py"):
        for node in ast.walk(ast.parse(file.read_text(encoding="utf-8"))):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr in ("highlight", "mark_lines")
                and node.args
            ):
                keys.add(ast.unparse(node.args[0]))
    # BASIC paints with the assembly colour keys (``KEY_COLOR`` has the same names)
    assert keys == {"f'{NAME}.{cls}'", "f'{NAME}.{key}'", "PC_KEY"}
    from c64_asm import basicsupport

    assert set(basicsupport.KEY_COLOR) <= set(plugin.COLORS)
    assert len(plugin.COLORS) + 1 <= 7


def test_a_debug_session(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ctx, _, view, c64 = setup(tmp_path, monkeypatch)
    monkeypatch.setattr(dbg.subprocess, "Popen", FakeVice)
    FakeVice.started.clear()
    caret(view, 4)  # line 5: loop inc $d020
    c64.debugger.toggle_breakpoint(view)
    c64.debugger.launch(build_for(tmp_path))
    ctx.drain()  # the listing, read in a worker
    ctx.drain()  # connect, breakpoints, autostart, pause, resume
    argv = FakeVice.started[-1]
    assert argv[:3] == ["/bin/x64sc", "-binarymonitor", "-binarymonitoraddress"]
    # a free port picked for this session, and the backend connects to that one
    port = int(argv[3].removeprefix("ip4://127.0.0.1:"))
    assert port > 0
    # no text monitor by default (no authentication, commands that write files)
    assert "-remotemonitor" not in argv and "-remotemonitoraddress" not in argv
    assert ctx.dbg.calls[0] == (
        "connect",
        {"host": "127.0.0.1", "port": port, "timeout": 20.0, "text_port": 0},
    )
    assert "-moncommands" in argv and str(tmp_path / "build" / "multi.prg") not in argv
    assert argv[4:6] == ["+warp", "+autostart-warp"]  # 100 % speed
    backend = ctx.dbg
    assert [m for m, _ in backend.calls] == [
        "connect",
        "breakpoints",
        "watchpoints",
        "autostart",
        "pause",
        "resume",
    ]
    bp = dbg.breakpoint_id(listing.norm_path(tmp_path / "multi.asm"), 5)
    assert backend.calls[1][1] == {
        "items": [{"id": bp, "address": 0x0810, "condition": "", "ignore": 0}]
    }
    assert backend.calls[2][1] == {"items": []}
    assert ("c64_asm.debugging", True) in ctx.contexts
    # it stops at the breakpoint
    backend.state_answer = {
        "registers": {"PC": 0x0810, "A": 1, "X": 0, "Y": 0, "SP": 0xF4, "FL": 0x22},
        "memory": {"start": 0x0400, "bytes": "2020"},
        "code": {"start": 0x0810, "bytes": "ee20d04c1008"},
    }
    backend.event({"kind": "resumed", "pc": 0xFD75})  # after our resume
    backend.event({"kind": "stopped", "pc": 0x0810})
    ctx.drain()
    pane = ctx.panes["debug"]
    state = pane.posted[-1]
    assert state["kind"] == "state" and state["where"] == {"file": "multi.asm", "line": 5}
    assert [r["text"] for r in state["code"]] == ["INC $d020", "JMP $0810"]
    assert state["code"][0]["line"] == 5
    assert view.marks[dbg.PC_KEY] == [4] and ("c64_asm.stopped", True) in ctx.contexts
    # buttons
    pane.send({"kind": "step", "over": True})
    pane.send({"kind": "memory", "start": 0xD000})
    ctx.drain()
    assert backend.calls[-2] == ("step", {"over": True})
    assert backend.calls[-1][0] == "state" and backend.calls[-1][1]["memory_start"] == 0xD000
    backend.event({"kind": "resumed", "pc": 0x0813})
    assert dbg.PC_KEY not in view.marks and ("c64_asm.stopped", False) in ctx.contexts
    # a breakpoint set while it runs goes to VICE at once
    caret(view, 3)
    c64.debugger.toggle_breakpoint(view)
    ctx.drain()
    assert backend.calls[-1][0] == "breakpoints"
    assert [i["address"] for i in backend.calls[-1][1]["items"]] == [0x080D, 0x0810]
    # VICE closes
    backend.event({"kind": "closed"})
    assert c64.debugger.session is None and ("c64_asm.debugging", False) in ctx.contexts


def test_stops_before_the_program_starts_are_ignored(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx, _, _, c64 = setup(tmp_path, monkeypatch)
    monkeypatch.setattr(dbg.subprocess, "Popen", FakeVice)
    c64.debugger.launch(build_for(tmp_path))
    ctx.drain()  # the listing, read in a worker
    ctx.dbg.event({"kind": "stopped", "pc": 0xFD75})  # connecting stops VICE in the KERNAL
    assert not c64.debugger.session.stopped  # type: ignore[union-attr]
    ctx.drain()  # the start goes on: connect, breakpoints, autostart, pause, resume
    assert c64.debugger.session.armed  # type: ignore[union-attr]
    ctx.dbg.event({"kind": "stopped", "pc": 0xFD70})  # armed, but VICE has not resumed yet
    assert not c64.debugger.session.stopped  # type: ignore[union-attr]


def test_kickassembler_cannot_debug(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _, window, _, c64 = setup(tmp_path, monkeypatch)
    b = build_for(tmp_path)
    c64.debugger.launch(asm.Build("kickass", [], b.prg, b.labels, None, b.source))
    assert window.errors[-1].startswith("C64: debugging needs ACME, 64tass or cc65")
    assert c64.debugger.session is None


def test_sprite_editor_round_trip(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ctx, window, view, _ = setup(tmp_path, monkeypatch)
    text = SRC + "sprite\n" + SPRITE_LINES + "\n"
    view.set_text(text)  # type: ignore[attr-defined]
    a = text.index("        !byte %1111")
    view.set_selections([api.Region(a, len(text))])
    ctx._commands.registered["c64_asm.sprite_editor"].fn(
        api.CommandContext(window, view, "palette")
    )
    pane = ctx.panes["sprite"]
    assert pane.focused == 1 and pane.posted[-1]["kind"] == "sprite"
    data = pane.posted[-1]["bytes"]
    new = [0xFF] * 63
    before = view.text()
    pane.send({"kind": "insert", "bytes": ["x"] * 63})  # not bytes: ignored
    assert view.text() == before
    pane.send({"kind": "insert", "bytes": new, "multi": False})
    assert view.text().endswith(sprite.format_sprite(new, "!byte"))
    inserted = view.text().split("sprite\n", 1)[1]
    assert sprite.sprite_from(inserted) == new and data[0] == 0xF0


def test_build_disk(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ctx, window, _, c64 = setup(tmp_path, monkeypatch)
    monkeypatch.setattr(plugin.asm, "find_program", lambda n: f"/bin/{n}")
    ran: list[list[str]] = []

    class Done:
        returncode = 0
        stdout = stderr = ""

    def run(argv: list[str], **kw: Any) -> Done:
        ran.append(argv)
        Path(argv[4]).write_bytes(b"\x00" * 174848)
        return Done()

    monkeypatch.setattr(plugin.subprocess, "run", run)
    c64.make_disk(build_for(tmp_path))
    ctx.drain()
    assert ran[0][:3] == ["/bin/c1541", "-format", "multi,01"]
    assert window.statuses[-1] == 'C64: multi.d64 written; LOAD"multi",8,1'


def test_the_monitor_port() -> None:
    with socket.socket() as busy:
        busy.bind(("127.0.0.1", 0))
        busy.listen()
        taken = busy.getsockname()[1]
        assert dbg.monitor_port(taken) is None
        free = dbg.monitor_port(0)
        assert free is not None and free != taken
    assert dbg.monitor_port(taken) == taken  # free again


def test_a_busy_monitor_port_is_reported(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A second VICE listening on the configured port: no attaching to it."""
    ctx, window, _, c64 = setup(tmp_path, monkeypatch)
    monkeypatch.setattr(dbg.subprocess, "Popen", FakeVice)
    FakeVice.started.clear()
    with socket.socket() as other:
        other.bind(("127.0.0.1", 0))
        other.listen()
        port = other.getsockname()[1]
        ctx.settings.own["monitor_port"] = port
        c64.debugger.launch(build_for(tmp_path))
        ctx.drain()
        ctx.drain()
    assert FakeVice.started == [] and ctx.dbg.calls == []
    assert c64.debugger.session is None
    assert f"port {port} is in use" in window.errors[-1]


def test_a_huge_listing_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ctx, window, _, c64 = setup(tmp_path, monkeypatch)
    monkeypatch.setattr(dbg.subprocess, "Popen", FakeVice)
    monkeypatch.setattr(dbg, "MAX_LISTING", 10)
    FakeVice.started.clear()
    c64.debugger.launch(build_for(tmp_path))
    ctx.drain()
    assert FakeVice.started == [] and c64.debugger.session is None
    assert window.errors[-1].startswith("C64: could not read the listing:")


def a_session(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Any, Any, Marks, Any]:
    """A debug session stopped at $0810 (line 5) of the fake build."""
    ctx, window, view, c64 = setup(tmp_path, monkeypatch)
    monkeypatch.setattr(dbg.subprocess, "Popen", FakeVice)
    b = build_for(tmp_path)
    (tmp_path / "build" / "multi.vs").write_text("al C:d020 .border\nal C:080d .start\n")
    c64.debugger.launch(b)
    ctx.drain()
    ctx.drain()
    ctx.dbg.event({"kind": "resumed", "pc": 0xFD75})
    return ctx, window, view, c64


def test_watchpoints_from_the_pane(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ctx, _window, _view, c64 = setup(tmp_path, monkeypatch)
    pane = ctx.panes["debug"]
    d = c64.debugger
    # before a session: an address is fine, a label waits for the program's labels
    pane.send({"kind": "watch_add", "text": "$D020", "ops": "w"})
    pane.send({"kind": "watch_add", "text": "border", "ops": "rw", "condition": "A == $20"})
    assert [(w.expr, w.start, w.ops, w.condition) for w in d.watches] == [
        ("$D020", 0xD020, 2, ""), ("border", None, 3, "A == $20"),
    ]  # fmt: skip
    points = pane.posted[-1]
    assert points["kind"] == "points" and points["watches"][1]["error"] == "known when debugging"
    # bad input: an error for the pane, nothing added
    for bad in [
        {"kind": "watch_add", "text": "$D020", "ops": "q"},
        {"kind": "watch_add", "text": "$1-", "ops": "w"},
        {"kind": "watch_add", "text": "$D020", "ops": "w", "condition": "A == 1; x"},
    ]:
        pane.send(bad)
        assert pane.posted[-1]["kind"] == "point_error"
    pane.send({"kind": "watch_add", "text": 5, "ops": "w"})  # not text: ignored
    pane.send({"kind": "watch_add", "text": "$1", "ops": "w", "ignore": "3"})
    pane.send({"kind": "watch_toggle", "id": "1", "enabled": False})  # id is a number
    assert len(d.watches) == 2 and d.watches[0].enabled
    pane.send({"kind": "watch_toggle", "id": 1, "enabled": False})
    pane.send({"kind": "watch_edit", "id": 2, "condition": "X > 5", "ignore": 70000})
    assert not d.watches[0].enabled and (d.watches[1].condition, d.watches[1].ignore) == (
        "X > 5", 0xFFFF,
    )  # fmt: skip
    pane.send({"kind": "watch_remove", "id": 1})
    assert [w.id for w in d.watches] == [2]
    # the session: the label resolves; the watchpoints wait for the program's start
    monkeypatch.setattr(dbg.subprocess, "Popen", FakeVice)
    b = build_for(tmp_path)
    b.prg.write_bytes(bytes.fromhex("01080c080a009e32303631000000a200"))
    (tmp_path / "build" / "multi.vs").write_text("al C:d020 .border\n")
    d.launch(b)
    ctx.drain()
    ctx.drain()
    calls = dict(ctx.dbg.calls)
    assert calls["start_at"] == {"address": 2061}
    assert calls["watchpoints"] == {"items": [
        {"id": "w2", "start": 0xD020, "end": 0xD020, "ops": 3, "condition": "X > 5",
         "ignore": 0xFFFF},
    ]}  # fmt: skip
    names = [m for m, _ in ctx.dbg.calls]
    assert names.index("start_at") < names.index("watchpoints") < names.index("autostart")
    # the backend reports a condition VICE refused when it set them
    ctx.dbg.event({"kind": "errors", "errors": {"w2": "VICE did not accept the condition"}})
    assert pane.posted[-1]["watches"][0]["error"] == "VICE did not accept the condition"
    pane.send({"kind": "watch_add", "text": "nolabel", "ops": "w"})
    assert pane.posted[-1] == {"kind": "point_error", "text": "unknown label: nolabel"}


def test_a_watchpoint_hit_and_the_pane(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ctx, _window, _view, c64 = a_session(tmp_path, monkeypatch)
    d = c64.debugger
    pane = ctx.panes["debug"]
    assert d.add_watch("border", "w") is None
    ctx.drain()
    backend = ctx.dbg
    assert backend.calls[-1] == ("watchpoints", {"items": [
        {"id": "w1", "start": 0xD020, "end": 0xD020, "ops": 2, "condition": "", "ignore": 0}
    ]})  # fmt: skip
    backend.state_answer = {
        "registers": {"PC": 0x0813, "X": 1, "Y": 0},
        "memory": {"start": 0x0400, "bytes": "0102"},
        "code": {"start": 0x0813, "bytes": "ad20d0"},
        "before": "8e20d0",
        "zero_page": "00" * 256,
        "hits": {"w1": 1},
        "clock": 1000,
    }
    backend.event({"kind": "stopped", "pc": 0x0813, "hits": ["w1"]})
    ctx.drain()
    assert backend.calls[-1][0] == "state" and backend.calls[-1][1]["zero_page"] is True
    state = pane.posted[-1]
    assert state["hit"] == (
        "Watchpoint border ($D020): write of $D020 by STX $d020 at $0810 (multi.asm:5)"
    )
    assert state["cycles"] is None and state["memory"]["changed"] == []
    assert pane.posted[-2]["watches"][0]["hits"] == 1
    # the next stop: changed bytes and the cycles between the stops
    backend.event({"kind": "resumed", "pc": 0x0813})
    backend.state_answer = {**backend.state_answer, "memory": {"start": 0x0400, "bytes": "0103"},
                            "clock": 1013, "hits": {"w1": 2}}  # fmt: skip
    backend.event({"kind": "stopped", "pc": 0x0813, "hits": ["w1"]})
    ctx.drain()
    state = pane.posted[-1]
    assert state["memory"]["changed"] == [1] and state["cycles"] == 13
    # a poke (only while stopped, checked) and a state again: still against the last stop
    for bad in [{"address": 0x10000, "value": 1}, {"address": 1, "value": 256},
                {"address": "1", "value": 1}, {"address": 1, "value": True}]:  # fmt: skip
        pane.send({"kind": "poke", **bad})
    pane.send({"kind": "poke", "address": 0xD020, "value": 2})
    ctx.drain()  # the poke
    ctx.drain()  # then the state
    assert [c for c in backend.calls if c[0] == "poke"] == [
        ("poke", {"address": 0xD020, "bytes": [2]})
    ]
    assert backend.calls[-1][0] == "state"
    assert pane.posted[-1]["cycles"] == 13 and pane.posted[-1]["memory"]["changed"] == [1]
    # go to a label
    pane.send({"kind": "goto", "text": "start"})
    ctx.drain()
    assert backend.calls[-1][1]["memory_start"] == 0x080D
    pane.send({"kind": "goto", "text": "$zz"})
    assert pane.posted[-1]["kind"] == "point_error"


def test_breakpoint_conditions(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ctx, window, view, c64 = a_session(tmp_path, monkeypatch)
    d = c64.debugger
    pane = ctx.panes["debug"]
    annotations: dict[int, str] = {}
    view.annotate = lambda key, line, text: annotations.__setitem__(line, text)  # type: ignore[method-assign]
    caret(view, 4)  # line 5
    ctx._commands.registered["c64_asm.edit_breakpoint"].fn(api.CommandContext(window, view, "key"))
    bid = dbg.breakpoint_id(listing.norm_path(view.path), 5)  # type: ignore[arg-type]
    assert d.breakpoints[listing.norm_path(view.path)] == {5}  # type: ignore[arg-type]
    assert pane.posted[-1] == {"kind": "edit_breakpoint", "id": bid} and pane.focused
    pane.send({"kind": "bp_edit", "id": bid, "condition": "X == $20", "ignore": 2})
    ctx.drain()
    assert ctx.dbg.calls[-1] == ("breakpoints", {"items": [
        {"id": bid, "address": 0x0810, "condition": "X == $20", "ignore": 2}
    ]})  # fmt: skip
    (mark,) = view.markers[dbg.BP_KEY].items()
    assert mark[0] == 4 and mark[1].icon == "diamond"
    assert mark[1].tooltip == "Breakpoint if X == $20, ignore 2 hits (click to remove)"
    assert annotations[4] == "◆ breakpoint if X == $20, ignore 2 hits"
    pane.send({"kind": "bp_edit", "id": bid, "condition": "X == `id`", "ignore": 0})
    assert pane.posted[-1]["kind"] == "point_error"
    pane.send({"kind": "bp_edit", "id": bid, "condition": "x" * 500, "ignore": 0})  # too long
    pane.send({"kind": "bp_edit", "id": bid, "condition": "", "ignore": True})  # not a number
    assert ctx.dbg.calls[-1][1]["items"][0]["condition"] == "X == $20"
    # the stop it makes says so
    ctx.dbg.state_answer = {"registers": {"PC": 0x0810}, "memory": {}, "code": {},
                            "hits": {bid: 3}}  # fmt: skip
    ctx.dbg.event({"kind": "stopped", "pc": 0x0810, "hits": [bid]})
    ctx.drain()
    assert pane.posted[-1]["hit"] == "Breakpoint multi.asm:5 (if X == $20, ignore 2 hits; hit 3)"
    # VICE refused it
    d.got_errors("b")({"errors": {bid: "VICE did not accept the condition: X == $20"}})
    assert pane.posted[-1]["breakpoints"][0]["error"].startswith("VICE did not accept")
    pane.send({"kind": "bp_remove", "id": bid})
    ctx.drain()
    assert ctx.dbg.calls[-1] == ("breakpoints", {"items": []}) and d.options == {}


class PickWindow:
    def __init__(self, window: Any) -> None:
        self.window = window
        self.items: list[api.QuickItem] = []
        self.pick: Any = None

    def quick_panel(self, items: Any, on_select: Any, **kw: Any) -> None:
        self.items, self.pick = list(items), on_select


def test_the_add_watchpoint_command(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ctx, window, view, c64 = setup(tmp_path, monkeypatch)
    picker = PickWindow(window)
    monkeypatch.setattr(window, "quick_panel", picker.quick_panel, raising=False)
    caret(view, 4)  # "loop    inc $d020": the caret at the line's start is on "loop"
    at = view.text().index("$d020") + 2
    view.set_selections([api.Region(at, at)])
    ctx._commands.registered["c64_asm.add_watchpoint"].fn(api.CommandContext(window, view, "key"))
    assert [i.text for i in picker.items] == [
        "Write: $d020", "Read: $d020", "Read or write: $d020", "Execute: $d020",
    ]  # fmt: skip
    picker.pick(picker.items[2])
    w = c64.debugger.watches[-1]
    assert (w.start, w.end, w.ops) == (0xD020, 0xD020, 3)
    assert window.statuses[-1] == "C64: watching $d020 ($D020)"
    # a word that is no address: the pane's field, filled in
    caret(view, 3)  # "start   jsr sub"
    ctx._commands.registered["c64_asm.add_watchpoint"].fn(api.CommandContext(window, view, "key"))
    assert ctx.panes["debug"].posted[-1] == {"kind": "watch_focus", "text": "start"}


def test_the_screen_tab(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import base64

    ctx, window, view, c64 = a_session(tmp_path, monkeypatch)
    pane = ctx.panes["debug"]
    good = {"width": 384, "height": 272, "palette": ["#000000"] * 16,
            "pixels": base64.b64encode(bytes(384 * 272)).decode(),
            "info": [["Mode", "standard text"], "bad row"],
            "sprites": [{"n": 0, "x": 300, "enabled": 1}, "bad"]}  # fmt: skip
    msg = dbg.valid_screen(good)
    assert msg is not None and msg["info"] == [["Mode", "standard text"]]
    assert msg["sprites"][0]["x"] == 300 and msg["sprites"][0]["enabled"] is True
    for bad in [
        {**good, "width": 100},
        {**good, "pixels": base64.b64encode(bytes(10)).decode()},
        {**good, "pixels": base64.b64encode(bytes([16]) * (384 * 272)).decode()},
        {**good, "pixels": "!!!"},
        {**good, "palette": ["red"] * 16},
        "nope",
    ]:
        assert dbg.valid_screen(bad) is None
    # stopped, the Screen tab shown: the picture is asked for at each stop
    ctx.dbg.state_answer = {"registers": {"PC": 0x0810}, "memory": {}, "code": {}}
    ctx.dbg.event({"kind": "stopped", "pc": 0x0810})
    ctx.drain()
    assert "screen" not in [m for m, _ in ctx.dbg.calls]
    pane.send({"kind": "tab", "tab": "screen"})
    pane.send({"kind": "tab", "tab": "<img>"})  # not a tab: ignored
    ctx.drain()
    assert [m for m, _ in ctx.dbg.calls].count("screen") == 1
    c64.debugger.show_screen(good)
    assert pane.posted[-1]["kind"] == "screen"
    ctx._commands.registered["c64_asm.show_screen"].fn(api.CommandContext(window, view, "key"))
    assert pane.posted[-1] == {"kind": "show_tab", "tab": "screen"}


def test_run_to_cursor_counts_cycles(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ctx, window, view, _c64 = a_session(tmp_path, monkeypatch)
    cmd = ctx._commands.registered["c64_asm.run_to_cursor"].fn
    caret(view, 4)
    cmd(api.CommandContext(window, view, "key"))
    assert window.statuses[-1].startswith("C64: stop the program first")
    ctx.dbg.state_answer = {"registers": {"PC": 0x080D}, "memory": {}, "code": {}, "clock": 500}
    ctx.dbg.event({"kind": "stopped", "pc": 0x080D})
    ctx.drain()
    caret(view, 2)  # no code there
    cmd(api.CommandContext(window, view, "key"))
    assert window.statuses[-1] == "C64: no code on line 3"
    caret(view, 4)
    cmd(api.CommandContext(window, view, "key"))
    ctx.drain()
    assert ctx.dbg.calls[-1] == ("run_to", {"address": 0x0810})
    ctx.dbg.event({"kind": "resumed", "pc": 0x080D})
    ctx.dbg.state_answer = {"registers": {"PC": 0x0810}, "memory": {}, "code": {}, "clock": 506}
    ctx.dbg.event({"kind": "stopped", "pc": 0x0810})
    ctx.drain()
    assert ctx.panes["debug"].posted[-1]["measured"] == "6 cycles from $080D to $0810"
    assert window.statuses[-1] == "C64: 6 cycles from $080D to $0810"


def launched_with(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, **layers: Any) -> Any:
    ctx, _, _, c64 = setup(tmp_path, monkeypatch)
    for layer, value in layers.items():
        getattr(ctx.settings, layer)["cycle_counter"] = value
    monkeypatch.setattr(dbg.subprocess, "Popen", FakeVice)
    FakeVice.started.clear()
    c64.debugger.launch(build_for(tmp_path))
    ctx.drain()
    ctx.drain()
    return ctx


@pytest.mark.parametrize("layers", [{}, {"own": False}, {"own": "yes"}])
def test_cycle_counter_is_off_by_default(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, layers: dict[str, Any]
) -> None:
    assert MANIFEST["contributes"]["settings"]["cycle_counter"]["default"] is False
    ctx = launched_with(tmp_path, monkeypatch, **layers)
    assert "-remotemonitor" not in FakeVice.started[-1]
    assert ctx.dbg.calls[0][1]["text_port"] == 0


def test_cycle_counter_on_opens_the_text_monitor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx = launched_with(tmp_path, monkeypatch, own=True)
    argv = FakeVice.started[-1]
    port = int(argv[3].removeprefix("ip4://127.0.0.1:"))
    # VICE's text monitor on a second free port of 127.0.0.1: its stopwatch counts cycles
    assert argv[4:6] == ["-remotemonitor", "-remotemonitoraddress"]
    text_port = int(argv[6].removeprefix("ip4://127.0.0.1:"))
    assert text_port not in (0, port)
    assert ctx.dbg.calls[0][1]["text_port"] == text_port


def test_a_project_cannot_open_the_text_monitor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx = launched_with(tmp_path, monkeypatch, project=True)
    assert "-remotemonitor" not in FakeVice.started[-1]
    assert ctx.dbg.calls[0][1]["text_port"] == 0
    assert any("c64_asm.cycle_counter from the project" in s for s in ctx.window.statuses)


def test_run_to_cursor_without_the_counter(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ctx, window, view, _c64 = a_session(tmp_path, monkeypatch)
    ctx.dbg.state_answer = {"registers": {"PC": 0x080D}, "memory": {}, "code": {}}
    ctx.dbg.event({"kind": "stopped", "pc": 0x080D})
    ctx.drain()
    caret(view, 4)
    ctx._commands.registered["c64_asm.run_to_cursor"].fn(api.CommandContext(window, view, "key"))
    ctx.drain()
    assert ctx.dbg.calls[-1] == ("run_to", {"address": 0x0810})
    assert "c64_asm.cycle_counter is off" in window.statuses[-1]


def test_caret_word() -> None:
    v = Marks("  lda $d020,x ; c\n", Path("a.asm"))
    for pos, want in [(7, "$d020"), (3, "lda"), (13, "x"), (0, "")]:
        v.set_selections([api.Region(pos, pos)])
        assert dbg.caret_word(v) == want
    v.set_selections([api.Region(6, 11)])
    assert dbg.caret_word(v) == "$d020"
    v.set_selections([api.Region(0, 18)])  # more than a line
    assert dbg.caret_word(v) == ""


def test_changes_while_starting_wait(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A watchpoint added while VICE starts is not sent before the start (it would be set
    before ``start_at``, and the KERNAL's reset would stop on it): after it."""
    ctx, _, view, c64 = setup(tmp_path, monkeypatch)
    monkeypatch.setattr(dbg.subprocess, "Popen", FakeVice)
    c64.debugger.launch(build_for(tmp_path))
    ctx.drain()  # the listing: the session exists, its start is queued
    assert c64.debugger.add_watch("$0400-$07E7", "w") is None
    caret(view, 4)
    c64.debugger.toggle_breakpoint(view)
    ctx.drain()  # the start
    names = [m for m, _ in ctx.dbg.calls]
    assert names[:2] == ["connect", "breakpoints"]
    ctx.drain()  # then the changes
    names = [m for m, _ in ctx.dbg.calls]
    assert names[-2:] == ["breakpoints", "watchpoints"]
    assert ctx.dbg.calls[-1][1]["items"][0]["start"] == 0x0400


def test_a_missing_source_is_reported_once_per_session(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx, window, _, c64 = a_session(tmp_path, monkeypatch)
    window.open_error = FileNotFoundError("gone.asm")
    missing = tmp_path / "gone.asm"
    c64.debugger.show_pc(missing, 3)
    c64.debugger.show_pc(missing, 4)  # the next stop in the same file
    warnings = [m for level, m in ctx.log.lines if level == "warning" and "gone.asm" in m]
    assert len(warnings) == 1 and "cannot show" in warnings[0]
    assert window.open_calls == [missing, missing]
    c64.debugger.end()  # a new session reports it again
    c64.debugger.show_pc(missing, 3)
    assert len([m for level, m in ctx.log.lines if level == "warning" and "gone.asm" in m]) == 2
