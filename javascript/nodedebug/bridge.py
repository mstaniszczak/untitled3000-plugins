"""The Node.js debug adapter: DAP towards the editor, the V8 inspector (Chrome DevTools Protocol)
towards Node.

``launch`` starts ``node --inspect-brk=127.0.0.1:0 program`` (the script waits until the
breakpoints are set, then runs); ``attach`` connects to a process started with ``--inspect``
(``address`` a loopback address, ``port`` 9229 by default, or ``websocketAddress``).

One thread (the main one): worker threads and child processes are not followed. Files are matched
by their path, so code is debugged as Node runs it: TypeScript that Node runs itself (type
stripping keeps the lines) works; the output of a bundler or ``tsc`` shows the generated
JavaScript (source maps are not read).
"""

from __future__ import annotations

import asyncio
import codecs
import contextlib
import json
import logging
import os
import re
from typing import Any

from . import inspector, procs, ws
from .dap import DapFailure, DapServer, main
from .paths import url_pattern, url_to_path

THREAD_ID = 1
CONNECT_TIMEOUT_S = 10.0
MAX_VARIABLES = 1000  # shown of one object (the rest is counted in a last line)
MAX_TEXT = 100_000  # the largest value shown as one string
MAX_SCRIPTS = 50_000
PRELOAD = "node_preload.js"
MAX_ENTRY_STEPS = 8
MAX_INTERNAL_STEPS = 12  # steps out of Node's own files after one step of the user's
REQUEST_TIMEOUT_S = 10.0  # every inspector request
EVALUATE_TIMEOUT_S = 60.0  # an expression of the user's may run long (Pause / Stop end it)
PUMP_GRACE_S = 1.0  # output still read after Node itself has ended
PARTIAL_LINE_S = 0.3  # stderr text without a newline is shown after this
MAX_URL = 4096
MAX_URL_TOTAL = 4_000_000
log = logging.getLogger(__name__)
#: lines Node prints about the inspector itself, kept out of the program's output
_INSPECTOR_NOISE = re.compile(
    r"^(Debugger listening on ws://\S+|For help, see: https://nodejs\.org/\S+"
    r"|Debugger attached\.|Waiting for the debugger to disconnect\.\.\.|Debugger ending on ws://\S+)\r?\n",
    re.MULTILINE,
)
_INSPECTOR_FAILED = re.compile(r"^Starting inspector on \S+ failed: (.+)$", re.MULTILINE)
_LOG_EXPR = re.compile(r"\{([^{}]+)\}")
HIT = re.compile(r"^\s*(>=|==|%)?\s*(\d+)\s*$")
_SCOPE_NAMES = {
    "local": "Local",
    "closure": "Closure",
    "block": "Block",
    "module": "Module",
    "script": "Script",
    "global": "Global",
    "catch": "Catch",
    "with": "With",
    "eval": "Eval",
}


class CdpError(Exception):
    """An error response from the inspector."""


def describe(obj: dict[str, Any]) -> str:
    """A ``RemoteObject`` as one line."""
    kind = obj.get("type")
    if "unserializableValue" in obj:
        return str(obj["unserializableValue"])
    if kind == "undefined":
        return "undefined"
    if kind == "string":
        return json.dumps(str(obj.get("value", ""))[:MAX_TEXT], ensure_ascii=False)
    if kind in ("number", "boolean"):
        return json.dumps(obj.get("value"))
    if obj.get("subtype") == "null":
        return "null"
    text = str(obj.get("description") or kind or "")
    if kind == "function":
        return text.split("\n", 1)[0][:120]
    preview = obj.get("preview")
    if isinstance(preview, dict) and obj.get("subtype") not in ("error", "date", "regexp"):
        props = [
            (
                p.get("value", "")
                if preview.get("subtype") == "array"
                else f"{p.get('name')}: {p.get('value', '')}"
            )
            for p in preview.get("properties", [])
        ]
        more = ", …" if preview.get("overflow") else ""
        body = ", ".join(props) + more
        if preview.get("subtype") == "array":
            return f"{text} [{body}]"
        return f"{text} {{{body}}}" if text != "Object" else f"{{{body}}}"
    return text[:MAX_TEXT]


def _preload_path() -> str | None:
    """The pack's ``node_preload.js`` (next to this package), or None."""
    preload = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), PRELOAD)
    return preload if os.path.isfile(preload) else None


