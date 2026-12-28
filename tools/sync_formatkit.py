"""Copy the shared packages into the plugins that use them: ``shared/formatkit/`` into every
formatter plugin (``<plugin>/formatkit/``), ``shared/lintkit/`` into every pack with a linter
(``<plugin>/lintkit/``).

A plugin is installed on its own (one folder of this repository), so it cannot import
code from a sibling folder: each one ships an identical copy of the shared package.
Edit ``shared/<kit>/`` only, then run::

    uv run python tools/sync_formatkit.py          # write the copies
    uv run python tools/sync_formatkit.py --check  # exit 1 if a copy differs (also a test)
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
KITS = ("formatkit", "lintkit")


def plugins(kit: str) -> list[str]:
    """The plugin folders that ship a copy: a ``plugin.json`` and a ``<kit>/`` folder
    (for a new one: ``mkdir <plugin>/<kit>``, then run this tool)."""
    return sorted(
        d.name for d in ROOT.iterdir() if (d / "plugin.json").is_file() and (d / kit).is_dir()
    )


def source_files(kit: str) -> dict[str, bytes]:
    return {p.name: p.read_bytes() for p in sorted((ROOT / "shared" / kit).glob("*.py"))}


def differences() -> list[str]:
    """Copies that are missing, different or extra (relative paths)."""
    out: list[str] = []
    for kit in KITS:
        want = source_files(kit)
        for plugin in plugins(kit):
            target = ROOT / plugin / kit
            have = {p.name: p.read_bytes() for p in sorted(target.glob("*.py"))}
            for name, data in want.items():
                if have.get(name) != data:
                    out.append(f"{plugin}/{kit}/{name}")
            out.extend(f"{plugin}/{kit}/{name} (extra)" for name in have.keys() - want.keys())
    return out


def sync() -> list[str]:
    written: list[str] = []
    for kit in KITS:
        want = source_files(kit)
        for plugin in plugins(kit):
            target = ROOT / plugin / kit
            for extra in {p.name for p in target.glob("*.py")} - want.keys():
                (target / extra).unlink()
                written.append(f"{plugin}/{kit}/{extra} (removed)")
            for name, data in want.items():
                dest = target / name
                if not dest.is_file() or dest.read_bytes() != data:
                    dest.write_bytes(data)
                    written.append(f"{plugin}/{kit}/{name}")
    return written


def main() -> int:
    parser = argparse.ArgumentParser(description="Copy the shared packages into the plugins.")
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
