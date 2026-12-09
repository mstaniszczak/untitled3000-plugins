"""A stand-in for black / isort in the tests: ``python fake_tool.py <mode> [tool args…]``.

It reads stdin (bytes) and, per mode:

* ``format`` — ``a=b`` at a line start becomes ``a = b`` (line breaks kept); exit 0
* ``echo`` — the input unchanged
* ``append-<word>`` — the input plus a line ``# <word>`` (to see the order of a chain)
* ``textmode`` — the input with ``\\n`` → ``\\r\\n`` (a tool echoing in text mode on Windows)
* ``args`` — ``{"args": [...], "cwd": ...}`` as JSON (to check the command line)
* ``syntax`` — black's syntax error: the input echoed, a message on stderr, exit 123
* ``fail`` — a message on stderr, exit 2
* ``empty`` — no output, exit 0
* ``notutf8`` — bytes that are not UTF-8, exit 0
* ``flood`` — writes to stdout without end (for the output cap)
* ``sleep`` — starts a child that sleeps too (its pid → the file in ``$FAKE_PID_FILE``),
  then sleeps 60 s: for timeouts and the tree kill
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time


def main() -> int:
    mode = sys.argv[1]
    args = sys.argv[2:]
    data = sys.stdin.buffer.read()
    out = sys.stdout.buffer
    if mode == "format":
        out.write(re.sub(rb"(?m)^(\w+)=(\w+)", rb"\1 = \2", data))
    elif mode == "echo":
        out.write(data)
    elif mode.startswith("append-"):
        out.write(data + b"# " + mode.removeprefix("append-").encode() + b"\n")
    elif mode == "textmode":
        out.write(data.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
    elif mode == "args":
        out.write(json.dumps({"args": args, "cwd": os.getcwd()}).encode() + b"\n")
    elif mode == "syntax":
        out.write(data)
        sys.stderr.write("error: cannot parse: /p/x.py:3:7: x = (\n")
        return 123
    elif mode == "fail":
        sys.stderr.write("boom: something broke\n")
        return 2
    elif mode == "empty":
        return 0
    elif mode == "notutf8":
        out.write(b"x = '\xff\xfe'\n")
    elif mode == "flood":
        block = b"x" * 65536
        while True:
            sys.stdout.buffer.write(block)
            sys.stdout.buffer.flush()
    elif mode == "sleep":
        pid_file = os.environ.get("FAKE_PID_FILE")
        if pid_file:
            child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
            with open(pid_file, "w", encoding="utf-8") as f:
                f.write(str(child.pid))
        time.sleep(60)
    else:
        sys.stderr.write(f"unknown mode {mode}\n")
        return 99
    return 0


if __name__ == "__main__":
    sys.exit(main())
