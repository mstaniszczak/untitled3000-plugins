"""A pack's linter against the real tool. ``LINT_PREFIXES`` names folders that hold
``node_modules/eslint`` and / or ``node_modules/stylelint`` (``npm install --prefix <folder>
eslint stylelint``), separated like ``PATH``: one per version to test. Without it the real-tool
tests are skipped. Nothing is installed or changed there."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
from pathlib import Path
from typing import Any

import pytest

PREFIXES = [Path(p) for p in os.environ.get("LINT_PREFIXES", "").split(os.pathsep) if p]


def versions(package: str) -> list[Any]:
    """The installed copies as pytest parameters: ``(folder, major version)``."""
    out: list[Any] = []
    for prefix in PREFIXES:
        manifest = prefix / "node_modules" / package / "package.json"
        if manifest.is_file() and shutil.which("node"):
            version = json.loads(manifest.read_text(encoding="utf-8"))["version"]
            out.append(pytest.param(prefix, int(version.split(".")[0]), id=version))
    return out or [pytest.param(None, 0, marks=pytest.mark.skip(reason="no LINT_PREFIXES"))]


def check(kit: Any, linter: Any, prefix: Path, root: Path, *names: str) -> Any:
    """What the pack finds in ``names`` of ``root`` (none: the whole project) with the copy in
    ``prefix``."""
    script = kit.package_script(prefix, linter.package)
    assert script is not None
    settings = kit.Settings(tool_path=(str(script),))
    files = [root / n for n in names]
    return asyncio.run(kit.check(linter, root, files, settings, trusted=True))


def seen(result: Any, root: Path) -> dict[str, list[tuple[str, str, str]]]:
    """``{file: [(rule, severity, underlined text)]}``."""
    out: dict[str, list[tuple[str, str, str]]] = {}
    for name, checked in result.files.items():
        rows = [
            (f.code, f.severity, checked.text[slice(*f.span)] if f.span else "")
            for f in checked.findings
        ]
        out[Path(name).relative_to(root).as_posix()] = rows
    return out
