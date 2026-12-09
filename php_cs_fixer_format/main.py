"""PHP CS Fixer: the project's ``php-cs-fixer`` on a temporary copy of the buffer.

php-cs-fixer does not write a fixed file to stdout (given ``-`` it only reports), so the
buffer goes into a temporary file of the same name and
``php-cs-fixer fix --using-cache=no … <copy>`` rewrites that copy (formatkit ``in_place``).
It runs in the project folder, where ``.php-cs-fixer.php`` / ``.php-cs-fixer.dist.php`` is
looked up; the copy's path replaces the paths of the configuration's finder, its rules
apply. A file that does not parse is left alone by the tool (it lints first).

The project's own tool (``vendor/bin``, or ``tools/php-cs-fixer/vendor/bin`` as the
Symfony docs install it) is used in a trusted folder, else the one on ``PATH``.
"""

from __future__ import annotations

from collections.abc import Sequence

from untitled3000 import api

from .formatkit.engine import FailureKind, ToolSpec
from .formatkit.plugin import Formatter

NAME = "php_cs_fixer_format"
#: https://cs.symfony.com/doc/usage.html#exit-code
CONFIG_ERRORS = frozenset({16, 32})
BIN_DIRS = ("vendor/bin", "tools/php-cs-fixer/vendor/bin")
_LINT = "not fixed due to errors reported during linting"
#: lines every run prints before the interesting one
_CHATTER = (
    "PHP CS Fixer",
    "PHP runtime",
    "Running analysis",
    "Loaded config",
    "Using cache",
    "Paths from configuration",
    "You are running",
    "Fixed ",
    "Found ",
)


def build_args(filename: str | None, extra: Sequence[str]) -> list[str]:
    args = ["fix", "--no-interaction", "--no-ansi", "--using-cache=no", *extra]
    if filename:
        args.append(filename)
    return args


def _message(said: str) -> str:
    lines = [ln.strip() for ln in said.splitlines() if ln.strip()]
    for line in lines:
        if not line.startswith(_CHATTER):
            return line
    return lines[0] if lines else "no message"


def failure(returncode: int, said: str) -> tuple[FailureKind, str] | None:
    """``said``: what the tool printed (stderr, then stdout)."""
    if _LINT in said:
        return "syntax", "the file has a syntax error — not formatted"
    if returncode == 0:
        return None
    if returncode in CONFIG_ERRORS:
        return "error", f"php-cs-fixer configuration error: {_message(said)}"
    return "error", f"php-cs-fixer failed (exit {returncode}): {_message(said)}"


SPEC = ToolSpec(
    plugin=NAME,
    tool="php-cs-fixer",
    label="php-cs-fixer",
    command_id=f"{NAME}.format_file",
    order=20,
    build_args=build_args,
    failure=failure,
    done_message="formatted",
    unchanged_message="already formatted",
    syntaxes=("php",),
    suffixes=frozenset({".php", ".phtml"}),
    noun="PHP",
    project_bin_dirs=BIN_DIRS,
    uvx=False,
    config_is_code=True,
    in_place=True,
    default_name="buffer.php",
)


def activate(ctx: api.PluginContext) -> None:
    Formatter(ctx, SPEC).activate()
