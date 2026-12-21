"""Which Node the real-Node tests use: ``JS_DEBUG_NODE``, else ``node`` from ``PATH`` (as on CI,
where the runners have one). None when there is none or it is older than 18."""

from __future__ import annotations

import os
import re
import shutil
import subprocess


def find_node() -> str | None:
    node = os.environ.get("JS_DEBUG_NODE") or shutil.which("node") or ""
    if not node or not os.path.isfile(node):
        return None
    try:
        out = subprocess.run(
            [node, "--version"], capture_output=True, text=True, timeout=20, check=False
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    m = re.match(r"v(\d+)\.", out.strip())
    return node if m and int(m.group(1)) >= 18 else None


NODE: str = find_node() or ""
