"""A stand-in for php-cs-fixer in the tests: ``python fake_php_cs_fixer.py <mode> fix … <file>``.

Like the real tool it rewrites the file named last and prints its report; per mode:

* ``format`` — ``$a=1;`` becomes ``$a = 1;`` (line breaks kept); exit 0
* ``args`` — the file becomes ``{"args": [...], "cwd": ..., "name": ...}`` (JSON)
* ``lint`` — the report of a file that does not parse; the file is left alone; exit 0
* ``config`` — a configuration error on stderr; exit 16
* ``fail`` — a message on stderr; exit 1
"""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path


def main() -> int:
    mode, args = sys.argv[1], sys.argv[2:]
    target = Path(args[-1])
    sys.stderr.write("PHP CS Fixer 3.64.0 by Fabien Potencier\nLoaded config default.\n")
    if mode == "format":
        data = target.read_bytes()
        target.write_bytes(re.sub(rb"(\$[^\s=]+)=(\w+);", rb"\1 = \2;", data))
        print(f"   1) {target}\n\nFixed 1 of 1 files in 0.01 seconds")
    elif mode == "args":
        info = {"args": args[:-1], "cwd": os.getcwd(), "name": target.name}
        target.write_text(json.dumps(info) + "\n", encoding="utf-8")
    elif mode == "lint":
        print("Files that were not fixed due to errors reported during linting before fixing:")
        print(f"   1) {target}")
    elif mode == "config":
        sys.stderr.write("The rules contain unknown fixers: no_such_rule.\n")
        return 16
    elif mode == "fail":
        sys.stderr.write("PHP needs to be a minimum version of PHP 7.4.0.\n")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
