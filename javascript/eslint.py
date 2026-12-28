"""ESLint for the pack: what it is run with and how its JSON report is read. The rest is
``lintkit`` (finding the project's copy, the runs, the problems in the editor)."""

from __future__ import annotations

import json
import re
from typing import Any

from .lintkit.linter import Linter, Message, ReportError


def _number(value: Any) -> int | None:
    ok = isinstance(value, int) and not isinstance(value, bool) and value > 0
    return value if ok else None


def _message(item: Any) -> Message | None:
    if not isinstance(item, dict) or not isinstance(item.get("message"), str):
        return None
    rule = item.get("ruleId")
    if rule is None and not item.get("fatal") and item["message"].startswith("File ignored"):
        return None  # ESLint's note about a file its configuration leaves out
    return Message(
        item["message"],
        "error" if item.get("severity") == 2 or item.get("fatal") is True else "warning",
        _number(item.get("line")),
        _number(item.get("column")),
        _number(item.get("endLine")),
        _number(item.get("endColumn")),
        rule if isinstance(rule, str) else "",
    )


def parse(stdout: str, _stderr: str) -> dict[str, list[Message]]:
    """The report of ``--format json``. A configuration that prints something of its own puts
    it on the lines before the report, which is one line."""
    for text in (stdout, *reversed(stdout.splitlines())):
        try:
            data = json.loads(text)
        except (ValueError, RecursionError):
            continue
        if isinstance(data, list):
            break
    else:
        raise ReportError("no JSON report in ESLint's output")
    report: dict[str, list[Message]] = {}
    for entry in data:
        if isinstance(entry, dict) and isinstance(entry.get("filePath"), str):
            items = entry.get("messages")
            found = map(_message, items if isinstance(items, list) else [])
            report[entry["filePath"]] = [m for m in found if m is not None]
    return report


LINTER = Linter(
    key="eslint",
    label="ESLint",
    package="eslint",
    suffixes=frozenset({".js", ".mjs", ".cjs", ".jsx", ".ts", ".mts", ".cts", ".tsx"}),
    args=("--format=json", "--no-error-on-unmatched-pattern"),
    project_args=(".",),
    parse=parse,
    # 9 and newer; 8 with .eslintrc
    no_config=re.compile(r"ESLint couldn't find (an eslint\.config|a configuration file)"),
    breaks=re.compile("\r\n|[\n\r\u2028\u2029]"),
    # ESLint 9 looks for its flat configuration from the working folder up, not from the file
    config_files=tuple(f"eslint.config.{e}" for e in ("js", "mjs", "cjs", "ts", "mts", "cts")),
)
