"""The pack's servers against the real programs, when they are installed (each case skips
without its program; nothing is installed for you): ``intelephense`` and ``twiggy`` run on
``node``, ``phpactor`` on ``php``. Each starts through the editor's own program lookup (so
npm's ``.cmd`` shims on Windows), answers ``initialize`` over stdio and exits on ``shutdown``.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
from importlib.metadata import version
from pathlib import Path
from typing import Any

import pytest
from untitled3000 import api
from untitled3000.core.language_packs import ToolPaths, substitute_tool
from untitled3000.core.plugin_manifest import validate_plugin_dir
from untitled3000.services import process
from untitled3000.services.lsp.servers import resolve_command

FOLDER = Path(__file__).resolve().parents[2] / "php"


def _frame(payload: dict) -> bytes:
    body = json.dumps(payload).encode()
    return b"Content-Length: %d\r\n\r\n%s" % (len(body), body)


async def _read_message(stream: asyncio.StreamReader) -> dict:
    length = 0
    while True:
        line = await stream.readline()
        if not line:
            raise EOFError("the server closed its output")
        line = line.strip()
        if not line:
            break
        if line.lower().startswith(b"content-length:"):
            length = int(line.split(b":", 1)[1])
    return json.loads(await stream.readexactly(length))


async def _handshake(argv: list[str], root: Path) -> dict:
    proc = await process.spawn(argv, cwd=root, env=dict(os.environ), stdin=True)
    assert proc.stdin is not None and proc.stdout is not None
    try:
        proc.stdin.write(
            _frame(
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {
                        "processId": os.getpid(),
                        "rootUri": root.as_uri(),
                        "workspaceFolders": [{"uri": root.as_uri(), "name": root.name}],
                        "capabilities": {},
                    },
                }
            )
        )
        await proc.stdin.drain()
        while True:  # skip notifications / requests the server sends first
            message = await asyncio.wait_for(_read_message(proc.stdout), 60)
            if message.get("id") == 1 and "method" not in message:
                return message
    finally:
        try:
            proc.stdin.write(_frame({"jsonrpc": "2.0", "id": 2, "method": "shutdown"}))
            proc.stdin.write(_frame({"jsonrpc": "2.0", "method": "exit"}))
            await proc.stdin.drain()
        except OSError:
            pass
        await process.kill_tree(proc)


def _real(name: str, tmp_path: Path, *needs: str) -> list[str]:
    for tool in needs:
        if shutil.which(tool) is None:
            pytest.skip(f"{tool} is not installed")
    m = validate_plugin_dir(FOLDER, editor_version=version("untitled3000"), expected_name="php")
    server = next(s for s in m.pack.servers if s.name == name)
    os_key = "windows" if os.name == "nt" else "linux"
    paths = ToolPaths(node="node", python="python", plugin_dir=str(FOLDER))
    argv = list(substitute_tool(server.command, os_key, paths))  # type: ignore[arg-type]
    found = resolve_command(argv, tmp_path, trusted=False)
    if found is None:
        pytest.skip(f"{argv[0]} is not installed")
    return found


@pytest.mark.parametrize(
    ("name", "needs"),
    [("intelephense", ("node",)), ("twiggy", ("node",)), ("phpactor", ("php",))],
)
def test_the_server_answers_initialize(name: str, needs: tuple[str, ...], tmp_path: Path) -> None:
    argv = _real(name, tmp_path, *needs)
    (tmp_path / "composer.json").write_text("{}", encoding="utf-8")
    answer = asyncio.run(_handshake(argv, tmp_path))
    assert "capabilities" in answer["result"], answer


FAKE_SERVER = r"""
let buf = Buffer.alloc(0);
const send = (m) => { const b = Buffer.from(JSON.stringify(m));
  process.stdout.write(`Content-Length: ${b.length}\r\n\r\n`); process.stdout.write(b); };