def _preload_args() -> list[str]:
    """``--require node_preload.js``: children of the program do not inherit the inspector
    flag."""
    preload = _preload_path()
    return ["--require", preload] if preload else []


def _int(value: object, default: int = 0) -> int:
    """An integer from what the inspector sent; ``default`` for anything else."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return default
    return int(value)


def _dict(value: object) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def type_of(obj: dict[str, Any]) -> str:
    return str(obj.get("className") or obj.get("subtype") or obj.get("type") or "")


def hit_matches(condition: str, count: int) -> bool:
    """Is the ``count``-th hit one the hit condition (``N`` / ``>= N`` = from the N-th on,
    ``== N`` = only the N-th, ``% N`` = every N-th) lets stop?"""
    m = HIT.match(condition)
    if m is None:
        return True
    n = int(m.group(2))
    op = m.group(1) or ">="
    if op == "==":
        return count == n
    if op == "%":
        return n > 0 and count % n == 0
    return count >= n


def log_expression(message: str) -> str:
    """A logpoint as a breakpoint condition: prints and never stops. ``{expr}`` is the value of
    an expression; one that throws shows the error instead of ending the logpoint."""
    parts: list[str] = []
    pos = 0
    for m in _LOG_EXPR.finditer(message):
        parts.append(json.dumps(message[pos : m.start()]))
        parts.append(
            f"String((()=>{{try{{return ({m.group(1)})}}catch(e){{return '<'+e+'>'}}}})())"
        )
        pos = m.end()
    parts.append(json.dumps(message[pos:]))
    return f"(console.log({' + '.join(parts)}), false)"


class NodeBridge(DapServer):
    def __init__(self, *a: Any, **kw: Any) -> None:
        super().__init__(*a, **kw)
        self.args: dict[str, Any] = {}
        self.process: asyncio.subprocess.Process | None = None
        self.ws: ws.WebSocket | None = None
        self._next = 0
        self._pending: dict[int, asyncio.Future[dict[str, Any]]] = {}
        self._endpoint: asyncio.Future[tuple[str, int, str]] | None = None
        self.scripts: dict[str, str] = {}  # scriptId → url
        self.breakpoints: dict[str, list[str]] = {}  # path → CDP breakpoint ids
        self.dap_ids: dict[str, int] = {}  # CDP breakpoint id → DAP id
        self.hit_conditions: dict[int, str] = {}  # DAP id → hit condition
        self.hit_counts: dict[int, int] = {}
        self._ids = 0
        self.frames: list[dict[str, Any]] = []  # callFrames of the current stop
        self._refs: dict[int, tuple[str, dict[str, Any] | None]] = {}  # objectId, this
        self.exception: dict[str, Any] | None = None
        self._expect = "entry"  # why the next pause happens: entry | step | pause | ""
        self._running = False  # configurationDone was sent
        self._terminated = False
        self._attached = False
        self._no_debug = False
        self._stderr_tail = ""
        self._entry_steps = 0
        self._internal_steps = 0
        self._main_context: int | None = None
        self._script_chars = 0
        self._evaluations: set[asyncio.Future[dict[str, Any]]] = set()

    # -- the inspector ------------------------------------------------------------------
    async def cdp(
        self, method: str, _timeout: float = REQUEST_TIMEOUT_S, **params: Any
    ) -> dict[str, Any]:
        if self.ws is None:
            raise DapFailure("not connected to Node")
        self._next += 1
        number = self._next
        fut: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        self._pending[number] = fut
        try:
            await self.ws.send(json.dumps({"id": number, "method": method, "params": params}))
        except ws.WebSocketError:
            self._pending.pop(number, None)
            raise DapFailure("Node has ended") from None
        try:
            return await asyncio.wait_for(fut, _timeout)
        except TimeoutError:
            self._pending.pop(number, None)
            raise DapFailure(
                f"Node did not answer {method} in {_timeout:g} s (is the program stuck? "
                "use Pause or Stop)"
            ) from None

    async def _receive(self, sock: ws.WebSocket) -> None:
        try:
            while True:
                raw = await sock.recv()
                if raw is None:
                    break
                try:
                    self._dispatch(raw)
                except Exception:  # one bad message from Node must not end the session
                    log.exception("a malformed inspector message was dropped")
        except ws.WebSocketError as e:
            self.output(f"the inspector connection was dropped: {e}\n", "stderr")
        finally:
            with contextlib.suppress(Exception):
                await sock.close()
            for fut in self._pending.values():
                if not fut.done():
                    fut.set_exception(DapFailure("Node has ended"))
            self._pending.clear()
            self.ws = None
            if self.process is None:  # attached: the connection was the session
                self._terminate()

    def _dispatch(self, raw: str) -> None:
        msg = json.loads(raw)
        if not isinstance(msg, dict):
            return
        number = msg.get("id")
        if isinstance(number, int) and not isinstance(number, bool):
            fut = self._pending.pop(number, None)
            if fut is None or fut.done():
                return
            error = msg.get("error")
            if isinstance(error, dict):
                fut.set_exception(CdpError(str(error.get("message", "error"))))
            else:
                fut.set_result(_dict(msg.get("result")))
        elif "id" not in msg:
            handler = getattr(self, "cdp_" + str(msg.get("method", "")).replace(".", "_"), None)
            if handler is not None:
                handler(_dict(msg.get("params")))

    async def _connect(self, host: str, port: int, path: str) -> None:
        try:
            self.ws = await ws.connect(host, port, path, timeout=CONNECT_TIMEOUT_S)
        except (ws.WebSocketError, ValueError) as e:
            raise DapFailure(f"cannot connect to the Node inspector: {e}") from None
        self.spawn(self._receive(self.ws))
        try:
            await self.cdp("Runtime.enable")
            await self.cdp("Debugger.enable")
            await self.cdp("Debugger.setAsyncCallStackDepth", maxDepth=0)
            with contextlib.suppress(CdpError):
                preload = _preload_path()
                patterns = ["^node:", *([url_pattern(preload)] if preload else [])]
                await self.cdp("Debugger.setBlackboxPatterns", patterns=patterns)
        except CdpError as e:
            raise DapFailure(f"the Node inspector refused to start: {e}") from None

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
                {"filter": "uncaught", "label": "Uncaught exceptions", "default": True},
                {"filter": "all", "label": "Caught exceptions", "default": False},
            ],
        }

    async def on_launch(self, args: dict[str, Any]) -> dict[str, Any]:
        self.args = args
        program = args.get("program")
        if not program:
            raise DapFailure('the configuration has no "program"')
        self._no_debug = bool(args.get("noDebug"))
        argv = [
            str(args.get("runtimeExecutable") or "node"),
            *([] if self._no_debug else ["--inspect-brk=127.0.0.1:0", *_preload_args()]),
            *[str(x) for x in args.get("runtimeArgs") or []],
            str(program),
            *[str(x) for x in args.get("args") or []],
        ]
        env = dict(os.environ)
        for k, v in _dict(args.get("env")).items():
            if os.name == "nt":  # names compare without case: Path and PATH are one variable
                for old in [e for e in env if e.casefold() == str(k).casefold()]:
                    del env[old]
            if v is None:
                env.pop(k, None)
            else:
                env[k] = str(v)
        procs.kill_with_bridge()
        endpoint: asyncio.Future[tuple[str, int, str]] = asyncio.get_running_loop().create_future()
        self._endpoint = endpoint
        try:
            self.process = await procs.spawn(argv, args.get("cwd") or None, env)
        except OSError as e:
            raise DapFailure(f"cannot start {argv[0]}: {e.strerror or e}") from None
        self.event("process", {"name": str(program), "systemProcessId": self.process.pid})
        watcher = self.spawn(self._watch_process(self.process))
        if self._no_debug:
            return {}
        # the inspector's address, or the end of Node (a version that has no such option, an
        # error in the command line) whichever comes first
        await asyncio.wait(
            {endpoint, watcher}, timeout=CONNECT_TIMEOUT_S, return_when=asyncio.FIRST_COMPLETED
        )
        if not endpoint.done() or endpoint.exception() is not None:
            await procs.kill_tree(self.process)
            if endpoint.done():
                raise endpoint.exception()  # type: ignore[misc]
            lines = self._stderr_tail.strip().splitlines()
            if lines:
                raise DapFailure(f"Node ended before the debugger could connect: {lines[-1][:200]}")
            raise DapFailure("Node did not open its inspector (is it Node.js 18 or newer?)")
        host, port, path = endpoint.result()
        await self._connect(host, port, path)
        return {}

    def after_launch(self) -> None:
        self.event("initialized")

    async def on_attach(self, args: dict[str, Any]) -> dict[str, Any]:
        self.args = args
        self._attached = True
        self._expect = ""
        host = str(args.get("address") or args.get("host") or "127.0.0.1")
        try:
            address = ws.check_loopback(host)
            port = inspector.valid_port(args.get("port", inspector.DEFAULT_PORT))
            parsed = None
            if args.get("websocketAddress"):
                parsed = inspector.parse_listening(
                    "Debugger listening on " + str(args["websocketAddress"])
                )
                if parsed is None:
                    raise ValueError(
                        '"websocketAddress" must look like ws://127.0.0.1:9229/<id> (loopback only)'
                    )
        except ValueError as e:
            raise DapFailure(str(e)) from None
        if parsed is not None:
            address, port, path = ws.check_loopback(parsed[0]), parsed[1], parsed[2]
        else:
            try:
                path = await inspector.find_target(address, port)
            except (OSError, ValueError, TimeoutError) as e:
                why = str(e) or type(e).__name__
                raise DapFailure(
                    f"no Node inspector at {address}:{port} ({why}): start the program "
                    f"with node --inspect={port}"
                ) from None
        await self._connect(address, port, path)
        return {}

    after_attach = after_launch

    async def on_configurationDone(self, args: dict[str, Any]) -> dict[str, Any]:
        self._running = True
        if self.ws is not None:  # also attached: the target may wait (--inspect-brk)
            await self.cdp("Runtime.runIfWaitingForDebugger")
        return {}

    async def _pump(self, stream: asyncio.StreamReader | None, category: str) -> None:
        decoder = codecs.getincrementaldecoder("utf-8")("replace")
        pending = ""
        try:
            while stream is not None:
                try:
                    # an unfinished stderr line is shown after a short wait
                    data = await asyncio.wait_for(
                        stream.read(8192), PARTIAL_LINE_S if pending else None
                    )
                except TimeoutError:
                    self.output(pending, category)
                    pending = ""
                    continue
                if not data:
                    break
                text = pending + decoder.decode(data)
                pending = ""
                if category == "stderr":
                    cut = text.rfind("\n") + 1
                    complete, pending = text[:cut], text[cut:]
                    found = inspector.parse_listening(complete)
                    if self._endpoint is not None and not self._endpoint.done():
                        if found:
                            self._endpoint.set_result(found)
                        elif failed := _INSPECTOR_FAILED.search(complete):  # a busy port …
                            self._endpoint.set_exception(
                                DapFailure(
                                    f"Node could not start the inspector: {failed.group(1)[:200]}"
                                )
                            )
                    text = _INSPECTOR_NOISE.sub("", complete)
                    self._stderr_tail = (self._stderr_tail + text)[-2000:]
                    if len(pending) > 65536:  # a line that never ends is passed on
                        text, pending = text + pending, ""
                self.output(text, category)
        finally:
            self.output(pending, category)

    async def _watch_process(self, process: asyncio.subprocess.Process) -> None:
        pumps = [
            asyncio.ensure_future(self._pump(process.stdout, "stdout")),
            asyncio.ensure_future(self._pump(process.stderr, "stderr")),
        ]
        code = await process.wait()
        # a grandchild that keeps the pipes open (a daemon the program started) must not hold
        # up the end of the session: what is still readable is shown, then the pumps stop
        await asyncio.wait(pumps, timeout=PUMP_GRACE_S)
        for pump in pumps:
            pump.cancel()
        await asyncio.gather(*pumps, return_exceptions=True)
        self.event("exited", {"exitCode": code})
        self._terminate()

    def _terminate(self) -> None:
        if not self._terminated:
            self._terminated = True
            self.event("terminated")

    async def _stop_debuggee(self) -> None:
        self._end_evaluations("ended by Stop")
        sock, self.ws = self.ws, None
        if sock is not None:
            await sock.close()  # an attached program runs on without the debugger
        if self.process is not None and self.process.returncode is None:
            await procs.kill_tree(self.process)  # Node and what it started

    async def on_terminate(self, args: dict[str, Any]) -> dict[str, Any]:
        await self._stop_debuggee()
        if self.process is None:
            self._terminate()
        return {}

    async def on_disconnect(self, args: dict[str, Any]) -> dict[str, Any]:
        await self._stop_debuggee()
        return {}

    def after_disconnect(self) -> None:
        self.finish()

    async def close(self) -> None:
        await self._stop_debuggee()

    # -- events from Node ---------------------------------------------------------------
    def cdp_Debugger_scriptParsed(self, p: dict[str, Any]) -> None:
        url = str(p.get("url") or "")[:MAX_URL]
        if len(self.scripts) < MAX_SCRIPTS and self._script_chars + len(url) <= MAX_URL_TOTAL:
            self._script_chars += len(url)
            self.scripts[str(p.get("scriptId"))] = url

    def cdp_Debugger_breakpointResolved(self, p: dict[str, Any]) -> None:
        dap_id = self.dap_ids.get(str(p.get("breakpointId")))
        if dap_id is not None:
            line = _int(_dict(p.get("location")).get("lineNumber")) + 1
            self.event(
                "breakpoint",
                {"reason": "changed", "breakpoint": {"id": dap_id, "verified": True, "line": line}},
            )

    def _in_preload(self, p: dict[str, Any]) -> bool:
        frames = p.get("callFrames")
        if not isinstance(frames, list) or not frames or not isinstance(frames[0], dict):
            return False
        script = str((frames[0].get("location") or {}).get("scriptId", ""))
        return self.scripts.get(script, "").endswith(PRELOAD)

    def _on_node_file(self, p: dict[str, Any]) -> bool:
        """Did the pause land in one of Node's own files (``node:internal/…``)?"""
        frames = p.get("callFrames")
        if not isinstance(frames, list) or not frames:
            return False
        script = str(_dict(_dict(frames[0]).get("location")).get("scriptId", ""))
        return self.scripts.get(script, "").startswith("node:")

    def cdp_Debugger_paused(self, p: dict[str, Any]) -> None:
        expect, self._expect = self._expect, ""
        reason = str(p.get("reason") or "")
        raw_hits = p.get("hitBreakpoints")
        hit_ids = [
            self.dap_ids[b]
            for b in (raw_hits if isinstance(raw_hits, list) else [])
            if isinstance(b, str) and b in self.dap_ids
        ]
        if expect == "entry" and not hit_ids:
            if not self.args.get("stopOnEntry"):
                self.spawn(self._quiet(self.cdp("Debugger.resume")))  # the --inspect-brk stop
                return
            if self._in_preload(p) and self._entry_steps < MAX_ENTRY_STEPS:
                # --inspect-brk stops in our --require file: on to the program's first line
                # (Node's own files are black-boxed, a step leaves them)
                self._entry_steps += 1
                self._expect = "entry"
                self.spawn(self._quiet(self.cdp("Debugger.stepOver")))
                return
        elif expect == "entry":
            expect = ""  # a breakpoint on the first line: the stop at the start is its hit
        if expect == "step" and self._on_node_file(p) and self._internal_steps < MAX_INTERNAL_STEPS:
            # a step at the end of an async function lands in Node's own code: on out of it
            self._internal_steps += 1
            self._expect = "step"
            self.spawn(self._quiet(self.cdp("Debugger.stepOut")))
            return
        self._internal_steps = 0
        if hit_ids and reason not in ("exception", "promiseRejection"):
            counts = []
            for i in hit_ids:
                self.hit_counts[i] = self.hit_counts.get(i, 0) + 1
                counts.append(hit_matches(self.hit_conditions.get(i, ""), self.hit_counts[i]))
            if not any(counts):  # the hit count says "not yet"
                if expect:  # a step or a pause that happened to end here
                    hit_ids = []
                else:
                    self.spawn(self._quiet(self.cdp("Debugger.resume")))
                    return
            else:
                hit_ids = [i for i, ok in zip(hit_ids, counts, strict=True) if ok]
        self.frames = list(p.get("callFrames") or [])
        self._refs.clear()
        self.exception = None
        body: dict[str, Any] = {"threadId": THREAD_ID, "allThreadsStopped": True}
        if reason in ("exception", "promiseRejection"):
            raw = p.get("data")
            data: dict[str, Any] = raw if isinstance(raw, dict) else {}
            self.exception = data
            body["reason"] = "exception"
            body["text"] = str(data.get("className") or "exception")
            body["description"] = str(data.get("description") or "").split("\n", 1)[0]
        elif hit_ids:
            body["reason"] = "breakpoint"
            body["hitBreakpointIds"] = hit_ids
        elif expect:
            body["reason"] = expect
        else:
            body["reason"] = "breakpoint"  # a ``debugger`` statement
        self.event("stopped", body)

    def cdp_Debugger_resumed(self, p: dict[str, Any]) -> None:
        self.frames = []
        self._refs.clear()
        self.event("continued", {"threadId": THREAD_ID, "allThreadsContinued": True})

    def cdp_Runtime_consoleAPICalled(self, p: dict[str, Any]) -> None:
        if self.process is not None:
            return  # a launched program's console is its stdout / stderr, already shown
        text = " ".join(
            str(a["value"]) if a.get("type") == "string" else describe(a)
            for a in p.get("args") or []
            if isinstance(a, dict)
        )
        kind = "stderr" if p.get("type") in ("error", "warning", "assert", "trace") else "stdout"
        self.output(text + "\n", kind)

    def cdp_Runtime_executionContextCreated(self, p: dict[str, Any]) -> None:
        context = _dict(p.get("context"))
        aux = _dict(context.get("auxData"))
        if self._main_context is None and aux.get("isDefault", True) is not False:
            self._main_context = _int(context.get("id"), -1)

    def cdp_Runtime_executionContextDestroyed(self, p: dict[str, Any]) -> None:
        # only the main context counts (a ``vm`` context that ends is not the program): then
        # the program is over, and Node waits for the debugger to leave before it exits
        if _int(p.get("executionContextId"), -2) != self._main_context:
            return
        if self.ws is not None:
            self.spawn(self._quiet(self.ws.close()))

    async def _quiet(self, coro: Any) -> None:
        with contextlib.suppress(CdpError, DapFailure, ws.WebSocketError):
            await coro

    # -- breakpoints --------------------------------------------------------------------
    async def on_setBreakpoints(self, args: dict[str, Any]) -> dict[str, Any]:
        path = str((args.get("source") or {}).get("path") or "")
        wanted = args.get("breakpoints") or []
        if self._no_debug or self.ws is None:
            return {
                "breakpoints": [{"verified": False, "message": "not debugging"} for _ in wanted]
            }
        for old in self.breakpoints.pop(path, []):
            self.dap_ids.pop(old, None)
            with contextlib.suppress(CdpError):
                await self.cdp("Debugger.removeBreakpoint", breakpointId=old)
        out: list[dict[str, Any]] = []
        ids = self.breakpoints.setdefault(path, [])
        for bp in wanted:
            self._ids += 1
            line = _int(bp.get("line"), 1)
            condition = str(bp.get("condition") or "")
            hit = str(bp.get("hitCondition") or "")
            if hit and not HIT.match(hit):
                out.append(
                    {
                        "id": self._ids,
                        "verified": False,
                        "message": f'hit count {hit!r}: use a number, ">= N", "== N" or "% N"',
                    }
                )
                continue
            if condition:  # on its own line: a condition ending in // must not eat the bracket
                condition = f"({condition}\n)"
            if bp.get("logMessage"):
                logged = log_expression(str(bp["logMessage"]))
                condition = f"{condition} && {logged}" if condition else logged
            try:
                resp = await self.cdp(
                    "Debugger.setBreakpointByUrl",
                    lineNumber=line - 1,
                    urlRegex=url_pattern(path),
                    columnNumber=max(0, _int(bp.get("column"), 1) - 1),
                    condition=condition,
                )
            except CdpError as e:
                out.append({"id": self._ids, "verified": False, "message": str(e)})
                continue
            cdp_id = str(resp.get("breakpointId"))
            ids.append(cdp_id)
            self.dap_ids[cdp_id] = self._ids
            if hit:
                self.hit_conditions[self._ids] = hit
            locations = resp.get("locations")
            locations = locations if isinstance(locations, list) else []
            if locations:
                line = _int(_dict(locations[0]).get("lineNumber"), line - 1) + 1
            # a file Node has not loaded yet is bound when it is (breakpointResolved)
            out.append(
                {"id": self._ids, "verified": bool(locations) or not self._running, "line": line}
            )
        return {"breakpoints": out}

    async def on_setExceptionBreakpoints(self, args: dict[str, Any]) -> dict[str, Any]:
        filters = args.get("filters") or []
        state = "all" if "all" in filters else "uncaught" if "uncaught" in filters else "none"
        if self.ws is not None:
            await self.cdp("Debugger.setPauseOnExceptions", state=state)
        return {}

    # -- running ------------------------------------------------------------------------
    async def _go(self, method: str, expect: str) -> dict[str, Any]:
        if self.ws is None:
            raise DapFailure("not connected to Node")
        self._expect = expect
        self._internal_steps = 0
        # not awaited: Node's "resumed" / "paused" events can come before its answer, and
        # the editor must have this request's response before the events it leads to
        self.spawn(self._quiet(self.cdp(method)))
        return {"allThreadsContinued": True}

    async def on_continue(self, args: dict[str, Any]) -> dict[str, Any]:
        return await self._go("Debugger.resume", "")

    async def on_next(self, args: dict[str, Any]) -> dict[str, Any]:
        return await self._go("Debugger.stepOver", "step")

    async def on_stepIn(self, args: dict[str, Any]) -> dict[str, Any]:
        return await self._go("Debugger.stepInto", "step")

    async def on_stepOut(self, args: dict[str, Any]) -> dict[str, Any]:
        return await self._go("Debugger.stepOut", "step")

    async def on_pause(self, args: dict[str, Any]) -> dict[str, Any]:
        if self._evaluations:
            # an expression that does not end: stop it, so that the pause can happen
            self._end_evaluations("ended by Pause")
            self.spawn(self._quiet(self.cdp("Runtime.terminateExecution")))
        return await self._go("Debugger.pause", "pause")

    def _end_evaluations(self, why: str) -> None:
        for fut in list(self._evaluations):
            if not fut.done():
                fut.set_exception(DapFailure(f"the evaluation was {why}"))
        self._evaluations.clear()

    # -- inspection ---------------------------------------------------------------------
    async def on_threads(self, args: dict[str, Any]) -> dict[str, Any]:
        return {"threads": [{"id": THREAD_ID, "name": "Node"}]}

    def _source(self, frame: dict[str, Any]) -> dict[str, Any]:
        script = str((frame.get("location") or {}).get("scriptId", ""))
        url = str(frame.get("url") or self.scripts.get(script, ""))
        path = url_to_path(url)
        if path is not None:
            return {"name": os.path.basename(path), "path": path}
        out: dict[str, Any] = {"name": url or f"VM{script}", "presentationHint": "deemphasize"}
        if script.isdigit():
            out["sourceReference"] = int(script)
        return out

    async def on_stackTrace(self, args: dict[str, Any]) -> dict[str, Any]:
        frames = [
            {
                "id": i + 1,
                "name": f.get("functionName") or "(anonymous)",
                "line": _int(_dict(f.get("location")).get("lineNumber")) + 1,
                "column": _int(_dict(f.get("location")).get("columnNumber")) + 1,
                "source": self._source(f),
            }
            for i, f in enumerate(self.frames)
            if isinstance(f, dict)
        ]
        start = int(args.get("startFrame") or 0)
        levels = int(args.get("levels") or 0)
        page = frames[start : start + levels] if levels else frames[start:]
        return {"stackFrames": page, "totalFrames": len(frames)}

    async def on_source(self, args: dict[str, Any]) -> dict[str, Any]:
        ref = args.get("sourceReference") or (args.get("source") or {}).get("sourceReference")
        try:
            resp = await self.cdp("Debugger.getScriptSource", scriptId=str(ref))
        except CdpError as e:
            raise DapFailure(str(e)) from None
        return {"content": resp.get("scriptSource", ""), "mimeType": "text/javascript"}

    def _frame(self, frame_id: object) -> dict[str, Any]:
        if not isinstance(frame_id, int) or not 1 <= frame_id <= len(self.frames):
            raise DapFailure("no longer available: the program has moved on")
        return self.frames[frame_id - 1]

    def _ref(self, object_id: str, this: dict[str, Any] | None = None) -> int:
        self._ids += 1
        self._refs[self._ids] = (object_id, this)
        return self._ids

    async def on_scopes(self, args: dict[str, Any]) -> dict[str, Any]:
        frame = self._frame(args.get("frameId"))
        scopes: list[dict[str, Any]] = []
        for scope in frame.get("scopeChain") or []:
            kind = str(scope.get("type"))
            object_id = (scope.get("object") or {}).get("objectId")
            if not object_id:
                continue
            this = frame.get("this") if kind == "local" else None
            label = _SCOPE_NAMES.get(kind, kind)
            entry: dict[str, Any] = {
                "name": f"{label}: {scope['name']}" if scope.get("name") else label,
                "variablesReference": self._ref(object_id, this),
                "expensive": kind == "global",
            }
            if kind == "local":
                entry["presentationHint"] = "locals"
            scopes.append(entry)
        return {"scopes": scopes}

    def _variable(self, name: str, obj: dict[str, Any]) -> dict[str, Any]:
        object_id = obj.get("objectId")
        expandable = bool(object_id) and obj.get("type") in ("object", "function")
        return {
            "name": name,
            "value": describe(obj),
            "type": type_of(obj),
            "variablesReference": self._ref(str(object_id)) if expandable else 0,
        }

    async def on_variables(self, args: dict[str, Any]) -> dict[str, Any]:
        ref = self._refs.get(args.get("variablesReference", 0))
        if ref is None:
            raise DapFailure("no longer available: the program has moved on")
        object_id, this = ref
        try:
            resp = await self.cdp(
                "Runtime.getProperties",
                objectId=object_id,
                ownProperties=True,
                generatePreview=True,
            )
        except CdpError as e:
            raise DapFailure(str(e)) from None
        out: list[dict[str, Any]] = []
        if this and this.get("type") != "undefined":
            out.append(self._variable("this", this))
        props = [p for p in resp.get("result") or [] if isinstance(p, dict)]
        for prop in props[:MAX_VARIABLES]:
            if "value" in prop:
                out.append(self._variable(str(prop.get("name")), prop["value"]))
            elif "get" in prop:
                out.append(
                    {"name": str(prop.get("name")), "value": "(getter)", "variablesReference": 0}
                )
        if len(props) > MAX_VARIABLES:
            out.append(
                {
                    "name": "…",
                    "value": f"{len(props) - MAX_VARIABLES} more not shown",
                    "variablesReference": 0,
                }
            )
        for prop in resp.get("internalProperties") or []:
            if prop.get("name") == "[[Prototype]]" and "value" in prop and this is None:
                out.append(self._variable("[[Prototype]]", prop["value"]))
        return {"variables": out}

    async def on_evaluate(self, args: dict[str, Any]) -> dict[str, Any]:
        expression = str(args.get("expression") or "")
        hover = args.get("context") == "hover"
        common: dict[str, Any] = {
            "expression": expression,
            "generatePreview": True,
            "silent": True,
            "throwOnSideEffect": hover,  # a hover never runs code that changes something
        }
        waiter: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        self._evaluations.add(waiter)
        try:
            if args.get("frameId") is not None:
                frame = self._frame(args.get("frameId"))
                call = self.cdp(
                    "Debugger.evaluateOnCallFrame",
                    EVALUATE_TIMEOUT_S,
                    callFrameId=frame["callFrameId"],
                    **common,
                )
            else:
                call = self.cdp(
                    "Runtime.evaluate", EVALUATE_TIMEOUT_S, **common, replMode=not hover
                )
            task = asyncio.ensure_future(call)
            try:
                await asyncio.wait({task, waiter}, return_when=asyncio.FIRST_COMPLETED)
            finally:
                if not task.done():
                    task.cancel()
            if waiter.done() and waiter.exception() is not None:
                raise waiter.exception()  # type: ignore[misc]
            resp = task.result()
        except CdpError as e:
            raise DapFailure(str(e)) from None
        finally:
            self._evaluations.discard(waiter)
            if not waiter.done():
                waiter.cancel()
        details = resp.get("exceptionDetails")
        if details:
            exc = details.get("exception") or {}
            text = str(exc.get("description") or details.get("text") or "error")
            raise DapFailure(text.split("\n", 1)[0])
        var = self._variable("", resp.get("result") or {})
        return {
            "result": var["value"],
            "type": var["type"],
            "variablesReference": var["variablesReference"],
        }

    async def on_exceptionInfo(self, args: dict[str, Any]) -> dict[str, Any]:
        if self.exception is None:
            raise DapFailure("not stopped on an exception")
        text = str(self.exception.get("description") or describe(self.exception))
        return {
            "exceptionId": str(self.exception.get("className") or "exception"),
            "description": text.split("\n", 1)[0],
            "breakMode": "unhandled" if self.exception.get("uncaught") else "always",
            "details": {"stackTrace": text},
        }


def run() -> None:
    main(NodeBridge)
