"""Starts the Xdebug debug adapter of the PHP pack: ``python -I xdebug_bridge.py`` (the pack's
``debuggers[].command``). Standard library only; the adapter speaks DAP on stdin / stdout.

Run as a script this file is not part of the pack's package, so the pack's own folder goes onto
``sys.path`` here and the adapter is imported by name (the pack's other files import each other
relatively)."""

from __future__ import annotations

import importlib
import os
import sys

if __name__ == "__main__":
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    importlib.import_module("xdebug.bridge").run()
