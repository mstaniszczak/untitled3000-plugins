"""PHPStan's JSON report (``--error-format=json``) → findings per file. No editor objects.

The report::

    {"totals": {"errors": 0, "file_errors": 2},
     "files": {"/abs/src/A.php": {"errors": 2, "messages": [
         {"message": "…", "line": 12, "ignorable": true, "identifier": "…", "tip": "…"}]}},
     "errors": ["a problem that belongs to no file"]}

A file key can carry a context (``/abs/T.php (in context of class App\\X)``, a trait): the
finding belongs to the file. PHPStan prints the report on stdout and exits 1 when it found
something; other text around the JSON (warnings of PHP itself) is skipped.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

_CONTEXT = " (in context of "


@dataclass(frozen=True, slots=True)
class Finding:
    message: str
    line: int | None  # 1-based, None: the whole file
    identifier: str = ""
    tip: str = ""

    @property
    def text(self) -> str:
        return f"{self.message}\n💡 {self.tip}" if self.tip else self.message


@dataclass(frozen=True, slots=True)
class Report:
    files: dict[str, tuple[Finding, ...]] = field(default_factory=dict)  # by PHPStan's path
    errors: tuple[str, ...] = ()  # problems of the run itself (configuration …)

    @property
    def count(self) -> int:
        return sum(len(found) for found in self.files.values())


class ReportError(ValueError):
    """The output is not PHPStan's JSON report."""


def _json_object(output: str) -> dict[str, Any]:
    start = output.find("{")
    while start != -1:
        try:
            data, _end = json.JSONDecoder().raw_decode(output, start)
        except ValueError:
            start = output.find("{", start + 1)
            continue
        if isinstance(data, dict) and ("files" in data or "totals" in data):
            return data
        start = output.find("{", start + 1)
    raise ReportError("no JSON report in PHPStan's output")


def file_of(key: str) -> str:
    """The file of a ``files`` key (module docstring: the context suffix)."""
    cut = key.find(_CONTEXT)
    return key[:cut] if cut != -1 and key.endswith(")") else key


def _finding(item: Any) -> Finding | None:
    if not isinstance(item, dict) or not isinstance(item.get("message"), str):
        return None
    line = item.get("line")
    identifier, tip = item.get("identifier"), item.get("tip")
    return Finding(
        item["message"],
        line if isinstance(line, int) and not isinstance(line, bool) and line > 0 else None,
        identifier if isinstance(identifier, str) else "",
        tip if isinstance(tip, str) else "",
    )


def parse(output: str) -> Report:
    """The report in ``output``. Raises :class:`ReportError` without one."""
    data = _json_object(output)
    files: dict[str, list[Finding]] = {}
    raw = data.get("files")
    for key, entry in raw.items() if isinstance(raw, dict) else ():
        messages = entry.get("messages") if isinstance(entry, dict) else None
        if not isinstance(key, str) or not isinstance(messages, list):
            continue
        found = [f for f in map(_finding, messages) if f is not None]
        if found:
            files.setdefault(file_of(key), []).extend(found)
    errors = data.get("errors")
    return Report(
        {name: tuple(found) for name, found in files.items()},
        tuple(e for e in errors if isinstance(e, str)) if isinstance(errors, list) else (),
    )
