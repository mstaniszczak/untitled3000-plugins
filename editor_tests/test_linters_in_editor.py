"""ESLint of the ``javascript`` pack and Stylelint of the ``css`` pack inside the real editor:
opening a file and saving it put the findings into the Problems pane, at their place, and a
fixed file loses them. Against stand-ins (Python scripts); with ``LINT_PREFIXES`` (see
``tests/lint_real.py``) against the real tools of its first folder.

Run from an editor checkout with API 1.8.0 (``vim/README.md#tests``); older editors skip it."""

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
    not hasattr(api, "AdapterStart"), reason="the packs need plugin API 1.8.0 (0.10.0)"
)

REPO = Path(__file__).resolve().parent.parent
TIMEOUT = 60.0
PREFIX = Path(os.environ.get("LINT_PREFIXES", "").split(os.pathsep)[0] or "none")
REAL = (PREFIX / "node_modules" / "eslint").is_dir() and bool(shutil.which("node"))

FAKE = """\
import json, re, sys
kind, path = sys.argv[1], sys.argv[-1]
text = open(path, encoding="utf-8", newline="").read()
word, rule = {"eslint": ("(?<!=)==(?!=)", "eqeqeq"),
              "stylelint": ("#ggg", "color-no-invalid-hex")}[kind]
found = []
for n, line in enumerate(text.splitlines(), 1):
    for m in re.finditer(word, line):
        found.append({"line": n, "column": m.start() + 1, "endLine": n, "endColumn": m.end() + 1,
                      "message": "Bad.", "text": f"Bad. ({rule})", "ruleId": rule, "rule": rule,
                      "severity": 2 if kind == "eslint" else "error"})
print(json.dumps([{"filePath": path, "source": path, "messages": found, "warnings": found}]))
"""

CASES = {
    "eslint": ("javascript", "a.js", "// c\r\nif (x == 1) {\r\n}\r\n", "==", "===", "eqeqeq"),
    "stylelint": (
        "css",
        "a.scss",
        "/* c */\r\na {\r\n  color: #ggg;\r\n}\r\n",
        "#ggg",
        "#fff",
        "color-no-invalid-hex",
    ),
}


@pytest.fixture(
    params=["fake", pytest.param("real", marks=pytest.mark.skipif(not REAL, reason=""))]
)
def lint_home(tmp_path: Path, request: pytest.FixtureRequest) -> Path:
    home = tmp_path / "home"
    data = home / "data"
    (data / "plugins").mkdir(parents=True)
    for pack in ("css", "javascript"):
        ignore = shutil.ignore_patterns("__pycache__")
        shutil.copytree(REPO / pack, data / "plugins" / pack, ignore=ignore)
    enabled = {"css": {"enabled": True}, "javascript": {"enabled": True}}
    (data / "plugins.json").write_text(json.dumps(enabled))
    (tmp_path / "fake.py").write_text(FAKE, encoding="utf-8")
    (home / "config").mkdir()
    settings: dict[str, Any] = {"lsp": {"enabled": False}}
    for kind, script in (("eslint", "eslint.js"), ("stylelint", "stylelint.mjs")):
        tool = [sys.executable, str(tmp_path / "fake.py"), kind]
        if request.param == "real":
            tool = [str(PREFIX / "node_modules" / kind / "bin" / script)]
        settings[CASES[kind][0]] = {kind: {"tool_path": tool}}
    (home / "config" / "settings.jsonc").write_text(json.dumps(settings))
    return home


@pytest.fixture
def frame(lint_home: Path, u3k: Any) -> Iterator[Any]:
    host = u3k.app.plugins
    host.start(defer=False)
    for pack in ("css", "javascript"):
        assert host.records[pack].state in ("inactive", "active"), host.records[pack].error
    yield u3k
    host.shutdown()
    for mod in [m for m in sys.modules if m.startswith("u3k_plugins")]:
        del sys.modules[mod]


@pytest.mark.parametrize("kind", list(CASES))
def test_findings_when_a_file_is_opened_and_after_a_save(
    frame: Any, tmp_path: Path, kind: str
) -> None:
    pack, name, text, bad, good, rule = CASES[kind]
    root = tmp_path / "my shop"
    root.mkdir()
    rules = json.dumps({rule: "error"})
    (root / "eslint.config.mjs").write_text(f"export default [{{rules: {rules}}}];")
    (root / ".stylelintrc.json").write_text(json.dumps({"rules": {rule: True}}))
    file = root / name
    file.write_bytes(text.encode())
    frame.workspace.load(root)
    pane = frame.problems
    pane.ensure_built()

    def found() -> list[Any]:
        return [r for r in pane.rows if r.source == kind]

    frame.open_file(file)
    assert pump(lambda: frame.find_view(file.resolve()) is not None, timeout=TIMEOUT)
    view = frame.find_view(file.resolve())
    frame.focus_view(view)
    assert pump(lambda: len(found()) == 1, timeout=TIMEOUT)  # opening the file is enough
    assert frame.app.plugins.records[pack].state == "active"
    row = found()[0]
    line = text[: text.index(bad)].count("\n")
    column = text.splitlines()[line].index(bad)
    assert (row.code, row.severity, row.line, row.col) == (rule, 1, line, column), row

    view.SetText(text.replace(bad, good))  # fixed: the save clears it
    assert frame.run_command("file.save")
    assert pump(lambda: not found(), timeout=TIMEOUT)
    view.SetText("\r\n" + text)  # broken again, a line lower
    assert frame.run_command("file.save")
    assert pump(lambda: [r.line for r in found()] == [line + 1], timeout=TIMEOUT)

    assert frame.run_command(f"{pack}.{kind}_clear")
    assert pump(lambda: not found(), timeout=TIMEOUT)
    assert frame.run_command(f"{pack}.{kind}_check_file")
    assert pump(lambda: len(found()) == 1, timeout=TIMEOUT)
    assert frame.run_command(f"{pack}.{kind}_check_project") is not None
