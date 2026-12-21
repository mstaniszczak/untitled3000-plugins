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

import pytest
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
