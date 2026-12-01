"""The plugin glue on a fake editor: diagnostics, hover, the pinout pane, the board choice
and the flashing flows."""

from __future__ import annotations

from pathlib import Path

import pytest
from untitled3000 import api

from esp_pin_doctor import main as plugin

from .fakes_esp import EspContext, EspWindow, resolve

CODE = "from machine import Pin\nled = Pin(2, Pin.OUT)\nbad = Pin(34, Pin.OUT)\n"


def start(text: str = CODE, settings: dict | None = None) -> tuple[EspContext, EspWindow, api.View]:
    window = EspWindow()
    view = window.open_py(text)
    ctx = EspContext(window, settings)
    plugin.activate(ctx)
    return ctx, window, view


def test_diagnostics_on_start_and_on_change() -> None:
    ctx, _, view = start()
    (d,) = ctx.diag.items[view.id]
    assert d.severity == "error" and d.region is not None
    assert view.substr(d.region) == "34" and d.message.startswith("GPIO 34 is input only")
    view.set_text("from machine import Pin\nPin(2)\n")  # type: ignore[attr-defined]
    ctx.events.emit(api.Event("text_changed", view=view))  # type: ignore[attr-defined]
    assert ctx.diag.items[view.id] == []


def test_a_broken_file_keeps_its_diagnostics_and_other_files_have_none() -> None:
    ctx, window, view = start()
    view.set_text(CODE + "x = (")  # type: ignore[attr-defined]
    ctx.events.emit(api.Event("text_changed", view=view))  # type: ignore[attr-defined]
    assert len(ctx.diag.items[view.id]) == 1
    other = window.open_py("import os\n", "tool.py")
    ctx.events.emit(api.Event("file_opened", view=other))  # type: ignore[attr-defined]
    assert ctx.diag.items[other.id] == []


def test_board_from_setting_and_comment() -> None:
    ctx, _, view = start("from machine import Pin\nPin(33)\n", {"board": "esp32s3"})
    assert ctx.diag.items[view.id][0].severity == "warning"  # octal PSRAM
    view.set_text("# board: esp32\nfrom machine import Pin\nPin(33)\n")  # type: ignore[attr-defined]
    ctx.events.emit(api.Event("text_changed", view=view))  # type: ignore[attr-defined]
    assert ctx.diag.items[view.id] == []


def test_hover() -> None:
    ctx, _, view = start()
    hover = resolve(ctx.hovers[0](view, CODE.index("34")))
    assert hover is not None and "**GPIO 34** · ESP32" in hover.markdown
    assert "input only" in hover.markdown and view.substr(hover.region) == "34"
    assert resolve(ctx.hovers[0](view, 0)) is None


def test_pane_rows_and_goto() -> None:
    ctx, _, view = start()
    ctx.surface.send({"kind": "ready"})
    msg = ctx.surface.posted[-1]
    assert msg["board"]["id"] == "esp32" and msg["micropython"] and msg["file"] == "main.py"
    rows = {r["gpio"]: r for r in msg["rows"]}
    assert rows[2]["uses"] == [{"line": 1, "role": "pin"}] and rows[6]["level"] == "error"
    assert {"tag": "flash", "severity": "error"} in rows[6]["tags"]
    ctx.surface.send({"kind": "goto", "line": 2})
    assert view.selections() == [api.Region(view.line_region(2).a, view.line_region(2).a)]
    ctx.surface.send({"kind": "board", "id": "rp2040"})
    assert ctx.set_settings == [("esp_pin_doctor.board", "rp2040")]
    ctx.surface.send({"kind": "board", "id": "nope"})
    assert len(ctx.set_settings) == 1


def test_choose_board_and_settings_change() -> None:
    ctx, window, view = start("from machine import Pin\nPin(25)\n")
    assert ctx.diag.items[view.id] == []
    ctx.run_cmd("esp_pin_doctor.choose_board", view)
    items = window.panels[-1][0]
    window.pick([i.payload for i in items].index("rp2040w"))
    ctx.events.emit(api.Event("settings_changed", keys=("esp_pin_doctor.board",)))  # type: ignore[attr-defined]
    assert ctx.diag.items[view.id][0].severity == "error"  # the CYW43 pin


