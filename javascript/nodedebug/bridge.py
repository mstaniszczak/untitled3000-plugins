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


def _preload_args() -> list[str]:
    """``--require node_preload.js``: children of the program do not inherit the inspector
    flag (the file is next to this package)."""
    preload = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), PRELOAD)
    return ["--require", preload] if os.path.isfile(preload) else []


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

    # -- the inspector ------------------------------------------------------------------
    async def cdp(self, method: str, **params: Any) -> dict[str, Any]:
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
        return await fut

    async def _receive(self, sock: ws.WebSocket) -> None:
        try:
            while True:
                raw = await sock.recv()
                if raw is None:
                    break
                try:
                    msg = json.loads(raw)
                except ValueError:
                    continue
                if not isinstance(msg, dict):
                    continue
                if "id" in msg:
                    fut = self._pending.pop(msg["id"], None) if isinstance(msg["id"], int) else None
                    if fut is None or fut.done():
                        continue
                    error = msg.get("error")
                    if isinstance(error, dict):
                        fut.set_exception(CdpError(str(error.get("message", "error"))))
                    else:
                        fut.set_result(msg.get("result") or {})
                else:
                    handler = getattr(
                        self, "cdp_" + str(msg.get("method", "")).replace(".", "_"), None
                    )
                    if handler is not None:
                        params = msg.get("params")
                        handler(params if isinstance(params, dict) else {})
        except ws.WebSocketError as e:
            self.output(f"the inspector connection was dropped: {e}\n", "stderr")
        finally:
            for fut in self._pending.values():
                if not fut.done():
                    fut.set_exception(DapFailure("Node has ended"))
            self._pending.clear()
            self.ws = None
            if self.process is None:  # attached: the connection was the session
                self._terminate()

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
                await self.cdp(
                    "Debugger.setBlackboxPatterns", patterns=["^node:", "node_preload\\.js$"]
                )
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
        for k, v in (args.get("env") or {}).items():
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
        if self.ws is not None and not self._attached:
            await self.cdp("Runtime.runIfWaitingForDebugger")
        return {}

    async def _pump(self, stream: asyncio.StreamReader | None, category: str) -> None:
        decoder = codecs.getincrementaldecoder("utf-8")("replace")
        pending = ""
        while stream is not None:
            data = await stream.read(8192)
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
                # an unfinished line is held back: it may be one of the inspector's
                text = _INSPECTOR_NOISE.sub("", complete)
                self._stderr_tail = (self._stderr_tail + text)[-2000:]
                if len(pending) > 65536:  # a line that never ends is passed on
                    text, pending = text + pending, ""
            self.output(text, category)
        self.output(pending, category)

    async def _watch_process(self, process: asyncio.subprocess.Process) -> None:
        await asyncio.gather(
            self._pump(process.stdout, "stdout"), self._pump(process.stderr, "stderr")
        )
        code = await process.wait()
        self.event("exited", {"exitCode": code})
        self._terminate()

    def _terminate(self) -> None:
        if not self._terminated:
            self._terminated = True
            self.event("terminated")

    async def _stop_debuggee(self) -> None:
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
        if len(self.scripts) < MAX_SCRIPTS:
            self.scripts[str(p.get("scriptId"))] = str(p.get("url") or "")

    def cdp_Debugger_breakpointResolved(self, p: dict[str, Any]) -> None:
        dap_id = self.dap_ids.get(str(p.get("breakpointId")))
        if dap_id is not None:
            line = int((p.get("location") or {}).get("lineNumber", 0)) + 1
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

    def cdp_Debugger_paused(self, p: dict[str, Any]) -> None:
        expect, self._expect = self._expect, ""
        if expect == "entry":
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
        reason = str(p.get("reason") or "")
        raw_hits = p.get("hitBreakpoints")
        hit_ids = [
            self.dap_ids[b]
            for b in (raw_hits if isinstance(raw_hits, list) else [])
            if b in self.dap_ids
        ]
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

    def cdp_Runtime_executionContextDestroyed(self, p: dict[str, Any]) -> None:
        # the program is over; Node waits for the debugger to leave before it exits
        if self.ws is not None and self.process is not None:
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
            line = int(bp.get("line", 1))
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
            if bp.get("logMessage"):
                log = log_expression(str(bp["logMessage"]))
                condition = f"({condition}) && {log}" if condition else log
            try:
                resp = await self.cdp(
                    "Debugger.setBreakpointByUrl",
                    lineNumber=line - 1,
                    urlRegex=url_pattern(path),
                    columnNumber=max(0, int(bp.get("column") or 1) - 1),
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
            locations = resp.get("locations") or []
            if locations:
                line = int(locations[0].get("lineNumber", line - 1)) + 1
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
        return await self._go("Debugger.pause", "pause")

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
                "line": int((f.get("location") or {}).get("lineNumber", 0)) + 1,
                "column": int((f.get("location") or {}).get("columnNumber", 0)) + 1,
                "source": self._source(f),
            }
            for i, f in enumerate(self.frames)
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
        try:
            if args.get("frameId") is not None:
                frame = self._frame(args.get("frameId"))
                resp = await self.cdp(
                    "Debugger.evaluateOnCallFrame", callFrameId=frame["callFrameId"], **common
                )
            else:
                resp = await self.cdp("Runtime.evaluate", **common, replMode=not hover)
        except CdpError as e:
            raise DapFailure(str(e)) from None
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
