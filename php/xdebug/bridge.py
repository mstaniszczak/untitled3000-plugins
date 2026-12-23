"""PHP debugging: a DAP adapter for Xdebug 3 (``python xdebug_bridge.py``).

Xdebug connects *to the IDE*: the bridge listens on a TCP port (127.0.0.1 unless the
configuration says ``hostname``) and every connection - one PHP script run or web request - is a
DAP thread. Two ways to use it:

* ``program`` given: the bridge starts ``php`` on it with Xdebug told to connect back to the
  bridge's port (a free one unless ``port`` is given); the session ends with the script.
* no ``program`` ("Listen for Xdebug"): it listens on ``port`` (9003) until the session is
  stopped - for a web server, ``bin/console``, PHPUnit, a container (``pathMappings``) ...

Xdebug obeys commands only while a script is stopped, so breakpoints changed while it runs reach
it at its next stop (new connections get them at once), and there is no pause.

The launch arguments are what the pack's ``adapter_start`` hook (``debug.py``) hands over:
``runtimeExecutable`` (the PHP found), ``program`` / ``args`` / ``cwd`` / ``env`` made absolute,
``projectRoot``, and the configuration's own keys (``port``, ``hostname``, ``pathMappings``,
``runtimeArgs``, ``xdebugSettings``, ``stopOnEntry``).
"""

from __future__ import annotations

import asyncio
import codecs
import contextlib
import os
import re
import socket
import xml.etree.ElementTree as ET
from typing import Any

from . import dbgp, paths, procs
from .dap import DapFailure, DapServer, main
from .dbgp import DbgpError, Property
from .session import Connection, LineBreakpoint

DEFAULT_PORT = 9003
MAX_CHILDREN = 100  # per page
#: Xdebug's ``max_data`` (characters of a string value): 2048 keeps a stop with hundreds of big
#: locals well below the packet limit
MAX_DATA = 2048
MAX_PAGES = 20
#: Xdebug connections held at once (one per script run / request in flight); more are refused
MAX_CONNECTIONS = 64
#: how long a new connection may take to send its ``<init>`` packet
INIT_SECONDS = float(os.environ.get("PHP_XDEBUG_INIT_SECONDS", "10"))
#: how long the setup of a new connection (features, breakpoints) may take in all
SETUP_SECONDS = float(os.environ.get("PHP_XDEBUG_SETUP_SECONDS", "30"))
#: a request that arrives before the editor's ``configurationDone`` waits (at most) this long
#: for the breakpoints
HOLD_SECONDS = 30.0
#: the longest thread name taken from a peer
MAX_NAME = 64
#: what Xdebug can break on besides lines (``breakpoint_set -t exception -x <name>``)
EXCEPTION_FILTERS = (
    ("Error", "Errors", True),
    ("Exception", "Exceptions (also caught ones)", False),
    ("Warning", "Warnings", False),
    ("Notice", "Notices", False),
    ("Deprecated", "Deprecations", False),
    ("*", "Everything", False),
)
HIT = re.compile(r"^\s*(>=|==|%)?\s*(\d+)\s*$")
_LOG_EXPR = re.compile(r"\{([^{}]+)\}")
#: an expression that only names a value: ``$a``, ``$a["k"][0]``, ``$this->items``, ``A::$b``
VARIABLE = re.compile(
    r"""^(?:[\\\w]+::)?\$\w+(?:\[(?:\d+|"[^"\\]*"|'[^'\\]*')\]|->\w+|::\$?\w+)*$"""
)
#: listening addresses that are not an address to connect to
_NO_HOST = ("", "0.0.0.0", "::", "[::]")


def xdebug_missing(php: str, version: str) -> str:
    """The one-line message for a PHP that cannot be debugged (``version``: what the probe
    printed, empty when Xdebug is not loaded)."""
    if version.startswith(("1.", "2.")):
        return f"{php} has Xdebug {version}: this debugger needs Xdebug 3 (xdebug.org/download)"
    return (
        f'{php} has no Xdebug (php -v must say "with Xdebug"): on Windows download the '
        "php_xdebug DLL for your PHP version from xdebug.org/download into the ext folder and "
        "add zend_extension=xdebug to php.ini (xdebug.org/wizard reads php -i for you); on "
        "Linux / macOS: pecl install xdebug"
    )


