"""The settings editor inside the real editor (plugin API 1.6, editor 0.8.0): the pane loads
under the page's CSP and asks for the schema, an edit goes through ``ctx.settings.set`` into
the user's settings file and keeps its comments. Older editors skip it.

Run from an editor checkout that has the API (see ``vim/README.md#tests``)."""

from __future__ import annotations

import json
import os
import shutil
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from conftest import pump
from untitled3000 import api

pytestmark = pytest.mark.skipif(
    not hasattr(api.Settings, "schema"),
    reason="settings_editor needs plugin API 1.6 (editor 0.8.0)",
)

REPO = Path(__file__).resolve().parent.parent
PLUGIN_SRC = REPO / "settings_editor"
MODULE = "u3k_plugins.settings_editor.main"
TIMEOUT = 20
SETTINGS = '{\n  // my font\n  "editor": {"font_size": 15}\n}\n'


@pytest.fixture
def se_home(tmp_path: Path) -> Path:
    home = tmp_path / "home"
    data = home / "data"
    (data / "plugins").mkdir(parents=True)
    shutil.copytree(
        PLUGIN_SRC,
        data / "plugins" / "settings_editor",
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    # put there by hand: the permission an install would ask for is granted in plugins.json
    entry = {"enabled": True, "permissions": ["settings.write_any"]}
    (data / "plugins.json").write_text(json.dumps({"settings_editor": entry}))
    config = home / "config"
    config.mkdir(parents=True)
    (config / "settings.jsonc").write_text(SETTINGS, encoding="utf-8")
    return home


@pytest.fixture
def frame(se_home: Path, u3k: Any) -> Iterator[Any]:
    assert se_home == Path(os.environ["U3K_HOME"])
    host = u3k.app.plugins
    host.start(defer=False)
    assert host.records["settings_editor"].state in ("inactive", "active")
    yield u3k
    host.shutdown()
    for mod in [m for m in sys.modules if m.startswith("u3k_plugins")]:
        del sys.modules[mod]


def shim() -> Any:
    return sys.modules[MODULE].EDITOR


def test_the_pane_loads_and_gets_the_schema(frame: Any) -> None:
    assert frame.run_command("settings_editor.open")
    assert pump(lambda: shim() is not None and bool(shim().entries), timeout=TIMEOUT)
    keys = set(shim().entries)
    assert "editor.font_size" in keys  # the page said "ready": it loaded under its CSP
    assert all(e.description for e in list(shim().entries.values())[:5])


def test_an_edit_is_written_into_the_user_file_with_its_comments(frame: Any, se_home: Path) -> None:
    assert frame.run_command("settings_editor.open")
    assert pump(lambda: shim() is not None and bool(shim().entries), timeout=TIMEOUT)
    shim().on_message(
        {
            "kind": "edit",
            "rid": 1,
            "key": "editor.font_size",
            "scope": "user",
            "op": "set",
            "path": [],
            "mode": "text",
            "raw": "19",
        }
    )
    path = se_home / "config" / "settings.jsonc"
    assert pump(lambda: "19" in path.read_text(encoding="utf-8"), timeout=TIMEOUT)
    text = path.read_text(encoding="utf-8")
    assert "// my font" in text and "15" not in text
