"""A stand-in for ``php`` in the adapter tests (run through ``sys.executable``): answers the
adapter's Xdebug probe, then plays a script that connects to the adapter like Xdebug does.

Controlled by environment variables (set through the launch configuration's ``env``):
``FAKE_XDEBUG`` the version the probe prints (``none``: no Xdebug), ``FAKE_MODE``
``stop`` (stops at line 1 and waits for ``run``), ``run`` (runs to the end), ``noconnect``,
``child`` (as ``stop``, and starts a child process that sleeps); ``FAKE_REPORT`` a file the
"script" writes its command line, environment and the child's pid to."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fake_dbgp import FakeXdebug

args = sys.argv[1:]
if "-r" in args:
    quiet = os.environ.get("XDEBUG_MODE") == "off" and not any(
        k in os.environ for k in ("XDEBUG_CONFIG", "XDEBUG_SESSION", "XDEBUG_TRIGGER")
    )
    if not quiet and "FAKE_REPORT" in os.environ:  # the probe must not look like a request
        Path(os.environ["FAKE_REPORT"] + ".probe").write_text("loud", encoding="utf-8")
    if os.environ.get("FAKE_PROBE_SLEEP"):
        import time

        time.sleep(float(os.environ["FAKE_PROBE_SLEEP"]))
    version = os.environ.get("FAKE_XDEBUG", "3.9.9")
    sys.stdout.write("" if version == "none" else version)
    sys.exit(0)

flags = {a[2:].split("=", 1)[0]: a.split("=", 1)[1] for a in args if a.startswith("-d")}
script = next(a for a in args if not a.startswith("-"))
mode = os.environ.get("FAKE_MODE", "stop")
report: dict[str, object] = {
    "argv": args,
    "cwd": os.getcwd(),
    "env": {k: os.environ.get(k) for k in ("XDEBUG_MODE", "XDEBUG_CONFIG", "KEPT", "GONE")},
}
child = None
if mode == "child":
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    report["child"] = child.pid
report["pid"] = os.getpid()
Path(os.environ["FAKE_REPORT"]).write_text(json.dumps(report), encoding="utf-8")
sys.stdout.buffer.write("script output ż\n".encode())  # what PHP writes: UTF-8 bytes
sys.stdout.buffer.flush()
if mode == "noconnect":
    sys.exit(3)
uri = Path(script).resolve().as_uri()
peer = FakeXdebug(int(flags["xdebug.client_port"]), uri, host=flags["xdebug.client_host"])
run = peer.next_command("run")
if mode in ("stop", "child"):
    peer.stop_at(run, uri, 1)
    peer.next_command("run")  # continue... or the adapter lets go of us
    peer.end(peer.seen[-1])
else:
    peer.end(run)
peer.closed.wait(5)