class PhpBridge(DapServer):
    def __init__(self, *a: Any, **kw: Any) -> None:
        super().__init__(*a, **kw)
        self.args: dict[str, Any] = {}
        self.map = paths.PathMap()
        self.server: asyncio.Server | None = None
        self.host = "127.0.0.1"
        self.port = 0
        self.process: asyncio.subprocess.Process | None = None
        self.connections: dict[int, Connection] = {}
        self.sockets: set[asyncio.StreamWriter] = set()
        self.ever_connected = False
        # path key -> (the editor's path, the breakpoints of that file)
        self.breakpoints: dict[str, tuple[str, tuple[LineBreakpoint, ...]]] = {}
        self.filters: tuple[str, ...] = ()
        self._ids = 0
        self._handles: dict[int, tuple[Any, ...]] = {}
        self._terminated = False
        self._stopping = False
        self._configured = asyncio.Event()
        self._starting: asyncio.Task[None] | None = None
        self.budget = dbgp.Budget()

    # -- handles (frames, scopes, values), valid until the thread runs again --------------
    def _ref(self, *value: Any) -> int:
        self._ids += 1
        self._handles[self._ids] = value
        return self._ids

    def _drop_handles(self, conn: Connection) -> None:
        for key in [k for k, v in self._handles.items() if v[1] is conn]:
            del self._handles[key]

    def _lookup(self, handle: object, kind: str | None = None) -> tuple[Any, ...]:
        value = self._handles.get(handle) if isinstance(handle, int) else None
        if value is None or (kind is not None and value[0] != kind):
            raise DapFailure("no longer available: the script has moved on")
        return value

    def _conn(self, thread_id: object) -> Connection:
        conn = self.connections.get(thread_id) if isinstance(thread_id, int) else None
        if conn is None and len(self.connections) == 1:
            conn = next(iter(self.connections.values()))
        if conn is None:
            raise DapFailure("no such PHP request (it has ended)")
        return conn

    # -- lifecycle ----------------------------------------------------------------------
    async def on_initialize(self, args: dict[str, Any]) -> dict[str, Any]:
        return {
            "supportsConfigurationDoneRequest": True,
            "supportsConditionalBreakpoints": True,
            "supportsHitConditionalBreakpoints": True,
            "supportsLogPoints": True,
            "supportsEvaluateForHovers": True,
            "supportsExceptionInfoRequest": True,
            "supportsTerminateRequest": True,
            "exceptionBreakpointFilters": [
                {"filter": f, "label": label, "default": default}
                for f, label, default in EXCEPTION_FILTERS
            ],
        }

    def after_initialize(self) -> None:
        self.event("initialized")

    def _roots(self) -> tuple[str, ...]:
        """The folders whose files a stack frame may open: the project, the working folder and
        the script's folder, next to the mapped ones (``pathMappings``)."""
        program = self.args.get("program")
        return tuple(
            str(r)
            for r in (
                self.args.get("projectRoot"),
                self.args.get("cwd"),
                os.path.dirname(program) if isinstance(program, str) and program else None,
                *self.map.local_roots,
            )
            if r
        )

    async def on_launch(self, args: dict[str, Any]) -> dict[str, Any]:
        self.args = args
        self.map = paths.PathMap.from_launch(args.get("pathMappings"))
        program = args.get("program")
        self.host = str(args.get("hostname") or "127.0.0.1")  # None / "" = loopback
        port = args.get("port")
        if not isinstance(port, int) or isinstance(port, bool) or not 0 <= port <= 65535:
            port = 0 if program else DEFAULT_PORT
        try:
            sock = _listening_socket(self.host, port)
            self.host = sock.getsockname()[0]  # the one address it listens on
            self.server = await asyncio.start_server(self._connected, sock=sock)
        except OSError as e:
            raise DapFailure(
                f"cannot listen for Xdebug on {self.host}:{port}: {e.strerror or e} - is another "
                'debug session (or program) using that port? Set "port" in the configuration '
                "and xdebug.client_port in php.ini to a free one"
            ) from None
        self.port = self.server.sockets[0].getsockname()[1]
        if not program:
            self.output(
                f"Listening for Xdebug on {self.host}:{self.port}. Start PHP with "
                "xdebug.mode=debug and xdebug.start_with_request=yes (or the XDEBUG_SESSION "
                f"cookie / XDEBUG_TRIGGER variable), xdebug.client_host={self._client_host()}, "
                f"xdebug.client_port={self.port}.\n"
            )
        return {}

    on_attach = on_launch

    def _client_host(self) -> str:
        """Where a PHP started by the bridge connects: the listening address, or loopback when
        the bridge listens on every interface."""
        return "127.0.0.1" if self.host in _NO_HOST else self.host

    async def on_configurationDone(self, args: dict[str, Any]) -> dict[str, Any]:
        self._configured.set()  # the breakpoints are in: held requests may go on
        if self.args.get("program"):
            self._starting = self.spawn(self._start_php())
            try:
                await self._starting
            except asyncio.CancelledError:
                raise DapFailure("the session was ended before PHP started") from None
            finally:
                self._starting = None
        return {}

    # -- the script the bridge runs -------------------------------------------------------
    def _environment(self, *, probe: bool = False) -> dict[str, str]:
        """The environment of PHP. The probe's is quiet: whatever Xdebug settings the session's
        environment or php.ini carry, it must not connect to the bridge as a request."""
        env = dict(os.environ)
        names = {k.upper(): k for k in env} if procs.WINDOWS else {k: k for k in env}

        def put(name: str, value: str | None) -> None:
            key = names.get(name.upper() if procs.WINDOWS else name, name)
            if value is None:
                env.pop(key, None)
            else:
                env[key] = value

        given = self.args.get("env")
        given = given if isinstance(given, dict) else {}
        for k, v in given.items():
            put(str(k), None if v is None else str(v))
        if probe:
            put("XDEBUG_MODE", "off")
            for name in ("XDEBUG_CONFIG", "XDEBUG_SESSION", "XDEBUG_TRIGGER"):
                put(name, None)
        elif not self.args.get("noDebug"):
            # an XDEBUG_MODE / XDEBUG_CONFIG of the environment wins over -d: set ours
            put("XDEBUG_MODE", "debug")
            if "XDEBUG_CONFIG" not in given:
                put("XDEBUG_CONFIG", f"client_host={self._client_host()} client_port={self.port}")
        return env

    def _php_argv(self) -> list[str]:
        a = self.args
        argv = [str(a.get("runtimeExecutable") or "")]
        argv += [str(x) for x in a.get("runtimeArgs") or []]
        if not a.get("noDebug"):
            argv += [
                "-dxdebug.mode=debug",
                "-dxdebug.start_with_request=yes",
                f"-dxdebug.client_host={self._client_host()}",
                f"-dxdebug.client_port={self.port}",
            ]
        argv += [str(a["program"]), *[str(x) for x in a.get("args") or []]]
        return argv

    async def _probe_xdebug(self, php: str) -> None:
        """A PHP without Xdebug 3 would run the script to its end without ever stopping: say so
        before starting it."""
        code = "echo extension_loaded('xdebug') ? phpversion('xdebug') : '';"
        probe = [php, *[str(x) for x in self.args.get("runtimeArgs") or []]]
        probe += ["-dxdebug.mode=off", "-dxdebug.start_with_request=no", "-r", code]
        try:
            status, out = await procs.run_quietly(probe, self._environment(probe=True), 20.0)
        except OSError as e:
            raise DapFailure(f"cannot start {php}: {e.strerror or e}") from None
        version = out.strip()
        if status != 0 or not version or version.startswith(("1.", "2.")):
            raise DapFailure(xdebug_missing(php, version))

    async def _start_php(self) -> None:
        a = self.args
        env = self._environment()
        argv = self._php_argv()
        if not os.path.isabs(argv[0]):  # a bare name would be searched in the project first
            raise DapFailure("runtimeExecutable must be the full path of php (the pack finds it)")
        procs.kill_with_bridge()  # PHP and what it starts die with the bridge (Windows)
        if not a.get("noDebug"):
            await self._probe_xdebug(argv[0])
        if self._stopping:
            raise DapFailure("the session was ended before PHP started")
        try:
            self.process = await procs.spawn(argv, a.get("cwd") or None, env)
        except OSError as e:
            raise DapFailure(f"cannot start {argv[0]}: {e.strerror or e}") from None
        self.event("process", {"name": str(a["program"]), "systemProcessId": self.process.pid})
        self.spawn(self._watch_process(self.process))

    async def _pump(self, stream: asyncio.StreamReader | None, category: str) -> None:
        decoder = codecs.getincrementaldecoder("utf-8")("replace")
        while stream is not None:
            data = await stream.read(8192)
            if not data:
                self.output(decoder.decode(b"", final=True), category)
                return
            self.output(decoder.decode(data), category)

    async def _watch_process(self, process: asyncio.subprocess.Process) -> None:
        await asyncio.gather(
            self._pump(process.stdout, "stdout"), self._pump(process.stderr, "stderr")
        )
        code = await process.wait()
        if not self.ever_connected and not self._stopping and not self.args.get("noDebug"):
            self.output(
                "Xdebug did not connect: the script ran without the debugger. Is Xdebug "
                'enabled for this PHP (php -v says "with Xdebug"), and is the port not '
                "blocked by a firewall?\n",
                "important",
            )
        self.event("exited", {"exitCode": code})
        self._terminate()

    def _terminate(self) -> None:
        if not self._terminated:
            self._terminated = True
            self.event("terminated")

    async def on_terminate(self, args: dict[str, Any]) -> dict[str, Any]:
        await self._stop_debuggee()
        self._terminate()
        return {}

    async def on_disconnect(self, args: dict[str, Any]) -> dict[str, Any]:
        await self._stop_debuggee()
        return {}

    def after_disconnect(self) -> None:
        self.finish()

    async def _stop_debuggee(self) -> None:
        """End the session's side: stop listening, let go of every connection (a script the
        bridge started is ended, a web request goes on without the debugger) and end PHP and
        its children if the bridge started them."""
        self._stopping = True
        self._configured.set()
        if self._starting is not None:
            self._starting.cancel()
        if self.server is not None:
            self.server.close()
            self.server = None
        launched = self.process is not None
        for conn in list(self.connections.values()):
            with contextlib.suppress(Exception):
                conn.writer.write(dbgp.command("stop" if launched else "detach", 0))
        for writer in list(self.sockets):
            with contextlib.suppress(Exception):
                writer.close()
        if self.process is not None:
            await procs.kill_tree(self.process)

    async def close(self) -> None:
        await self._stop_debuggee()

    # -- Xdebug connections -------------------------------------------------------------
    async def _connected(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        if self._stopping or len(self.sockets) >= MAX_CONNECTIONS:
            writer.close()
            if not self._stopping:
                self.output(f"Xdebug connection refused: {MAX_CONNECTIONS} are open already\n")
            return
        self.sockets.add(writer)
        self._ids += 1
        conn = Connection(self._ids, writer)
        parser = dbgp.PacketParser(self.budget)
        deadline = asyncio.get_running_loop().time() + INIT_SECONDS  # for the first packet
        try:
            first = True
            while conn.state != "ended":
                try:
                    left = max(deadline - asyncio.get_running_loop().time(), 0.0)
                    data = await asyncio.wait_for(reader.read(65536), left if first else None)
                except TimeoutError:
                    self.output("Xdebug connection dropped: it sent no <init> in time\n")
                    break
                if not data:
                    break
                for packet in parser.feed(data):
                    if first and packet.tag != "init":
                        raise dbgp.ProtocolError("it does not start with <init>")
                    first = False
                    try:
                        self._packet(conn, packet)
                    except (ValueError, KeyError, TypeError):
                        raise dbgp.ProtocolError("a packet with unusable values") from None
        except dbgp.ProtocolError as e:
            self.output(f"Xdebug connection dropped: {e}\n")
        except (ConnectionError, OSError):
            pass
        finally:
            parser.release()
            self._ended(conn)
            self.sockets.discard(writer)

    def _packet(self, conn: Connection, packet: ET.Element) -> None:
        if packet.tag == "init":
            if conn.id in self.connections:
                return  # a second <init> on one connection: ignored
            name = os.path.basename(paths.uri_to_path(packet.get("fileuri", "")))
            conn.name = (name or "PHP")[:MAX_NAME]
            self.connections[conn.id] = conn
            self.ever_connected = True
            self.spawn(self._begin(conn))
        elif packet.tag == "response":
            tid = packet.get("transaction_id", "")
            if not (tid.isascii() and tid.isdigit()):
                raise ValueError("a response without a transaction number")
            fut = conn.pending.pop(int(tid), None)
            if fut is not None and not fut.done():
                fut.set_result(packet)
        elif packet.tag == "stream":
            kind = "stderr" if packet.get("type") == "stderr" else "stdout"
            self.output(dbgp.text_of(packet), kind)
        elif packet.tag == "notify" and packet.get("name") == "breakpoint_resolved":
            bp = packet.find("breakpoint")
            dap_id = conn.dap_ids.get(bp.get("id", "")) if bp is not None else None
            lineno = bp.get("lineno", "") if bp is not None else ""
            if dap_id is not None and lineno.isascii() and lineno.isdigit():
                self.event(
                    "breakpoint",
                    {
                        "reason": "changed",
                        "breakpoint": {"id": dap_id, "verified": True, "line": int(lineno)},
                    },
                )

    def _ended(self, conn: Connection) -> None:
        if conn.state == "ended":
            return
        conn.state = "ended"
        conn.fail_pending()
        with contextlib.suppress(Exception):
            conn.writer.close()
        self._drop_handles(conn)
        if self.connections.pop(conn.id, None) is not None:
            self.event("thread", {"reason": "exited", "threadId": conn.id})

    async def _begin(self, conn: Connection) -> None:
        """Set a new connection up (within :data:`SETUP_SECONDS`), then let the script go."""
        try:
            await asyncio.wait_for(self._setup(conn), SETUP_SECONDS)
        except (DapFailure, TimeoutError):
            self._ended(conn)  # the script ended, or did not answer
            return
        if conn.state == "ended":
            return
        if self.args.get("stopOnEntry"):
            conn.entry = True
            self._resume(conn, "step_into")
        else:
            self._resume(conn, "run")

    async def _setup(self, conn: Connection) -> None:
        with contextlib.suppress(TimeoutError):  # the editor's breakpoints come first
            await asyncio.wait_for(self._configured.wait(), HOLD_SECONDS)
        settings: dict[str, Any] = {
            "max_children": MAX_CHILDREN,
            "max_data": MAX_DATA,
            "max_depth": 1,
        }
        custom = self.args.get("xdebugSettings")
        if isinstance(custom, dict):
            settings.update({str(k): v for k, v in custom.items()})
        for name, value in {**settings, "resolved_breakpoints": 1, "notify_ok": 1}.items():
            with contextlib.suppress(DbgpError):  # an older Xdebug without the feature
                await conn.send("feature_set", {"n": name, "v": value})
        self.event("thread", {"reason": "started", "threadId": conn.id})
        await self._sync(conn)

    # -- breakpoints --------------------------------------------------------------------
    @staticmethod
    def _key(path: str) -> str:
        return paths.clean(path).lower() if procs.WINDOWS else paths.clean(path)

    async def on_setBreakpoints(self, args: dict[str, Any]) -> dict[str, Any]:
        path = str((args.get("source") or {}).get("path") or "")
        wanted: list[LineBreakpoint] = []
        for bp in args.get("breakpoints") or []:
            self._ids += 1
            wanted.append(
                LineBreakpoint(
                    self._ids,
                    int(bp.get("line", 0)),
                    str(bp.get("condition") or ""),
                    str(bp.get("hitCondition") or ""),
                    str(bp.get("logMessage") or ""),
                )
            )
        for bp in wanted:
            if bp.hit_condition and not HIT.match(bp.hit_condition):
                raise DapFailure(
                    f'hit count {bp.hit_condition!r}: use a number, ">= N", "== N" or "% N"'
                )
        self.breakpoints[self._key(path)] = (path, tuple(wanted))
        for conn in self.connections.values():
            if conn.state == "break":
                self.spawn(self._sync_quietly(conn))
        return {"breakpoints": [{"id": bp.id, "verified": True, "line": bp.line} for bp in wanted]}

    async def on_setExceptionBreakpoints(self, args: dict[str, Any]) -> dict[str, Any]:
        self.filters = tuple(str(f) for f in args.get("filters") or [])
        for conn in self.connections.values():
            if conn.state == "break":
                self.spawn(self._sync_quietly(conn))
        return {}

    async def _sync_quietly(self, conn: Connection) -> None:
        """:meth:`_sync` as a task: a script that ended meanwhile is not an error."""
        with contextlib.suppress(DapFailure, DbgpError):
            await self._sync(conn)

    async def _sync(self, conn: Connection) -> None:
        """Bring the connection's breakpoints in line with the editor's (only while the script
        is stopped: Xdebug reads no commands while it runs)."""
        async with conn.sync_lock:
            for key, (path, wanted) in list(self.breakpoints.items()):
                have = conn.applied.get(key)
                if have is not None and have[0] is wanted:
                    continue
                for xid in have[1] if have else ():
                    conn.dap_ids.pop(xid, None)
                    with contextlib.suppress(DbgpError, DapFailure):
                        await conn.send("breakpoint_remove", {"d": xid})
                ids: list[str] = []
                uri = paths.path_to_uri(self.map.to_remote(path))
                for bp in wanted:
                    hit = HIT.match(bp.hit_condition) if bp.hit_condition else None
                    flags: dict[str, object] = {
                        "t": "conditional" if bp.condition else "line",
                        "f": uri,
                        "n": bp.line,
                        "h": hit.group(2) if hit else None,
                        "o": (hit.group(1) or ">=") if hit else None,
                    }
                    try:
                        resp = await conn.send("breakpoint_set", flags, bp.condition)
                    except DbgpError as e:
                        self.event(
                            "breakpoint",
                            {
                                "reason": "changed",
                                "breakpoint": {"id": bp.id, "verified": False, "message": str(e)},
                            },
                        )
                        continue
                    xid = resp.get("id", "")
                    ids.append(xid)
                    conn.dap_ids[xid] = bp.id
                conn.applied[key] = (wanted, ids)
            for name in [f for f in conn.applied_filters if f not in self.filters]:
                with contextlib.suppress(DbgpError, DapFailure):
                    await conn.send("breakpoint_remove", {"d": conn.applied_filters.pop(name)})
            for name in self.filters:
                if name not in conn.applied_filters:
                    with contextlib.suppress(DbgpError):
                        resp = await conn.send("breakpoint_set", {"t": "exception", "x": name})
                        conn.applied_filters[name] = resp.get("id", "")

    # -- running ------------------------------------------------------------------------
    def _resume(self, conn: Connection, command: str) -> None:
        conn.state = "running"
        conn.exception = None
        self._drop_handles(conn)
        self.spawn(self._run(conn, command))

    async def _run(self, conn: Connection, command: str) -> None:
        try:
            resp = await conn.send(command)
        except (DbgpError, DapFailure):
            self._ended(conn)
            return
        status = resp.get("status")
        if status != "break":  # "stopping" / "stopped": the script is over
            with contextlib.suppress(Exception):
                conn.writer.write(dbgp.command("stop", 0))
            self._ended(conn)
            return
        conn.state = "break"
        message = resp.find("message")
        try:
            await self._sync(conn)
            reason, text = "breakpoint", ""
            if message is not None and message.get("exception"):
                reason = "exception"
                conn.exception = (message.get("exception", ""), (message.text or "").strip())
                text = conn.exception[0]
            elif conn.entry:
                reason = "entry"
            elif command != "run":
                reason = "step"
            elif message is not None and await self._logpoint(conn, message):
                self._resume(conn, "run")
                return
        except DapFailure:
            self._ended(conn)  # the script ended while it was being looked at
            return
        conn.entry = False
        body: dict[str, Any] = {"reason": reason, "threadId": conn.id, "allThreadsStopped": False}
        if text:
            body["text"] = text
            body["description"] = f"{text}: {conn.exception[1]}" if conn.exception else text
        self.event("stopped", body)

    async def _logpoint(self, conn: Connection, message: ET.Element) -> bool:
        """The stop is at a logpoint: print its message (``{expression}`` evaluated)."""
        local = self.map.to_local(paths.uri_to_path(message.get("filename", "")))
        try:
            line = int(message.get("lineno", "0") or 0)
        except ValueError:
            return False
        entry = self.breakpoints.get(self._key(local))
        for bp in entry[1] if entry else ():
            if bp.line == line and bp.log_message:
                parts: list[str] = []
                pos = 0
                for m in _LOG_EXPR.finditer(bp.log_message):
                    parts.append(bp.log_message[pos : m.start()])
                    try:
                        parts.append(_plain(await self._eval(conn, m.group(1), 0)))
                    except (DbgpError, DapFailure) as e:
                        if conn.state == "ended":
                            raise
                        parts.append(f"<{e}>")
                    pos = m.end()
                parts.append(bp.log_message[pos:])
                self.output("".join(parts) + "\n", "console")
                return True
        return False

    async def _resume_request(self, args: dict[str, Any], command: str) -> dict[str, Any]:
        conn = self._conn(args.get("threadId"))
        if conn.state != "break":
            raise DapFailure("the script is running")
        await self._sync(conn)
        self._resume(conn, command)
        return {"allThreadsContinued": False}

    async def on_continue(self, args: dict[str, Any]) -> dict[str, Any]:
        return await self._resume_request(args, "run")

    async def on_next(self, args: dict[str, Any]) -> dict[str, Any]:
        return await self._resume_request(args, "step_over")

    async def on_stepIn(self, args: dict[str, Any]) -> dict[str, Any]:
        return await self._resume_request(args, "step_into")

    async def on_stepOut(self, args: dict[str, Any]) -> dict[str, Any]:
        return await self._resume_request(args, "step_out")

    async def on_pause(self, args: dict[str, Any]) -> dict[str, Any]:
        raise DapFailure(
            "Xdebug cannot pause a running script: set a breakpoint where it should stop"
        )

    # -- inspection ---------------------------------------------------------------------
    async def on_threads(self, args: dict[str, Any]) -> dict[str, Any]:
        return {
            "threads": [
                {"id": c.id, "name": f"{c.name} (#{c.id})"} for c in self.connections.values()
            ]
        }

    def _source(self, remote: str) -> dict[str, Any]:
        if "://" in remote:  # eval'd code (dbgp://...): no file to open
            return {"name": remote, "presentationHint": "deemphasize"}
        local = self.map.to_local(remote)
        if paths.is_inside(local, self._roots()):
            return {"name": os.path.basename(local.replace("\\", "/")), "path": local}
        # outside the project and the mapped folders: named, never opened
        return {"name": remote, "presentationHint": "deemphasize"}

    async def on_stackTrace(self, args: dict[str, Any]) -> dict[str, Any]:
        conn = self._conn(args.get("threadId"))
        if conn.state != "break":
            return {"stackFrames": [], "totalFrames": 0}
        resp = await conn.send("stack_get")
        frames: list[dict[str, Any]] = []
        for el in resp.findall("stack"):
            try:  # one bad frame is not the whole stack
                level = int(el.get("level", "0") or 0)
                line = int(el.get("lineno", "0") or 0)
            except ValueError:
                continue
            frames.append(
                {
                    "id": self._ref("frame", conn, level),
                    "name": (el.get("where") or "{main}")[:256],
                    "line": line,
                    "column": 1,
                    "source": self._source(paths.uri_to_path(el.get("filename", ""))),
                }
            )
        start = int(args.get("startFrame") or 0)
        levels = int(args.get("levels") or 0)
        page = frames[start : start + levels] if levels else frames[start:]
        return {"stackFrames": page, "totalFrames": len(frames)}

    async def on_scopes(self, args: dict[str, Any]) -> dict[str, Any]:
        _, conn, level = self._lookup(args.get("frameId"), "frame")
        resp = await conn.send("context_names", {"d": level})
        scopes: list[dict[str, Any]] = []
        for el in resp.findall("context"):
            try:
                cid = int(el.get("id", "0") or 0)
            except ValueError:
                continue
            scope: dict[str, Any] = {
                "name": el.get("name", f"Context {cid}"),
                "variablesReference": self._ref("context", conn, level, cid),
                "expensive": cid != 0,
            }
            if cid == 0:
                scope["presentationHint"] = "locals"
            scopes.append(scope)
        return {"scopes": scopes}

    def _variable(self, conn: Connection, level: int, cid: int, prop: Property) -> dict[str, Any]:
        ref = self._ref("property", conn, level, cid, prop) if prop.children else 0
        out: dict[str, Any] = {
            "name": prop.name,
            "value": prop.value,
            "type": prop.type,
            "variablesReference": ref,
        }
        if prop.fullname.startswith("$") or "::" in prop.fullname:
            out["evaluateName"] = prop.fullname
        return out

    async def on_variables(self, args: dict[str, Any]) -> dict[str, Any]:
        handle = self._lookup(args.get("variablesReference"))
        if handle[0] not in ("context", "property"):
            raise DapFailure("not a value with members")
        kind, conn, level, cid = handle[:4]
        if kind == "context":
            resp = await conn.send("context_get", {"d": level, "c": cid})
            props = [dbgp.parse_property(el) for el in resp.findall("property")]
        elif kind == "property":
            props = await self._children(conn, level, cid, handle[4])
        else:
            raise DapFailure("not a value with members")
        return {"variables": [self._variable(conn, level, cid, p) for p in props]}

    async def _children(
        self, conn: Connection, level: int, cid: int, prop: Property
    ) -> list[Property]:
        if len(prop.inline) >= prop.children or cid < 0:  # cid < 0: an eval result
            return list(prop.inline)
        out: list[Property] = []
        for page in range(MAX_PAGES):
            resp = await conn.send(
                "property_get", {"n": prop.fullname, "d": level, "c": cid, "p": page}
            )
            el = resp.find("property")
            got = [dbgp.parse_property(c) for c in el.findall("property")] if el is not None else []
            out += got
            if not got or len(out) >= prop.children:
                break
        return out

    async def _eval(
        self, conn: Connection, expression: str, level: int, *, code: bool = True
    ) -> Property:
        """The value of ``expression``. ``code=False`` only reads a variable by name: nothing
        is run (a hover must not call ``__get`` or a function)."""
        if conn.state != "break":
            raise DapFailure("the script is running")
        if VARIABLE.match(expression):
            # a variable is read where the frame is; eval runs in the innermost frame only
            # (Xdebug ignores a depth for it)
            with contextlib.suppress(DbgpError):
                resp = await conn.send("property_get", {"n": expression, "d": level})
                el = resp.find("property")
                if el is not None:
                    return dbgp.parse_property(el)
        if not code:
            raise DapFailure("not a variable that can be read")
        resp = await conn.send("eval", None, expression)
        el = resp.find("property")
        if el is None:
            raise DapFailure("no value")
        return dbgp.parse_property(el)

    async def on_evaluate(self, args: dict[str, Any]) -> dict[str, Any]:
        expression = str(args.get("expression") or "").strip()
        if args.get("frameId") is not None:
            _, conn, level = self._lookup(args.get("frameId"), "frame")
        else:
            stopped = [c for c in self.connections.values() if c.state == "break"]
            if not stopped:
                raise DapFailure("nothing is stopped: there is no PHP to ask")
            conn, level = stopped[0], 0
        if expression.endswith(";"):
            expression = expression[:-1]
        if args.get("context") == "hover" and not VARIABLE.match(expression):
            raise DapFailure("not a variable")  # a hover must not run code
        try:
            prop = await self._eval(conn, expression, level, code=args.get("context") != "hover")
        except DbgpError as e:
            raise DapFailure(str(e)) from None
        # a named value can be paged like a variable; an eval result has what came with it
        cid = 0 if VARIABLE.match(expression) else -1
        expandable = prop.children if cid == 0 else len(prop.inline)
        ref = self._ref("property", conn, level, cid, prop) if expandable else 0
        return {"result": prop.value, "type": prop.type, "variablesReference": ref}

    async def on_exceptionInfo(self, args: dict[str, Any]) -> dict[str, Any]:
        conn = self._conn(args.get("threadId"))
        if conn.exception is None:
            raise DapFailure("not stopped on an exception")
        name, text = conn.exception
        return {"exceptionId": name, "description": text, "breakMode": "always"}


def _listening_socket(host: str, port: int) -> socket.socket:
    """A listening socket on exactly one address of ``host`` (``localhost`` is resolved, IPv4
    first, and that address is the one Xdebug is told). On Windows nobody else can bind the port
    while it is held: SO_REUSEADDR there lets another program share (and steal) it."""
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM, flags=socket.AI_PASSIVE)
    if not infos:
        raise OSError(f"{host} has no address")
    family, kind, proto, _, address = next((i for i in infos if i[0] == socket.AF_INET), infos[0])
    sock = socket.socket(family, kind, proto)
    try:
        if procs.WINDOWS:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)  # type: ignore[attr-defined]
        else:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(address)
        sock.listen(128)
        sock.setblocking(False)
    except OSError:
        sock.close()
        raise
    return sock


def _plain(prop: Property) -> str:
    """A value for a log message: strings without their quotes."""
    if prop.type == "string" and len(prop.value) >= 2:
        return prop.value[1:-1].replace('\\"', '"').replace("\\\\", "\\")
    return prop.value


def run() -> None:
    main(PhpBridge)