process.stdin.on('data', (d) => {
  buf = Buffer.concat([buf, d]);
  for (;;) {
    const i = buf.indexOf('\r\n\r\n'); if (i < 0) return;
    const n = Number(/Content-Length: (\d+)/i.exec(buf.slice(0, i).toString())[1]);
    if (buf.length < i + 4 + n) return;
    const m = JSON.parse(buf.slice(i + 4, i + 4 + n).toString()); buf = buf.slice(i + 4 + n);
    if (m.method === 'initialize') {
      send({jsonrpc: '2.0', method: 'window/logMessage', params: {type: 3, message: 'hi'}});
      send({jsonrpc: '2.0', id: m.id, result: {capabilities: {}}});
    }
    if (m.method === 'exit') process.exit(0);
  }
});
"""


def test_the_handshake_helper_works_with_a_fake_node_server(tmp_path: Path) -> None:
    """The helper above, against a tiny LSP server on ``node`` (skips without node): the
    real servers are only as good as this exchange."""
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    script = tmp_path / "fake ü server.js"
    script.write_text(FAKE_SERVER, encoding="utf-8")
    answer = asyncio.run(_handshake([node, str(script)], tmp_path))
    assert answer["result"] == {"capabilities": {}}


# == twiggy fed by the hook ======================================================================
FIXTURE = FOLDER.parent / "tests" / "php" / "fixture_symfony"


class Session:
    """A minimal LSP client: answers the server's own requests (registrations,
    configuration) and collects what it registered for."""

    def __init__(self, proc: Any) -> None:
        self.proc = proc
        self.next_id = 10
        self.waiting: dict[int, asyncio.Future[dict]] = {}
        self.registered: asyncio.Event = asyncio.Event()
        self.task = asyncio.create_task(self._read())

    async def _read(self) -> None:
        try:
            while True:
                message = await _read_message(self.proc.stdout)
                if "method" in message and "id" in message:  # a request of the server
                    if message["method"] == "client/registerCapability" and any(
                        r["method"] == "workspace/didChangeConfiguration"
                        for r in message["params"]["registrations"]
                    ):
                        self.registered.set()
                    self.send({"jsonrpc": "2.0", "id": message["id"], "result": None})
                elif "id" in message and message["id"] in self.waiting:
                    self.waiting.pop(message["id"]).set_result(message)
        except (EOFError, asyncio.IncompleteReadError):
            for fut in self.waiting.values():
                if not fut.done():
                    fut.set_exception(EOFError("the server ended"))

    def send(self, payload: dict) -> None:
        self.proc.stdin.write(_frame(payload))

    def notify(self, method: str, params: dict) -> None:
        self.send({"jsonrpc": "2.0", "method": method, "params": params})

    async def request(self, method: str, params: dict, timeout: float = 30) -> dict:
        self.next_id += 1
        fut: asyncio.Future[dict] = asyncio.get_running_loop().create_future()
        self.waiting[self.next_id] = fut
        self.send({"jsonrpc": "2.0", "id": self.next_id, "method": method, "params": params})
        await self.proc.stdin.drain()
        return await asyncio.wait_for(fut, timeout)


def _hook_settings(root: Path, php: str | None) -> dict:
    from php.hooks import twiggy_start

    start = api.ServerStart(
        server="twiggy",
        plugin="php",
        command=("twiggy-language-server", "--stdio"),
        settings={},
        initialization_options=None,
        env={},
        root=root,
        single_file=False,
        trusted=True,
        pack_settings={"twiggy.framework": "symfony", "twiggy.php_executable": php or ""},
        plugin_dir=FOLDER,
        os="windows" if os.name == "nt" else "linux",
    )
    out = twiggy_start(start)
    assert out is not None
    return {"settings": out.settings, "notes": out.notes}


async def _twiggy_completions(
    argv: list[str], root: Path, settings: dict, tries: int = 30
) -> list[str]:
    """twiggy after its registration: the hook's settings are sent as the editor 0.10.1 does,
    then the labels of the completion inside ``path('')`` are collected (it learns the
    routes from the console, which takes a moment)."""
    proc = await process.spawn(argv, cwd=root, env=dict(os.environ), stdin=True)
    session = Session(proc)
    template = root / "templates" / "blog" / "index.html.twig"
    text = template.read_text(encoding="utf-8")
    try:
        init = await session.request(
            "initialize",
            {
                "processId": os.getpid(),
                "rootUri": root.as_uri(),
                "workspaceFolders": [{"uri": root.as_uri(), "name": root.name}],
                "capabilities": {
                    "workspace": {"didChangeConfiguration": {"dynamicRegistration": True}}
                },
            },
        )
        assert "capabilities" in init["result"], init
        session.notify("initialized", {})
        await asyncio.wait_for(session.registered.wait(), 30)
        session.notify("workspace/didChangeConfiguration", {"settings": settings})
        uri = template.as_uri()
        session.notify(
            "textDocument/didOpen",
            {"textDocument": {"uri": uri, "languageId": "twig", "version": 1, "text": text}},
        )
        line = text.splitlines().index('{{ path("") }}')
        labels: list[str] = []
        for _ in range(tries):
            answer = await session.request(
                "textDocument/completion",
                {
                    "textDocument": {"uri": uri},
                    "position": {"line": line, "character": len('{{ path("')},
                },
            )
            result = answer.get("result") or {}
            items = result.get("items", result) if isinstance(result, dict) else result
            labels = [i["label"] for i in items]
            if any("blog_index" in x for x in labels):
                break
            await asyncio.sleep(1)
        return labels
    finally:
        session.task.cancel()
        await process.kill_tree(proc)


def _real_php() -> str:
    php = shutil.which("php")
    if php is None:
        pytest.skip("php is not installed")
    return php


def _copy_fixture(tmp_path: Path) -> Path:
    root = tmp_path / "Zażółć sklep"  # a space and non-ASCII, as a real project folder
    shutil.copytree(FIXTURE, root)
    return root


def test_the_console_probe_with_real_php(tmp_path: Path) -> None:
    from php import hooks

    php = _real_php()
    root = _copy_fixture(tmp_path)
    assert hooks.probe_console(php, root / "bin" / "console", root, os.environ) == ("ok", "")
    broken = tmp_path / "broken"
    (broken / "bin").mkdir(parents=True)
    (broken / "bin" / "console").write_text(
        '<?php echo "vendor missing"; exit(1);\n', encoding="utf-8"
    )
    status, message = hooks.probe_console(php, broken / "bin" / "console", broken, os.environ)
    assert status == "failed" and "vendor missing" in message


def test_twiggy_gets_route_completion_from_the_hooks_settings(tmp_path: Path) -> None:
    php = _real_php()
    argv = _real("twiggy", tmp_path, "node")
    root = _copy_fixture(tmp_path)
    hook = _hook_settings(root, php)
    assert hook["settings"]["twiggy"]["framework"] == "symfony", hook["notes"]
    labels = asyncio.run(_twiggy_completions(argv, root, hook["settings"]))
    assert any("blog_index" in x for x in labels) and any("blog_show" in x for x in labels), labels


def test_twiggy_survives_the_fallback_settings(tmp_path: Path) -> None:
    """No PHP for twiggy to run: the hook says ``ignore`` and twiggy keeps answering from
    the templates (it crashed on the incomplete settings before the hook completed them)."""
    argv = _real("twiggy", tmp_path, "node")
    root = _copy_fixture(tmp_path)
    hook = _hook_settings(root, str(tmp_path / "no php" / "php.exe"))
    assert hook["settings"]["twiggy"]["framework"] == "ignore" and hook["notes"]
    labels = asyncio.run(_twiggy_completions(argv, root, hook["settings"], 3))
    assert not any("blog_index" in x for x in labels)  # no routes, and no crash
