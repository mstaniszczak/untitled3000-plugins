"""Starts the Node.js debug adapter of the javascript pack: ``python -I node_bridge.py`` (the
pack's ``debuggers[].command``). Standard library only; the adapter speaks DAP on stdin / stdout.

Run as a script this file is not part of the pack's package, so the pack's own folder goes onto
``sys.path`` here and the adapter is imported by name."""

from __future__ import annotations

import importlib
import os
import sys

if __name__ == "__main__":
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    importlib.import_module("nodedebug.bridge").run()
