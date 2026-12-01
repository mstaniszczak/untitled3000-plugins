"""The flasher backend without a board: parameters, esptool's command lines, reading its
output (progress, cancelling) with a stand-in process."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pytest

from esp_pin_doctor.flasher import server


def test_check_params(tmp_path: Path) -> None:
    image = tmp_path / "fw.bin"
    image.write_bytes(b"x")
    good = {"port": "COM3", "chip": "esp32s3", "image": str(image), "offset": 0, "erase": 1}
    assert server.check_params(good) == ("COM3", "esp32s3", str(image), 0, True, 460800)
    assert server.check_params({**good, "baud": 115200})[5] == 115200
    for bad, message in [
        ({**good, "port": ""}, "no serial port"),
        ({**good, "chip": "esp8266"}, "unknown chip"),
        ({**good, "image": str(tmp_path / "none.bin")}, "no firmware file"),
        ({**good, "offset": -1}, "bad offset"),
        ([], "params must be an object"),
    ]:
        with pytest.raises(ValueError, match=message):
            server.check_params(bad)


def test_esptool_steps() -> None:
    steps = server.esptool_steps("/dev/ttyUSB0", "esp32", "/fw.bin", 0x1000, True, 460800)
    base = [sys.executable, "-m", "esptool", "--chip", "esp32", "--port", "/dev/ttyUSB0",
            "--baud", "460800"]  # fmt: skip
    assert steps == [[*base, "erase_flash"], [*base, "write_flash", "-z", "0x1000", "/fw.bin"]]
    assert len(server.esptool_steps("p", "esp32c3", "f", 0, False, 9600)) == 1


@pytest.mark.parametrize(
    ("line", "status"),
    [
        ("Writing at 0x00011000... (12 %)", "12 %"),
        ("Writing at 0x0002b000 [====>   ]  45.3% 123/456 bytes...", "45.3 %"),
        ("Connecting....", "Connecting...."),
        ("Chip is ESP32-D0WD-V3 (revision v3.0)", "Chip is ESP32-D0WD-V3 (revision v3.0)"),
        ("Serial port /dev/ttyUSB0", None),
        ("   ", None),
    ],
)
def test_status_of(line: str, status: str | None) -> None:
    assert server.status_of(line) == status


def test_run_streams_progress() -> None:
    script = (
        "import sys\nfor p in (10, 50, 100):\n    sys.stdout.write(f'Writing ({p} %)\\r')\n"
        "print('Wrote 4096 bytes')\nsys.exit(3)\n"
    )
    seen: list[Any] = []
    output: list[str] = []
    code = server.run([sys.executable, "-c", script], seen.append, lambda: False, output)
    assert code == 3
    assert [s["status"] for s in seen] == ["10 %", "50 %", "100 %", "Wrote 4096 bytes"]
    assert output[-1] == "Wrote 4096 bytes"


def test_run_can_be_cancelled() -> None:
    output: list[str] = []
    code = server.run([sys.executable, "-c", "import time; time.sleep(30)"], lambda v: None,
                      lambda: True, output)  # fmt: skip
    assert code == -1 and output == ["cancelled"]


class FakeServer:
    class Error(Exception):
        def __init__(self, code: int, message: str) -> None:
            super().__init__(message)
            self.code = code

    def __init__(self) -> None:
        self.methods: dict[str, Any] = {}

    def method(self, name: str) -> Any:
        def register(fn: Any) -> Any:
            self.methods[name] = fn
            return fn

        return register

    def progress(self, value: Any) -> None: ...

    def cancelled(self) -> bool:
        return False


def test_handlers(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    fake = FakeServer()
    server.setup(fake)
    with pytest.raises(FakeServer.Error, match="no serial port"):
        fake.methods["flash"]({})
    image = tmp_path / "fw.bin"
    image.write_bytes(b"x")
    calls: list[list[str]] = []

    def run(argv: list[str], *a: Any) -> int:
        calls.append(argv)
        return 0 if argv[-1] == "erase_flash" else 2

    monkeypatch.setattr(server, "run", run)
    result = fake.methods["flash"]({"port": "COM1", "chip": "esp32", "image": str(image),
                                    "offset": 4096, "erase": True})  # fmt: skip
    assert result["ok"] is False and result["code"] == 2 and len(calls) == 2
    monkeypatch.setattr(
        server.importlib, "import_module", lambda name: (_ for _ in ()).throw(ImportError())
    )
    with pytest.raises(FakeServer.Error, match="pyserial"):
        fake.methods["ports"](None)
