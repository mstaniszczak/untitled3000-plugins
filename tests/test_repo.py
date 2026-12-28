"""Repository rules: the copies of the shared packages are in sync; no private files are tracked."""

from __future__ import annotations

import importlib.util
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
PRIVATE = [
    "CLAUDE.md",
    ".claude/",
    "AGENTS.md",
    "HANDOFF.md",
    "task_plan.md",
    "findings.md",
    "progress.md",
    "plugins_plan.md",
    "RETRO.md",
    "ROADMAP.md",
]


def test_copies_match_the_shared_packages() -> None:
    spec = importlib.util.spec_from_file_location(
        "sync_formatkit", REPO / "tools" / "sync_formatkit.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.differences() == [], "run: uv run python tools/sync_formatkit.py"


def test_private_files_are_ignored() -> None:
    ignore = (REPO / ".gitignore").read_text(encoding="utf-8").splitlines()
    for name in PRIVATE:
        assert name in ignore


def test_no_private_file_is_tracked() -> None:
    try:
        tracked = subprocess.run(
            ["git", "ls-files"], cwd=REPO, capture_output=True, text=True, check=True
        ).stdout.splitlines()
    except (OSError, subprocess.CalledProcessError):
        return  # not a git checkout (an unpacked archive)
    for name in PRIVATE:
        if name.endswith("/"):
            assert not any(t.startswith(name) for t in tracked)
        else:
            assert not any(t == name or t.endswith("/" + name) for t in tracked)
