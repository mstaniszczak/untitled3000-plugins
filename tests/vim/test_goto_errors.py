"""Vim's mark / jump glue: a file that cannot be opened is said in the status bar."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from tests.fakes import FakeWindow
from vim.main import VimPlugin


def test_jump_to_a_file_that_cannot_be_opened_shows_e484(tmp_path: Path) -> None:
    window = FakeWindow(tmp_path)
    window.open_error = FileNotFoundError("no such file")
    plugin = SimpleNamespace(ctx=SimpleNamespace(commands=None))
    target = tmp_path / "gone.py"
    VimPlugin.goto(plugin, window, str(target), 3, 0, message="done")  # type: ignore[arg-type]
    assert window.open_calls == [target]
    assert window.statuses == [f"E484: Can't open file {target} (no such file)"]
