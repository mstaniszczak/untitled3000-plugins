"""PHP CS Fixer and PHPStan of the ``php`` pack inside the real editor, against stand-in tools:
*Format: Format File* rewrites the buffer through the pack's own ``php-cs-fixer`` formatter
(one undo step, the file untouched), and a save puts PHPStan's findings into the Problems pane
and takes them out again.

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
    not hasattr(api, "AdapterStart"), reason="the php pack needs plugin API 1.8.0 (0.10.0)"
)

REPO = Path(__file__).resolve().parent.parent
TIMEOUT = 30.0

FAKE_PHPSTAN = """\
import json, sys
from pathlib import Path
target = sys.argv[-1]
messages = []
for n, line in enumerate(Path(target).read_text(encoding="utf-8").splitlines(), 1):
    if "bad" in line:
        messages.append({"message": f"Bad thing on line {n}.", "line": n,
                         "identifier": "fake.bad", "tip": "Do the good thing."})
files = {target: {"errors": len(messages), "messages": messages}} if messages else {}
print(json.dumps({"totals": {"errors": 0, "file_errors": len(messages)}, "files": files,
                  "errors": []}))
sys.exit(1 if messages else 0)
"""
FAKE_FIXER = """\
import sys
from pathlib import Path
path = Path(sys.argv[-1])
path.write_bytes(path.read_bytes().replace(b"=1;", b" = 1;"))
"""


@pytest.fixture
def php_home(tmp_path: Path, request: pytest.FixtureRequest) -> Path:
    home = tmp_path / "home"
    data = home / "data"
    (data / "plugins").mkdir(parents=True)
    shutil.copytree(
        REPO / "php", data / "plugins" / "php", ignore=shutil.ignore_patterns("__pycache__")
    )
    (data / "plugins.json").write_text(json.dumps({"php": {"enabled": True}}))
    tools = tmp_path / "tools"
    tools.mkdir()
    (tools / "fake_phpstan.py").write_text(FAKE_PHPSTAN, encoding="utf-8")
    (tools / "fake_fixer.py").write_text(FAKE_FIXER, encoding="utf-8")
    (home / "config").mkdir()
    phpstan = [sys.executable, str(tools / "fake_phpstan.py")]
    fixer = [sys.executable, str(tools / "fake_fixer.py"), "${file}"]
    if getattr(request, "param", "") == "real":  # the real tools: phars run by a real PHP
        php = os.environ["PHP_TOOLS_PHP"]
        phpstan = [php, os.environ["PHP_TOOLS_PHPSTAN"]]
        fixer = [php, os.environ["PHP_TOOLS_CS_FIXER"], "fix", "--quiet", "--no-interaction"]
        fixer += ["--using-cache=no", "${file}"]
    settings = {
        "php": {"phpstan": {"tool_path": phpstan}},
        # the user's own command wins over the pack's (the project's vendor/bin tools)
        "format": {"formatters": {"php-cs-fixer": {"command": fixer}}},
    }
    (home / "config" / "settings.jsonc").write_text(json.dumps(settings))
    return home


@pytest.fixture
def frame(php_home: Path, u3k: Any) -> Iterator[Any]:
    host = u3k.app.plugins
    host.start(defer=False)
    assert host.records["php"].state in ("inactive", "active"), host.records["php"].error
    yield u3k
    host.shutdown()
    for mod in [m for m in sys.modules if m.startswith("u3k_plugins")]:
        del sys.modules[mod]


def _open(frame: Any, file: Path) -> Any:
    frame.open_file(file)
    assert pump(lambda: frame.find_view(file.resolve()) is not None, timeout=TIMEOUT)
    view = frame.find_view(file.resolve())
    frame.focus_view(view)
    assert view.buffer.syntax == "php"
    assert pump(lambda: frame.app.plugins.records["php"].state == "active", timeout=TIMEOUT)
    return view


def test_format_by_command_is_one_undo_step_and_leaves_the_file(frame: Any, tmp_path: Path) -> None:
    root = tmp_path / "shop"
    (root / "src").mkdir(parents=True)
    file = root / "src" / "A.php"
    file.write_bytes(b"<?php\n$a=1;\n")  # LF, whatever the OS
    frame.workspace.load(root)
    view = _open(frame, file)
    assert frame.run_command("format.format_file")
    assert pump(lambda: view.GetText() == "<?php\n$a = 1;\n", timeout=TIMEOUT)
    assert file.read_bytes() == b"<?php\n$a=1;\n"  # the file itself: untouched
    view.Undo()
    assert view.GetText() == "<?php\n$a=1;\n"


def test_phpstan_findings_after_a_save_and_the_commands(frame: Any, tmp_path: Path) -> None:
    root = tmp_path / "shop"
    (root / "src").mkdir(parents=True)
    file = root / "src" / "A.php"
    file.write_bytes(b"<?php\n$a = 1;\n")
    frame.workspace.load(root)
    view = _open(frame, file)
    pane = frame.problems
    pane.ensure_built()

    def found() -> list[Any]:
        return [r for r in pane.rows if r.source == "phpstan"]

    view.SetText("<?php\n$a = 1;\n$b = bad!();\n")
    assert frame.run_command("file.save")
    assert pump(lambda: len(found()) == 1, timeout=TIMEOUT)
    row = found()[0]
    assert (row.source, row.code) == ("phpstan", "fake.bad")
    assert row.message.startswith("Bad thing on line 3.") and "Do the good thing." in row.message

    view.SetText("<?php\n$a = 1;\n")  # fixed: the next save clears the problem
    assert frame.run_command("file.save")
    assert pump(lambda: not found(), timeout=TIMEOUT)

    view.SetText("<?php\n$bad = 1;\n")
    assert frame.run_command("file.save")
    assert pump(lambda: len(found()) == 1, timeout=TIMEOUT)
    assert frame.run_command("php.phpstan_clear")
    assert pump(lambda: not found(), timeout=TIMEOUT)

    assert frame.run_command("php.phpstan_analyse_file")  # by command: the saved file again
    assert pump(lambda: len(found()) == 1, timeout=TIMEOUT)


REAL = all(
    Path(os.environ.get(name, "")).is_file()
    for name in ("PHP_TOOLS_PHP", "PHP_TOOLS_PHPSTAN", "PHP_TOOLS_CS_FIXER")
)


@pytest.mark.skipif(
    not REAL, reason="no PHP_TOOLS_PHP / _PHPSTAN / _CS_FIXER (tests/php/test_real_tools.py)"
)
@pytest.mark.parametrize("php_home", ["real"], indirect=True)
def test_the_real_tools(frame: Any, tmp_path: Path) -> None:
    root = tmp_path / "shop"
    (root / "src").mkdir(parents=True)
    (root / "phpstan.neon").write_text("parameters:\n    level: 5\n    paths:\n        - src\n")
    (root / ".php-cs-fixer.dist.php").write_text(
        "<?php\nreturn (new PhpCsFixer\\Config())->setRules(['@PSR12' => true]);\n"
    )
    file = root / "src" / "A.php"
    file.write_bytes(b"<?php\nfunction f(int $a){return $a;}\necho f('x');\n")
    frame.workspace.load(root)
    view = _open(frame, file)
    assert frame.run_command("format.format_file")
    want = "<?php\n\nfunction f(int $a)\n{\n    return $a;\n}\necho f('x');\n"
    assert pump(lambda: view.GetText() == want, timeout=120)
    pane = frame.problems
    pane.ensure_built()
    assert frame.run_command("file.save")  # the formatted file is saved and analysed
    assert pump(lambda: any(r.source == "phpstan" for r in pane.rows), timeout=120)
    row = next(r for r in pane.rows if r.source == "phpstan")
    assert row.code == "argument.type"
