"""Running a pack's Prettier formatter the way the editor does, against a real Prettier.

``PRETTIER_PREFIX`` is a folder that holds ``node_modules/.bin/prettier`` (made with
``npm install --prefix <folder> prettier``); without it the real-tool tests are skipped.
Nothing is installed or changed there: the folder is copied into the test's project.
"""

from __future__ import annotations

import asyncio
import os
import shutil
from importlib.metadata import version
from pathlib import Path

from untitled3000.core.language_packs import FormatterContribution
from untitled3000.core.pack_tools import os_key
from untitled3000.core.plugin_manifest import validate_plugin_dir
from untitled3000.services.formatting import run_formatter

REPO = Path(__file__).resolve().parents[1]
PREFIX = os.environ.get("PRETTIER_PREFIX", "")
MODULES = Path(PREFIX) / "node_modules" if PREFIX else None
AVAILABLE = bool(MODULES and (MODULES / ".bin").is_dir() and shutil.which("node"))


def pack_formatter(pack: str, name: str) -> FormatterContribution:
    m = validate_plugin_dir(REPO / pack, editor_version=version("untitled3000"), expected_name=pack)
    (found,) = [f for f in m.pack.formatters if f.name == name]
    return found


def project_with_prettier(root: Path) -> Path:
    """``root`` with the real Prettier in its ``node_modules`` (a copy)."""
    assert MODULES is not None
    shutil.copytree(MODULES, root / "node_modules", symlinks=True)
    return root


def format_text(
    pack: str, name: str, root: Path, file: Path, text: str, *, trusted: bool = True
) -> str:
    """What the editor's formatter run returns for ``text`` of ``file`` in the project ``root``."""
    fmt = pack_formatter(pack, name)
    argv = fmt.command.for_os(os_key())
    assert argv is not None
    return asyncio.run(
        run_formatter(
            fmt,
            argv,
            text,
            path=file,
            project_root=root,
            trusted=trusted,
            timeout_s=60,
            project_dirs=fmt.command.project_dirs,
            install_hint=fmt.install_hint,
            # a PATH without Prettier: only the project's copy can be found
            search_path=str(root / "no-path"),
        )
    )
