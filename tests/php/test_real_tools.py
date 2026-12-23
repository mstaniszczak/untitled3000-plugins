"""PHPStan and PHP CS Fixer against the real tools. Skipped unless these are set:

* ``PHP_TOOLS_PHP``: the ``php`` executable;
* ``PHP_TOOLS_PHPSTAN``: a ``phpstan.phar``;
* ``PHP_TOOLS_CS_FIXER``: a ``php-cs-fixer.phar``.

Nothing is installed or changed there; every process ends with its test."""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
from pathlib import Path

import pytest

from php import phpstan

PHP = os.environ.get("PHP_TOOLS_PHP", "")
PHPSTAN = os.environ.get("PHP_TOOLS_PHPSTAN", "")
CS_FIXER = os.environ.get("PHP_TOOLS_CS_FIXER", "")
FOLDER = Path(__file__).resolve().parents[2] / "php"

needs_phpstan = pytest.mark.skipif(
    not (PHP and PHPSTAN and Path(PHP).is_file() and Path(PHPSTAN).is_file()),
    reason="no PHP and phpstan.phar (PHP_TOOLS_PHP, PHP_TOOLS_PHPSTAN)",
)
needs_cs_fixer = pytest.mark.skipif(
    not (PHP and CS_FIXER and Path(PHP).is_file() and Path(CS_FIXER).is_file()),
    reason="no PHP and php-cs-fixer.phar (PHP_TOOLS_PHP, PHP_TOOLS_CS_FIXER)",
)

BAD = """<?php

function add(int $a, int $b): int
{
    return $a + $b;
}

echo add(1, 'two');
echo undefined_function();
"""
GOOD = """<?php

function twice(int $a): int
{
    return $a * 2;
}

echo twice(2);
"""


def _settings(*tool: str, **values: object) -> phpstan.Settings:
    given = {"phpstan.tool_path": list(tool), **values}
    return phpstan.Settings.from_lookup(lambda key, default: given.get(key, default))


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "shop"
    (root / "src").mkdir(parents=True)
    (root / "src" / "Bad.php").write_text(BAD, encoding="utf-8")
    (root / "src" / "Good.php").write_text(GOOD, encoding="utf-8")
    (root / "phpstan.neon").write_text("parameters:\n    level: 5\n    paths:\n        - src\n")
    return root


@needs_phpstan
def test_phpstan_reports_the_findings_of_a_file(project: Path) -> None:
    s = _settings(PHP, PHPSTAN, **{"phpstan.timeout_s": 120})
    bad = project / "src" / "Bad.php"
    result = asyncio.run(phpstan.analyse(project, [bad], s, trusted=True))
    assert result.report is not None, result.message + result.detail
    assert result.report.errors == ()
    (found,) = result.report.files.values()
    by_line = {f.line: f for f in found}
    assert 8 in by_line and 9 in by_line, found  # the wrong argument, the unknown function
    assert by_line[9].identifier == "function.notFound"
    assert Path(next(iter(result.report.files))).samefile(bad)
    good = project / "src" / "Good.php"
    clean = asyncio.run(phpstan.analyse(project, [good], s, trusted=True))
    assert clean.report is not None and clean.report.count == 0


@needs_phpstan
def test_phpstan_analyses_the_project_by_its_configuration(project: Path) -> None:
    s = _settings(PHP, PHPSTAN, **{"phpstan.timeout_s": 120})
    result = asyncio.run(phpstan.analyse(project, [], s, trusted=True))
    assert result.report is not None, result.message + result.detail
    assert [Path(n).name for n in result.report.files] == ["Bad.php"]


@needs_phpstan
def test_a_bad_configuration_is_a_message(project: Path) -> None:
    (project / "phpstan.neon").write_text("parameters:\n    level: [unclosed\n")
    s = _settings(PHP, PHPSTAN, **{"phpstan.timeout_s": 120})
    result = asyncio.run(phpstan.analyse(project, [], s, trusted=True))
    assert result.report is None or result.report.errors or result.report.count == 0
    if result.report is None:
        assert result.message.startswith(("failed", "stopped"))


@needs_phpstan
def test_the_time_limit_ends_the_real_tool(project: Path) -> None:
    s = _settings(PHP, PHPSTAN, **{"phpstan.timeout_s": 1})
    result = asyncio.run(phpstan.analyse(project, [], s, trusted=True))
    assert result.report is None and "stopped after 1 s" in result.message


