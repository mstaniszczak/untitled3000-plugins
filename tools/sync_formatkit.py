"""Copy ``shared/formatkit/`` into every plugin that runs a project's tool — the formatter
plugins, and ``phpstan_check`` for the tool lookup and the process runner
(``<plugin>/formatkit/``).

A plugin is installed on its own (one folder of this repository), so it cannot import
code from a sibling folder: each formatter ships an identical copy of the shared package.
Edit ``shared/formatkit/`` only, then run::

    uv run python tools/sync_formatkit.py          # write the copies
    uv run python tools/sync_formatkit.py --check  # exit 1 if a copy differs (also a test)
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SOURCE = ROOT / "shared" / "formatkit"


def plugins() -> list[str]:
    """The plugin folders that ship a copy: a ``plugin.json`` and a ``formatkit/`` folder
    (for a new formatter plugin: ``mkdir <plugin>/formatkit``, then run this tool)."""
    return sorted(
        d.name
        for d in ROOT.iterdir()
        if (d / "plugin.json").is_file() and (d / "formatkit").is_dir()
    )


def source_files() -> dict[str, bytes]:
    return {p.name: p.read_bytes() for p in sorted(SOURCE.glob("*.py"))}


def differences() -> list[str]:
    """Copies that are missing, different or extra (relative paths)."""
    want = source_files()
    out: list[str] = []
    for plugin in plugins():
        target = ROOT / plugin / "formatkit"
        have = {p.name: p.read_bytes() for p in sorted(target.glob("*.py"))}
        for name, data in want.items():
            if have.get(name) != data:
                out.append(f"{plugin}/formatkit/{name}")
        out.extend(f"{plugin}/formatkit/{name} (extra)" for name in have.keys() - want.keys())
    return out


def sync() -> list[str]:
    want = source_files()
    written: list[str] = []
    for plugin in plugins():
        target = ROOT / plugin / "formatkit"
        target.mkdir(parents=True, exist_ok=True)
        for extra in {p.name for p in target.glob("*.py")} - want.keys():
            (target / extra).unlink()
            written.append(f"{plugin}/formatkit/{extra} (removed)")
        for name, data in want.items():
            dest = target / name
            if not dest.is_file() or dest.read_bytes() != data:
                dest.write_bytes(data)
                written.append(f"{plugin}/formatkit/{name}")
    return written


def main() -> int:
    parser = argparse.ArgumentParser(description="Copy shared/formatkit into the plugins.")
    parser.add_argument("--check", action="store_true", help="only report differences")
    args = parser.parse_args()
    if args.check:
        diff = differences()
        for d in diff:
            print(f"out of date: {d}")
        return 1 if diff else 0
    for w in sync():
        print(f"wrote {w}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
