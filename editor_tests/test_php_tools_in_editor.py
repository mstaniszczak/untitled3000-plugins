"""The PHP tool plugins inside the real editor, against the stand-in tools of ``tests/``:
PHPStan's findings appear as diagnostics after a save, *Format with PHP CS Fixer* rewrites
the buffer as one undo step.

Run from an editor checkout that has the PHP syntax (editor 0.8.2); older editors skip it."""

from __future__ import annotations

import json
import shutil
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from conftest import pump
from untitled3000.core.syntax import all_syntaxes

pytestmark = pytest.mark.skipif(
    "php" not in {s.id for s in all_syntaxes()},
    reason="the PHP tool plugins need the PHP syntax (editor 0.8.2)",
)

REPO = Path(__file__).resolve().parent.parent
PLUGINS = ("phpstan_check", "php_cs_fixer_format")
TIMEOUT = 30


def _fake(script: str, mode: str) -> list[str]:
    return [sys.executable, str(REPO / "tests" / script), mode]


@pytest.fixture
def php_home(tmp_path: Path) -> Path:
    home = tmp_path / "home"
    data = home / "data"
    (data / "plugins").mkdir(parents=True)
    for name in PLUGINS:
        shutil.copytree(
            REPO / name, data / "plugins" / name, ignore=shutil.ignore_patterns("__pycache__")
        )
    (data / "plugins.json").write_text(json.dumps({name: {"enabled": True} for name in PLUGINS}))
    (home / "config").mkdir()
    settings = {
        "phpstan_check": {"tool_path": _fake("fake_phpstan.py", "findings")},
        "php_cs_fixer_format": {"tool_path": _fake("fake_php_cs_fixer.py", "format")},
    }
    (home / "config" / "settings.jsonc").write_text(json.dumps(settings))
    return home


@pytest.fixture
def frame(php_home: Path, u3k: Any) -> Iterator[Any]:
    host = u3k.app.plugins
    host.start(defer=False)
    for name in PLUGINS:
        assert host.records[name].state in ("inactive", "active"), host.records[name].error
    yield u3k
    host.shutdown()
    for mod in [m for m in sys.modules if m.startswith("u3k_plugins")]:
        del sys.modules[mod]


def test_findings_after_a_save_and_format_by_command(frame: Any, tmp_path: Path) -> None:
    root = tmp_path / "shop"
    (root / "src").mkdir(parents=True)
    file = root / "src" / "A.php"
    file.write_text("<?php\n$a=1;\n", encoding="utf-8")
    frame.workspace.load(root)
    frame.open_file(file)
    assert pump(lambda: frame.find_view(file.resolve()) is not None, timeout=TIMEOUT)
    view = frame.find_view(file.resolve())
    frame.focus_view(view)
    assert view.buffer.syntax == "php"
    host = frame.app.plugins
    assert pump(lambda: all(host.records[n].state == "active" for n in PLUGINS), timeout=TIMEOUT)

    # PHP CS Fixer: the buffer is formatted through a temporary copy
    assert frame.run_command("php_cs_fixer_format.format_file")
    assert pump(lambda: view.GetText() == "<?php\n$a = 1;\n", timeout=TIMEOUT)
    assert file.read_text(encoding="utf-8") == "<?php\n$a=1;\n"  # the file itself: untouched
    view.Undo()
    assert view.GetText() == "<?php\n$a=1;\n"

    # PHPStan: a save analyses the file; the findings are diagnostics
    view.SetText("<?php\n$a = 1;\n$b = bad!();\n")
    assert frame.run_command("file.save")
    pane = frame.problems
    pane.ensure_built()

    def found() -> list[Any]:
        return [r for r in pane.rows if r.source == "phpstan"]

    assert pump(lambda: len(found()) == 1, timeout=TIMEOUT)
    row = found()[0]
    assert (row.source, row.code) == ("phpstan", "fake.bad")
    assert row.message.startswith("Bad thing on line 3.")
    view.SetText("<?php\n$a = 1;\n")
    assert frame.run_command("file.save")
    assert pump(lambda: not found(), timeout=TIMEOUT)
