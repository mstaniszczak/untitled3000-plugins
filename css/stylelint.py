"""Stylelint for the pack: what it is run with and how its JSON report is read. The rest is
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
    if not isinstance(item, dict) or not isinstance(item.get("text"), str):
        return None
    rule = item["rule"] if isinstance(item.get("rule"), str) else ""
    return Message(
        item["text"].removesuffix(f" ({rule})"),  # the rule is shown as the problem's code
        "warning" if item.get("severity") == "warning" else "error",
        _number(item.get("line")),
        _number(item.get("column")),
        _number(item.get("endLine")),
        _number(item.get("endColumn")),
        rule,
    )


def parse(stdout: str, stderr: str) -> dict[str, list[Message]]:
    """The report of ``--formatter json``: Stylelint 16 and newer print it on stderr, older
    ones on stdout; Node's own warnings may stand on the lines before it."""
    texts = [t for out in (stdout, stderr) for t in (out, *reversed(out.splitlines()))]
    for text in texts:
        try:
            data = json.loads(text)
        except (ValueError, RecursionError):
            continue
        if isinstance(data, list):
            break
    else:
        raise ReportError("no JSON report in Stylelint's output")
    report: dict[str, list[Message]] = {}
    for entry in data:
        if isinstance(entry, dict) and isinstance(entry.get("source"), str):
            items = entry.get("warnings")
            found = map(_message, items if isinstance(items, list) else [])
            report[entry["source"]] = [m for m in found if m is not None]
            for option in entry.get("invalidOptionWarnings") or ():
                if isinstance(option, dict) and isinstance(option.get("text"), str):
                    report[entry["source"]].append(Message(option["text"], "warning"))
    return report


LINTER = Linter(
    key="stylelint",
    label="Stylelint",
    package="stylelint",
    suffixes=frozenset({".css", ".scss", ".less"}),
    args=("--formatter=json", "--allow-empty-input"),
    project_args=("**/*.{css,scss,less}",),
    parse=parse,
    no_config=re.compile(r"No configuration provided"),
    breaks=re.compile("\r\n|[\n\r\f]"),
)