def test_flash_esp32(tmp_path: Path) -> None:
    image = tmp_path / "fw.bin"
    image.write_bytes(b"\xe9" * 64)
    ctx, window, view = start()
    window.dialog_answer = image
    ctx.flasher.answers["ports"] = [
        {"device": "/dev/ttyS0", "description": "", "likely": False},
        {"device": "/dev/ttyUSB0", "description": "CP210x", "likely": True},
    ]
    ctx.flasher.progress = [{"status": "42 %"}]
    ctx.run_cmd("esp_pin_doctor.flash_firmware", view)
    ctx.run_all()
    items = window.panels[-1][0]
    assert [i.text for i in items] == ["/dev/ttyUSB0", "/dev/ttyS0"]  # likely ports first
    window.pick(0)
    window.pick(1)  # erase, then write
    ctx.run_all()
    method, params = ctx.flasher.calls[-1]
    assert method == "flash" and params == {
        "port": "/dev/ttyUSB0", "chip": "esp32", "image": str(image), "offset": 0x1000,
        "erase": True, "baud": 460800,
    }  # fmt: skip
    assert ctx.executed == [("micropython.disconnect", None), ("micropython.connect", None)]
    assert "Flashing ESP32: 42 %" in window.statuses
    assert window.statuses[-1].startswith("fw.bin written to the ESP32 on /dev/ttyUSB0")


def test_flash_failure_is_reported(tmp_path: Path) -> None:
    image = tmp_path / "fw.bin"
    image.write_bytes(b"x")
    ctx, window, view = start()
    window.dialog_answer = image
    ctx.flasher.answers["ports"] = [{"device": "COM5", "likely": True}]
    ctx.flasher.answers["flash"] = {"ok": False, "code": 2, "output": ["A fatal error occurred"]}
    ctx.run_cmd("esp_pin_doctor.flash_firmware", view)
    ctx.run_all()
    window.pick(0)
    window.pick(0)
    ctx.run_all()
    assert window.errors and "A fatal error occurred" in window.errors[-1]
    assert ("micropython.connect", None) not in ctx.executed


def test_no_ports() -> None:
    ctx, window, view = start()
    window.dialog_answer = Path(__file__)
    ctx.run_cmd("esp_pin_doctor.flash_firmware", view)
    ctx.run_all()
    assert window.errors == ["No serial port found: is the board plugged in?"]


def test_flash_pico_copies_the_uf2(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    drive = tmp_path / "RPI-RP2"
    drive.mkdir()
    (drive / "INFO_UF2.TXT").write_text("UF2 Bootloader v3.0\nModel: Raspberry Pi RP2\n")
    image = tmp_path / "pico.uf2"
    image.write_bytes(b"UF2\n")
    monkeypatch.setattr(plugin, "uf2_drives", lambda: [drive])
    ctx, window, view = start(settings={"board": "rp2040"})
    window.dialog_answer = image
    ctx.run_cmd("esp_pin_doctor.flash_firmware", view)
    ctx.run_all()
    assert (drive / "pico.uf2").read_bytes() == b"UF2\n"
    assert window.statuses[-1].startswith(f"pico.uf2 copied to {drive}")
    monkeypatch.setattr(plugin, "uf2_drives", lambda: [])
    ctx.run_cmd("esp_pin_doctor.flash_firmware", view)
    ctx.run_all()
    assert "no RPI-RP2 drive" in window.errors[-1]


def test_uf2_drive_detection(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    good, other = tmp_path / "a", tmp_path / "b"
    good.mkdir()
    other.mkdir()
    (good / "INFO_UF2.TXT").write_text("Board-ID: RPI-RP2\n")
    (other / "INFO_UF2.TXT").write_text("Board-ID: SAMD21\n")
    monkeypatch.setattr(plugin.sys, "platform", "darwin")
    monkeypatch.setattr(plugin, "Path", lambda p: tmp_path if p == "/Volumes" else Path(p))
    assert plugin.uf2_drives() == [good]
