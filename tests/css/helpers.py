"""Shared by the css pack's tests: a project on disk as the editor's file index would list it."""

from __future__ import annotations

import os
import shutil
import time
from pathlib import Path

from css import defs
from css.defs_index import Budget, Snapshot

FIXTURE = Path(__file__).parent / "fixture_project"


def copy_project(tmp_path: Path, name: str = "app") -> Path:
    """The fixture project copied below ``tmp_path`` (its path has a space and a non-ASCII
    letter, as a user's may)."""
    root = tmp_path / f"{name} żółty"
    shutil.copytree(FIXTURE, root)
    return root


def snapshot(root: Path, overrides: dict[str, str] | None = None) -> Snapshot:
    """The files of ``root`` as the editor's index lists them (``node_modules`` too: the
    index lists what the project does not ignore)."""
    paths = []
    for folder, _dirs, files in os.walk(root):
        for f in files:
            paths.append(Path(folder, f).relative_to(root).as_posix())
    return Snapshot(str(root), tuple(sorted(paths)), 1, overrides or {})


def goto(
    root: Path,
    rel: str,
    needle: str,
    syntax: str | None = None,
    *,
    nth: int = 0,
    shift: int = 1,
    text: str | None = None,
    budget: Budget | None = None,
) -> list[tuple[str, int]]:
    """``(file relative to root, 0-based line)`` of the definitions of the ``nth`` ``needle``
    in ``rel`` (the caret ``shift`` characters into it)."""
    path = root / rel
    body = text if text is not None else path.read_text(encoding="utf-8")
    pos = -1
    for _ in range(nth + 1):
        pos = body.index(needle, pos + 1)
    syntax = syntax or {".scss": "scss", ".less": "less"}.get(path.suffix, "css")
    req = defs.Request(syntax, body, pos + shift, str(path))
    found = defs.find_definitions(req, snapshot(root), budget or Budget(time.monotonic() + 30))
    out = []
    for loc in found:
        p = Path(loc.path)
        out.append((p.relative_to(root).as_posix(), loc.line))
    return out
