"""Prettier: the project's ``prettier`` on the buffer, through stdin / stdout.

``prettier [extra_args] --stdin-filepath <file>``: prettier reads the buffer, picks the
parser from the file name and finds the project's configuration from it (``.prettierrc``,
``prettier.config.js``, ``package.json`` ``"prettier"``, ``.editorconfig``; a file matched by
``.prettierignore`` comes back unchanged). Exit 2 = the file cannot be parsed. A buffer
without a file name has no parser: it is not formatted.

The project's own prettier (``node_modules/.bin``) is used, else the one on ``PATH`` — in a
trusted folder only: ``prettier.config.js`` and prettier plugins are code prettier runs.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from untitled3000 import api

from .formatkit.engine import FailureKind, ToolSpec, first_line
from .formatkit.plugin import Formatter

NAME = "prettier_format"
SYNTAX_ERROR = 2
#: the editor's syntaxes prettier formats without plugins
SYNTAXES = (
    "javascript",
    "typescript",
    "css",
    "scss",
    "less",
    "json",
    "html",
    "markdown",
    "yaml",
)
SUFFIXES = frozenset(
    {
        ".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts", ".css", ".scss", ".less",
        ".json", ".json5", ".jsonc", ".html", ".htm", ".vue", ".md", ".markdown", ".yaml", ".yml",
        ".graphql", ".gql",
    }
)  # fmt: skip
_POSITION = re.compile(r"\((\d+):(\d+)\)")
_NO_PARSER = re.compile(r"No parser (?:could be inferred|and no file path)", re.IGNORECASE)


def build_args(filename: str | None, extra: Sequence[str]) -> list[str]:
    args = [*extra]
    if filename:
        args += ["--stdin-filepath", filename]
    return args


def failure(returncode: int, stderr: str) -> tuple[FailureKind, str] | None:
    if returncode == 0:
        return None
    line = first_line(stderr)
    if _NO_PARSER.search(stderr):
        return "error", "prettier does not know this kind of file (save it under a name first)"
    if returncode == SYNTAX_ERROR and "SyntaxError" in line:
        m = _POSITION.search(line)
        where = f" (line {m.group(1)}, column {m.group(2)})" if m else ""
        return "syntax", f"cannot parse the file{where} — not formatted"
    return "error", f"prettier failed (exit {returncode}): {line or 'no message'}"


SPEC = ToolSpec(
    plugin=NAME,
    tool="prettier",
    label="prettier",
    command_id=f"{NAME}.format_file",
    order=20,
    build_args=build_args,
    failure=failure,
    filename_must_exist=False,
    done_message="formatted",
    unchanged_message="already formatted",
    syntaxes=SYNTAXES,
    suffixes=SUFFIXES,
    noun="web (JavaScript, TypeScript, CSS, JSON, HTML, Markdown, YAML)",
    project_bin_dirs=("node_modules/.bin",),
    uvx=False,
    config_is_code=True,
)


def activate(ctx: api.PluginContext) -> None:
    Formatter(ctx, SPEC).activate()
