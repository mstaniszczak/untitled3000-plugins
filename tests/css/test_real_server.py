"""The real CSS server (``vscode-css-language-server``) fed by the pack's hook. Switched on by
the environment variable ``CSS_SERVER_DIR`` (the folder that has the program, e.g.
``<dir>/node_modules/.bin`` after ``npm install --prefix <dir> vscode-langservers-extracted``);
without it these tests skip. Nothing is installed for you.

The server is started through the editor's own program lookup (so npm's ``.cmd`` shim on
Windows, in a folder with a space), asked for its settings the way the editor answers them
(``workspace/configuration`` by section) and talks over stdio."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
from pathlib import Path
from typing import Any

import pytest
from untitled3000 import api
from untitled3000.core.pack_hooks import check_server_launch
from untitled3000.services import process
from untitled3000.services.lsp.servers import resolve_command

from css import hooks

SERVER_DIR = os.environ.get("CSS_SERVER_DIR", "")
pytestmark = pytest.mark.skipif(
    not SERVER_DIR or shutil.which("node") is None,
    reason="set CSS_SERVER_DIR to the folder with vscode-css-language-server (and have node)",
)

SCSS = "$gap: 4px;\n.card {\n  colour: red;\n  margin: $gap;\n  @include nothing;\n}\n"
DEFAULTS = {
    "validate": True,
    "provide_formatter": True,
    "lint.unknown_properties": "warning",
    "lint.unknown_at_rules": "warning",
    "lint.empty_rules": "warning",
    "lint.duplicate_properties": "ignore",
    "lint.vendor_prefix": "warning",
    "lint.important": "ignore",
    "lint.id_selector": "ignore",
    "lint.zero_units": "ignore",
}


def _frame(payload: dict) -> bytes:
    body = json.dumps(payload).encode()
    return b"Content-Length: %d\r\n\r\n%s" % (len(body), body)


async def _read(stream: asyncio.StreamReader) -> dict:
    length = 0
    while True:
        line = (await stream.readline()).strip()
        if not line:
            if length:
                break
            continue
        if line.lower().startswith(b"content-length:"):
            length = int(line.split(b":", 1)[1])
    return json.loads(await stream.readexactly(length))


class Client:
    def __init__(self, proc: Any, tree: dict) -> None:
        self.proc, self.tree = proc, tree
        self.notifications: list[dict] = []
        self.waiting: dict[int, asyncio.Future[dict]] = {}
        self.next_id = 1
        self.task = asyncio.create_task(self._pump())

    async def _pump(self) -> None:
        try:
            while True:
                m = await _read(self.proc.stdout)
                if "method" in m and "id" in m:  # a request of the server
                    result: Any = None
                    if m["method"] == "workspace/configuration":
                        result = [self.tree.get(i.get("section")) for i in m["params"]["items"]]
                    self.send({"jsonrpc": "2.0", "id": m["id"], "result": result})
                elif "method" in m:
                    self.notifications.append(m)
                elif m.get("id") in self.waiting:
                    self.waiting.pop(m["id"]).set_result(m)
        except (EOFError, asyncio.IncompleteReadError):
            pass

    def send(self, payload: dict) -> None:
        self.proc.stdin.write(_frame(payload))

    def notify(self, method: str, params: dict) -> None:
        self.send({"jsonrpc": "2.0", "method": method, "params": params})

    async def request(self, method: str, params: dict) -> dict:
        self.next_id += 1
        fut: asyncio.Future[dict] = asyncio.get_running_loop().create_future()
        self.waiting[self.next_id] = fut
        self.send({"jsonrpc": "2.0", "id": self.next_id, "method": method, "params": params})
        await self.proc.stdin.drain()
        return await asyncio.wait_for(fut, 60)

    async def diagnostics(self, uri: str) -> list[dict]:
        for _ in range(600):
            for n in reversed(self.notifications):
                if n["method"] == "textDocument/publishDiagnostics" and n["params"]["uri"] == uri:
                    return n["params"]["diagnostics"]
            await asyncio.sleep(0.1)
        raise AssertionError("no diagnostics")


def _launch(root: Path, pack: dict) -> Any:
    start = api.ServerStart(
        server="css",
        plugin="css",
        command=("vscode-css-language-server", "--stdio"),
        settings={},
        initialization_options=None,
        env={},
        root=root,
        single_file=False,
        trusted=False,
        pack_settings={**DEFAULTS, **pack},
        plugin_dir=Path(__file__).resolve().parents[2] / "css",
        os="windows" if os.name == "nt" else "linux",
    )
    return check_server_launch(hooks.css_start(start), start)


async def _session(root: Path, pack: dict, language: str = "scss", text: str = SCSS):
    launch = _launch(root, pack)
    argv = resolve_command(list(launch.command), root, search_path=SERVER_DIR, trusted=False)
    assert argv is not None, f"{launch.command[0]} is not in {SERVER_DIR}"
    proc = await process.spawn(argv, cwd=root, env=dict(os.environ), stdin=True)
    client = Client(proc, launch.settings)
    answer = await client.request(
        "initialize",
        {
            "processId": os.getpid(),
            "rootUri": root.as_uri(),
            "workspaceFolders": [{"uri": root.as_uri(), "name": root.name}],
            "initializationOptions": launch.initialization_options,
            "capabilities": {"workspace": {"configuration": True}},
        },
    )
    client.notify("initialized", {})
    client.notify("workspace/didChangeConfiguration", {"settings": launch.settings})
    uri = (root / f"a.{language}").as_uri()
    client.notify(
        "textDocument/didOpen",
        {"textDocument": {"uri": uri, "languageId": language, "version": 1, "text": text}},
    )
    return proc, client, answer["result"]["capabilities"], uri


async def _close(proc: Any, client: Client) -> None:
    try:
        client.send({"jsonrpc": "2.0", "id": 999, "method": "shutdown"})
        client.send({"jsonrpc": "2.0", "method": "exit"})
        await proc.stdin.drain()
    except OSError:
        pass
    client.task.cancel()
    await process.kill_tree(proc)


def _run(coro_fn, tmp_path: Path):
    root = tmp_path / "Mój projekt"
    root.mkdir()
    asyncio.run(coro_fn(root))


def test_the_server_reports_problems_with_the_packs_severity(tmp_path: Path) -> None:
    async def go(root: Path) -> None:
        for level, severity in (("error", 1), ("warning", 2)):
            proc, client, _caps, uri = await _session(root, {"lint.unknown_properties": level})
            try:
                found = await client.diagnostics(uri)
                unknown = [d for d in found if "colour" in d["message"]]
                assert unknown and unknown[0]["severity"] == severity, found
            finally:
                await _close(proc, client)

    _run(go, tmp_path)


def test_ignored_rules_and_validate_false_give_no_problems(tmp_path: Path) -> None:
    async def go(root: Path) -> None:
        for pack in ({"lint.unknown_properties": "ignore"}, {"validate": False}):
            proc, client, _caps, uri = await _session(root, pack)
            try:
                found = await client.diagnostics(uri)
                assert not [d for d in found if "colour" in d["message"]], found
            finally:
                await _close(proc, client)

    _run(go, tmp_path)


def test_the_formatter_follows_the_pack_setting(tmp_path: Path) -> None:
    async def go(root: Path) -> None:
        for on in (True, False):
            proc, client, caps, _uri = await _session(root, {"provide_formatter": on})
            try:
                assert bool(caps.get("documentFormattingProvider")) is on
            finally:
                await _close(proc, client)

    _run(go, tmp_path)


@pytest.mark.parametrize("language", ["css", "scss", "less"])
def test_symbols_and_hover_work_for_every_language(tmp_path: Path, language: str) -> None:
    text = {
        "css": ".card { color: red; }\n",
        "scss": "$gap: 4px;\n.card { margin: $gap; }\n",
        "less": "@gap: 4px;\n.card { margin: @gap; }\n",
    }[language]

    async def go(root: Path) -> None:
        proc, client, _caps, uri = await _session(root, {}, language, text)
        try:
            await client.diagnostics(uri)
            symbols = await client.request(
                "textDocument/documentSymbol", {"textDocument": {"uri": uri}}
            )
            assert any(s["name"] == ".card" for s in symbols["result"])
            hover = await client.request(
                "textDocument/hover",
                {"textDocument": {"uri": uri}, "position": {"line": 0, "character": 10}}
                if language == "css"
                else {"textDocument": {"uri": uri}, "position": {"line": 1, "character": 10}},
            )
            assert "error" not in hover
        finally:
            await _close(proc, client)

    _run(go, tmp_path)


def test_the_server_finds_the_definition_of_a_variable(tmp_path: Path) -> None:
    async def go(root: Path) -> None:
        proc, client, _caps, uri = await _session(root, {})
        try:
            await client.diagnostics(uri)
            line = SCSS.split("\n").index("  margin: $gap;")
            answer = await client.request(
                "textDocument/definition",
                {"textDocument": {"uri": uri}, "position": {"line": line, "character": 11}},
            )
            result = answer["result"]
            first = result[0] if isinstance(result, list) else result  # one Location or a list
            assert first and first["range"]["start"]["line"] == 0, answer
        finally:
            await _close(proc, client)

    _run(go, tmp_path)