# -- PHP CS Fixer, started the way the editor starts a ``temp_file`` formatter ------------------
def _formatter_argv(copy: Path) -> list[str]:
    """The pack's own command, with ``${file}`` the copy and the phar instead of the program."""
    manifest = json.loads((FOLDER / "plugin.json").read_text(encoding="utf-8"))
    (fmt,) = manifest["contributes"]["formatters"]
    argv = [str(copy) if a == "${file}" else a for a in fmt["command"]["default"]]
    return [PHP, CS_FIXER, *argv[1:]]


def _fix(project: Path, text: str, name: str = "a.php") -> tuple[int, str, str]:
    """The text of a copy in the editor's temporary folder, fixed in place, in the project."""
    temp = project.parent / "editor-temp"
    temp.mkdir(exist_ok=True)
    copy = temp / name
    copy.write_text(text, encoding="utf-8", newline="")
    done = subprocess.run(
        _formatter_argv(copy), cwd=project, capture_output=True, text=True, timeout=120,
        stdin=subprocess.DEVNULL,
    )  # fmt: skip
    return done.returncode, copy.read_text(encoding="utf-8"), done.stdout + done.stderr


@needs_cs_fixer
def test_php_cs_fixer_formats_a_copy_with_the_projects_rules(project: Path) -> None:
    (project / ".php-cs-fixer.dist.php").write_text(
        "<?php\nreturn (new PhpCsFixer\\Config())->setRules(["
        "'@PSR12' => true, 'array_syntax' => ['syntax' => 'short']])"
        "->setFinder(PhpCsFixer\\Finder::create()->in(__DIR__ . '/src'));\n"
    )
    code, text, said = _fix(project, "<?php\n$a=array(1);\nfunction f( $x ){return $x;}\n")
    assert code == 0, said
    assert text == "<?php\n\n$a = [1];\nfunction f($x)\n{\n    return $x;\n}\n"
    # the project's own file is untouched: only the copy was fixed
    assert (project / "src" / "Bad.php").read_text(encoding="utf-8") == BAD


@needs_cs_fixer
def test_php_cs_fixer_leaves_a_file_with_a_syntax_error_alone(project: Path) -> None:
    (project / ".php-cs-fixer.dist.php").write_text(
        "<?php\nreturn (new PhpCsFixer\\Config())->setRules(['@PSR12' => true]);\n"
    )
    broken = "<?php\n$a=;\n"
    code, text, _ = _fix(project, broken)
    assert code == 0 and text == broken  # the tool lints first and skips it: nothing to apply


@needs_cs_fixer
def test_php_cs_fixer_reports_a_wrong_configuration(project: Path) -> None:
    (project / ".php-cs-fixer.dist.php").write_text(
        "<?php\nreturn (new PhpCsFixer\\Config())->setRules(['no_such_rule' => true]);\n"
    )
    code, text, said = _fix(project, "<?php\n$a=1;\n")
    assert code == 16 and "no_such_rule" in said and text == "<?php\n$a=1;\n"


@needs_cs_fixer
def test_php_cs_fixer_does_not_write_the_fixed_text_to_stdout() -> None:
    """The reason the formatter works on a copy (``mode: temp_file``): ``fix -`` only reports."""
    manifest = json.loads((FOLDER / "plugin.json").read_text(encoding="utf-8"))
    (fmt,) = manifest["contributes"]["formatters"]
    assert fmt["mode"] == "temp_file" and "-" not in fmt["command"]["default"]
    done = subprocess.run(
        [PHP, CS_FIXER, "fix", "--quiet", "--no-interaction", "--using-cache=no",
         "--rules=@PSR12", "-"],
        input="<?php\n$a=1;\n", capture_output=True, text=True, timeout=120,
    )  # fmt: skip
    assert "$a = 1;" not in done.stdout and done.returncode == 8


@needs_phpstan
def test_a_file_excluded_by_the_configuration_is_not_a_failure(project: Path) -> None:
    (project / "phpstan.neon").write_text(
        "parameters:\n    level: 5\n    paths:\n        - src\n    excludePaths:\n"
        "        - src/Bad.php\n"
    )
    s = _settings(PHP, PHPSTAN, **{"phpstan.timeout_s": 120})
    result = asyncio.run(phpstan.analyse(project, [project / "src" / "Bad.php"], s, trusted=True))
    assert result.report is not None and result.excluded, result.message + result.detail
