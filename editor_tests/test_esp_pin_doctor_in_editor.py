"""ESP Pin Doctor inside the real editor (plugin API 1.3): its environment (esptool) is
created with the editor's uv, a MicroPython file gets the pin diagnostics in the Problems
pane, edits update them, and the board comment changes the checks.

Run from an editor checkout with API 1.3 (editor 0.5.0); older editors skip it."""

from __future__ import annotations

import json
import shutil
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from conftest import pump
from untitled3000 import api

pytestmark = pytest.mark.skipif(
    not hasattr(api.PluginContext, "diagnostics"),
    reason="esp_pin_doctor needs plugin API 1.3 (editor 0.5.0)",
)

PLUGIN_SRC = Path(__file__).resolve().parent.parent / "esp_pin_doctor"
ENV_TIMEOUT = 600  # creating the environment: esptool from PyPI
TIMEOUT = 30


@pytest.fixture
def esp_home(tmp_path: Path) -> Path:
    home = tmp_path / "home"
    data = home / "data"
    (data / "plugins").mkdir(parents=True)
    shutil.copytree(
        PLUGIN_SRC,
        data / "plugins" / "esp_pin_doctor",
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    (data / "plugins.json").write_text(json.dumps({"esp_pin_doctor": {"enabled": True}}))
    return home


@pytest.fixture
def frame(esp_home: Path, u3k: Any) -> Iterator[Any]:
    host = u3k.app.plugins
    host.start(defer=False)
    rec = host.records["esp_pin_doctor"]
    if rec.state == "env_missing":
        host.envs.ensure("esp_pin_doctor", quiet=True)
        assert pump(lambda: rec.state != "env_missing", timeout=ENV_TIMEOUT), rec.error
    assert rec.state in ("inactive", "active"), rec.error
    yield u3k
    host.shutdown()
    for mod in [m for m in sys.modules if m.startswith("u3k_plugins")]:
        del sys.modules[mod]


def problems(frame: Any) -> list[str]:
    pane = frame.problems
    pane.ensure_built()
    return sorted(r.message for r in pane.rows)


def test_pin_diagnostics(frame: Any, tmp_path: Path) -> None:
    path = tmp_path / "main.py"
    path.write_text("from machine import Pin\nled = Pin(2, Pin.OUT)\nx = Pin(34, Pin.OUT)\n")
    frame.open_file(path)
    assert pump(lambda: frame.find_view(path.resolve()) is not None, timeout=TIMEOUT)
    view = frame.find_view(path.resolve())
    want = "GPIO 34 is input only: Pin.OUT cannot drive it"
    assert pump(lambda: problems(frame) == [want], timeout=TIMEOUT), problems(frame)
    view.SetText("from machine import Pin\nPin(6)\n")
    assert pump(
        lambda: any(m.startswith("GPIO 6: Connected") for m in problems(frame)), timeout=TIMEOUT
    )
    view.SetText("# board: esp32s3\nfrom machine import Pin\nPin(6)\n")  # fine on an S3
    assert pump(lambda: problems(frame) == [], timeout=TIMEOUT), problems(frame)
    assert frame.run_command("esp_pin_doctor.toggle_pinout")
