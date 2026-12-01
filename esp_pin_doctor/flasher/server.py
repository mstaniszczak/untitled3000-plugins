"""ESP Pin Doctor's backend: lists serial ports (pyserial) and runs esptool, in the plugin's
own environment (``requires`` in plugin.json), so a stuck port never blocks the editor.

Methods:

* ``ports`` → ``[{device, description, likely}]`` — ``likely``: a USB chip ESP boards use
  (Espressif's own USB, CP210x, CH340 / CH9102, FTDI).
* ``flash`` ``{port, chip, image, offset, erase, baud}`` → ``{ok, code, output}``: optionally
  ``erase_flash``, then ``write_flash -z <offset> <image>``; esptool's lines and percentages
  are streamed as progress ``{status}``. Cancelling (the editor's timeout) stops esptool.
"""

from __future__ import annotations

import importlib
import os
import queue
import re
import subprocess
import sys
import threading
from typing import Any

USB_VIDS = {0x303A: "Espressif", 0x10C4: "CP210x", 0x1A86: "CH340 / CH9102", 0x0403: "FTDI"}
CHIPS = ("esp32", "esp32s2", "esp32s3", "esp32c3")
PERCENT = re.compile(r"\((\d+)\s*%\)|(\d+(?:\.\d+)?)\s*%")
MAX_IMAGE = 16 * 1024 * 1024
BAD_PARAMS = 1001
NO_PYSERIAL = 1002


def list_ports() -> list[dict[str, Any]]:
    tools = importlib.import_module("serial.tools.list_ports")
    out = []
    for p in tools.comports():
        vid = getattr(p, "vid", None)
        chip = USB_VIDS.get(vid) if vid is not None else None
        desc = " · ".join(x for x in (p.description or "", chip or "") if x and x != "n/a")
        out.append({"device": p.device, "description": desc, "likely": chip is not None})
    return out


def check_params(params: Any) -> tuple[str, str, str, int, bool, int]:
    if not isinstance(params, dict):
        raise ValueError("params must be an object")
    port, chip, image = params.get("port"), params.get("chip"), params.get("image")
    offset, erase, baud = params.get("offset", 0), bool(params.get("erase")), params.get("baud")
    if not isinstance(port, str) or not port:
        raise ValueError("no serial port")
    if chip not in CHIPS:
        raise ValueError(f"unknown chip {chip!r}")
    if not isinstance(image, str) or not os.path.isfile(image):
        raise ValueError(f"no firmware file {image!r}")
    if os.path.getsize(image) > MAX_IMAGE:
        raise ValueError("the firmware file is larger than 16 MB")
    if not isinstance(offset, int) or not 0 <= offset < MAX_IMAGE:
        raise ValueError("bad offset")
    baud = baud if isinstance(baud, int) and 9600 <= baud <= 2_000_000 else 460800
    return port, chip, image, offset, erase, baud


def esptool_steps(port: str, chip: str, image: str, offset: int, erase: bool, baud: int):
    base = [sys.executable, "-m", "esptool", "--chip", chip, "--port", port, "--baud", str(baud)]
    steps = [[*base, "erase_flash"]] if erase else []
    steps.append([*base, "write_flash", "-z", hex(offset), image])
    return steps


def status_of(line: str) -> str | None:
    """A line worth showing: a percentage, or what esptool is doing."""
    line = line.strip()
    if not line:
        return None
    m = PERCENT.search(line)
    if m:
        return f"{m.group(1) or m.group(2)} %"
    keep = ("Connecting", "Chip is", "Erasing", "Writing", "Wrote", "Hash", "Hard resetting")
    return line[:80] if line.startswith(keep) else None


def run(argv: list[str], progress: Any, cancelled: Any, output: list[str]) -> int:
    proc = subprocess.Popen(
        argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL
    )
    chunks: queue.Queue[bytes] = queue.Queue()

    def pump() -> None:
        assert proc.stdout is not None
        while chunk := proc.stdout.read1(4096):  # type: ignore[union-attr]
            chunks.put(chunk)
        chunks.put(b"")

    threading.Thread(target=pump, daemon=True).start()
    pending = ""
    while True:
        if cancelled():
            proc.kill()
            proc.wait()
            output.append("cancelled")
            return -1
        try:
            chunk = chunks.get(timeout=0.2)
        except queue.Empty:
            continue
        if not chunk:
            break
        pending += chunk.decode("utf-8", errors="replace")
        *lines, pending = re.split(r"[\r\n]", pending)
        for line in lines:
            if line.strip():
                output.append(line.rstrip())
                del output[:-200]
            status = status_of(line)
            if status:
                progress({"status": status})
    if pending.strip():
        output.append(pending.rstrip())
    return proc.wait()


def setup(server: Any) -> None:
    @server.method("ports")
    def ports(params: Any) -> list[dict[str, Any]]:
        try:
            return list_ports()
        except ImportError:
            message = "pyserial is missing from the plugin's environment"
            raise server.Error(NO_PYSERIAL, message) from None

    @server.method("flash")
    def flash(params: Any) -> dict[str, Any]:
        try:
            port, chip, image, offset, erase, baud = check_params(params)
        except ValueError as e:
            raise server.Error(BAD_PARAMS, str(e)) from None
        output: list[str] = []
        for argv in esptool_steps(port, chip, image, offset, erase, baud):
            code = run(argv, server.progress, server.cancelled, output)
            if code != 0:
                return {"ok": False, "code": code, "output": output[-40:]}
        return {"ok": True, "code": 0, "output": output[-40:]}
