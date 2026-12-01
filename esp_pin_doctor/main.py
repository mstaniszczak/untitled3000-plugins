"""ESP Pin Doctor — checks how MicroPython code uses the pins of an ESP32 / RP2040 board.

* Diagnostics as you type (``ctx.diagnostics``): flash pins, input-only pins driven as
  outputs, ADC / touch / DAC on pins without one, ADC2 with WiFi, strapping and REPL pins,
  one pin used by two peripherals.
* A hover on a pin (``Pin(34)``, ``scl=Pin(22)``, ``LED = 2`` then ``Pin(LED)``): what the
  pin can do and its pitfalls.
* The pinout pane: every GPIO of the board with its functions, the pins this file uses
  (click to go to the line), the board picker.
* Flashing MicroPython: esptool in a backend (the plugin's own environment) for the ESP32
  family, a UF2 copy to the RPI-RP2 drive for the Pico.

Only ``untitled3000.api`` and the standard library are imported here.
"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path
from typing import Any

from untitled3000 import api

from . import analyze as an
from .boards import BOARDS, DEFAULT_BOARD, Board, board
from .present import hover_markdown, pane_rows

NAME = "esp_pin_doctor"
PANE = "pinout"
SYNTAX = "python"
FLASH_TIMEOUT = 600.0  # seconds: erasing + writing 4 MB at a slow baud rate


class PinDoctor:
    def __init__(self, ctx: api.PluginContext) -> None:
        self.ctx = ctx
        self.diagnostics = ctx.diagnostics("pins")
        self.pane = ctx.web_pane(PANE)
        self.pane.on_message(self.from_pane)
        self.flasher: api.Backend | None = None
        self.flashing = False
        self.shown_view: int | None = None  # the tab the pane shows

    # -- which board ---------------------------------------------------------------------------
    def board_for(self, view: api.View | None) -> Board:
        if view is not None:
            named = board(an.board_comment(view.text()))
            if named is not None:
                return named
        return (
            board(str(self.ctx.settings.get_own("board", DEFAULT_BOARD))) or BOARDS[DEFAULT_BOARD]
        )

    # -- diagnostics ---------------------------------------------------------------------------
    def check(self, view: api.View) -> an.Analysis | None:
        """Check ``view`` and show its problems (none for a file that is not MicroPython)."""
        if not view.is_alive or view.syntax != SYNTAX:
            return None
        analysis = an.analyze(view.text())
        if analysis is None:
            # a file that does not parse while it is typed keeps its last diagnostics
            if not view.text().strip() or "machine" not in view.text():
                self.diagnostics.set(view, [])
            return None
        b = self.board_for(view)
        items = [
            api.Diagnostic(f.message, f.severity, region=api.Region(f.start, f.end), source="pins")
            for f in an.check(analysis, b)
        ]
        self.diagnostics.set(view, items)
        return analysis

    def on_text(self, e: api.Event) -> None:
        if e.view is not None:
            analysis = self.check(e.view)
            self.update_pane(e.view, analysis)

    def on_activated(self, e: api.Event) -> None:
        if e.view is not None and e.view.syntax == SYNTAX:
            self.update_pane(e.view, self.check(e.view))

    def on_settings(self, e: api.Event) -> None:
        if any(k.startswith(f"{NAME}.") for k in e.keys):
            self.recheck_all()

    def recheck_all(self) -> None:
        window = self.ctx.window
        for v in window.views() if window is not None else []:
            if v.syntax == SYNTAX:
                self.check(v)
        active = window.active_view() if window is not None else None
        if active is not None:
            self.update_pane(active, an.analyze(active.text()))

    # -- hover ---------------------------------------------------------------------------------
    def hover(self, view: api.View, pos: int) -> api.Hover | None:
        analysis = an.analyze(view.text())
        if analysis is None:
            return None
        use = an.use_at(analysis, pos)
        if use is None:
            return None
        b = self.board_for(view)
        text = hover_markdown(use, an.resolve(use, b), b, analysis.uses)
        return api.Hover(text, api.Region(use.start, use.end))

    # -- the pinout pane ----------------------------------------------------------------------
    def update_pane(self, view: api.View, analysis: an.Analysis | None) -> None:
        if view.syntax != SYNTAX and self.shown_view is not None:
            return
        b = self.board_for(view)
        self.shown_view = view.id
        self.pane.post(
            {
                "kind": "board",
                "board": {"id": b.id, "name": b.name, "chip": b.chip},
                "boards": [{"id": x.id, "name": x.name} for x in BOARDS.values()],
                "from_comment": an.board_comment(view.text()) is not None,
                "file": view.path.name if view.path is not None else "untitled",
                "micropython": analysis is not None,
                "rows": pane_rows(b, analysis.uses if analysis else []),
            }
        )

    def from_pane(self, msg: Any) -> None:
        if not isinstance(msg, dict):
            return
        kind = msg.get("kind")
        window = self.ctx.window
        if kind == "ready":
            view = window.active_view() if window is not None else None
            if view is not None:
                self.update_pane(view, an.analyze(view.text()))
        elif kind == "board" and isinstance(msg.get("id"), str) and msg["id"] in BOARDS:
            self.ctx.settings.set(f"{NAME}.board", msg["id"])
        elif kind == "goto" and isinstance(msg.get("line"), int) and window is not None:
            view = next((v for v in window.views() if v.id == self.shown_view), None)
            if view is not None and view.is_alive:
                line = max(0, min(msg["line"], view.line_count() - 1))
                region = view.line_region(line)
                view.activate()
                view.set_selections([api.Region(region.a, region.a)])
                view.scroll_to_line(line, at="center")

    # -- commands -----------------------------------------------------------------------------
    def cmd_toggle_pane(self, c: api.CommandContext) -> None:
        """Show or hide the pinout pane."""
        self.ctx.commands.execute("plugins.toggle_pane", {"pane": f"{NAME}.{PANE}"})

    def cmd_choose_board(self, c: api.CommandContext) -> None:
        """Pick the board the files are checked against (setting esp_pin_doctor.board)."""
        window = c.window
        if window is None:
            return
        current = self.board_for(None).id
        items = [
            api.QuickItem(b.name, "current" if b.id == current else b.id, b.id)
            for b in BOARDS.values()
        ]

        def chosen(item: api.QuickItem) -> None:
            self.ctx.settings.set(f"{NAME}.board", item.payload)
            window.status_message(f"Pins checked against {BOARDS[item.payload].name}")

        window.quick_panel(items, chosen, placeholder="Board (a file's # board: … wins)")

    def cmd_flash(self, c: api.CommandContext) -> None:
        """Write a MicroPython firmware file to the board."""
        window = c.window
        if window is None:
            return
        if self.flashing:
            window.status_message("A board is being flashed already")
            return
        b = self.board_for(c.view)
        if b.esptool_chip is None:
            self.flash_uf2(window, b)
        else:
            self.flash_esptool(window, b)

    # -- flashing: RP2040 (UF2 to the RPI-RP2 drive) ------------------------------------------
    def flash_uf2(self, window: api.Window, b: Board) -> None:
        def picked(path: Any) -> None:
            if not isinstance(path, Path):
                return
            self.ctx.run_async(
                lambda: copy_uf2(path),
                on_done=lambda where: window.status_message(
                    f"{path.name} copied to {where}: the board restarts with it", 8.0
                ),
                on_error=lambda e: window.show_error(f"UF2: {e}"),
            )

        window.status_message(f"{b.name}: hold BOOTSEL while plugging it in (RPI-RP2 drive)")
        window.open_file_dialog(
            title=f"MicroPython firmware for {b.name} (.uf2)",
            filters=[("UF2 firmware", "*.uf2"), ("All files", "*")],
        ).then(picked)

    # -- flashing: ESP32 family (esptool in the backend) --------------------------------------
    def flash_esptool(self, window: api.Window, b: Board) -> None:
        def picked(path: Any) -> None:
            if isinstance(path, Path):
                self.ctx.run_async(
                    self.list_ports(),
                    on_done=lambda ports: pick_port(path, ports),
                    on_error=lambda e: window.show_error(f"Serial ports: {e}"),
                )

        def pick_port(image: Path, ports: list[dict[str, Any]]) -> None:
            if not ports:
                window.show_error("No serial port found: is the board plugged in?")
                return
            items = [
                api.QuickItem(p["device"], p.get("description") or "", p)
                for p in sorted(ports, key=lambda p: not p.get("likely"))
            ]
            window.quick_panel(
                items, lambda item: pick_mode(image, item.payload["device"]),
                placeholder=f"Serial port of the {b.chip}",
            )  # fmt: skip

        def pick_mode(image: Path, port: str) -> None:
            items = [
                api.QuickItem("Write the firmware", f"{image.name} → {port}", False),
                api.QuickItem(
                    "Erase the whole flash, then write",
                    "the board's files are lost",
                    True,
                ),
            ]
            window.quick_panel(
                items, lambda item: self.start_flash(window, b, image, port, bool(item.payload)),
                placeholder="Flashing replaces the firmware on the board",
            )  # fmt: skip

        window.open_file_dialog(
            title=f"MicroPython firmware for {b.chip} (.bin)",
            filters=[("Firmware", "*.bin"), ("All files", "*")],
        ).then(picked)

    def backend(self) -> api.Backend:
        if self.flasher is None:
            self.flasher = self.ctx.backend("flasher", module="flasher.server", env="plugin")
        return self.flasher

    async def list_ports(self) -> list[dict[str, Any]]:
        result = await self.backend().request("ports", timeout=20.0)
        return list(result or [])

    def start_flash(
        self, window: api.Window, b: Board, image: Path, port: str, erase: bool
    ) -> None:
        commands = self.ctx.commands
        if commands.exists("micropython.disconnect"):  # the editor's REPL holds the port
            commands.execute("micropython.disconnect")
        self.flashing = True
        params = {
            "port": port,
            "chip": b.esptool_chip,
            "image": str(image),
            "offset": b.firmware_offset,
            "erase": erase,
            "baud": int(self.ctx.settings.get_own("baud", 460800) or 460800),
        }

        def progress(value: Any) -> None:
            if isinstance(value, dict) and value.get("status"):
                window.status_message(f"Flashing {b.chip}: {value['status']}", 30.0)

        async def run() -> dict[str, Any]:
            return await self.backend().request(
                "flash", params, timeout=FLASH_TIMEOUT, on_progress=progress
            )

        def done(result: dict[str, Any]) -> None:
            self.flashing = False
            if result.get("ok"):
                window.status_message(f"{image.name} written to the {b.chip} on {port}", 10.0)
                if commands.exists("micropython.connect"):
                    commands.execute("micropython.connect")
            else:
                tail = "\n".join(result.get("output", [])[-12:])
                window.show_error(f"esptool failed ({result.get('code')}):\n{tail}")

        def failed(exc: BaseException) -> None:
            self.flashing = False
            window.show_error(f"Flashing failed: {exc}")

        window.status_message(f"Flashing {b.chip} on {port}…", 30.0)
        self.ctx.run_async(run(), on_done=done, on_error=failed)


def uf2_drives() -> list[Path]:
    """Mounted RP2040 boot drives (their INFO_UF2.TXT names an RP2 board)."""
    roots: list[Path] = []
    if sys.platform == "win32":
        roots = [Path(f"{letter}:\\") for letter in "DEFGHIJKLMNOPQRSTUVWXYZ"]
    elif sys.platform == "darwin":
        roots = list(Path("/Volumes").glob("*"))
    else:
        for base in (Path("/media"), Path("/run/media")):
            roots += list(base.glob("*/*")) + list(base.glob("*"))
    found = []
    for root in roots:
        info = root / "INFO_UF2.TXT"
        try:
            if info.is_file() and "RP2" in info.read_text(errors="replace"):
                found.append(root)
        except OSError:
            continue
    return found


def copy_uf2(image: Path) -> str:
    drives = uf2_drives()
    if not drives:
        raise RuntimeError("no RPI-RP2 drive: hold BOOTSEL while plugging the board in")
    shutil.copyfile(image, drives[0] / image.name)
    return str(drives[0])


def activate(ctx: api.PluginContext) -> None:
    doctor = PinDoctor(ctx)
    ctx.commands.register(f"{NAME}.toggle_pinout", doctor.cmd_toggle_pane)
    ctx.commands.register(f"{NAME}.choose_board", doctor.cmd_choose_board)
    ctx.commands.register(f"{NAME}.flash_firmware", doctor.cmd_flash)
    ctx.hover_provider(doctor.hover, syntaxes=[SYNTAX])
    for name in ("text_changed", "file_opened"):
        ctx.events.on(name, doctor.on_text)
    ctx.events.on("view_activated", doctor.on_activated)
    ctx.events.on("settings_changed", doctor.on_settings)
    doctor.recheck_all()
