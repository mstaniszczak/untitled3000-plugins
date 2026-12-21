"""C / C++ language pack: activation and **C++: Switch Header / Source** (Alt+O).

Everything else of the pack is data in ``plugin.json`` (the language, its colours, clangd,
lldb-dap and gdb) and the hooks in ``hooks.py``.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from urllib.parse import unquote, urlsplit

from untitled3000 import api

from . import project

ctx: api.PluginContext | None = None


def activate(c: api.PluginContext) -> None:
    global ctx
    ctx = c


def uri_to_path(uri: str) -> Path | None:
    """The local path of a ``file:`` URI (None for other schemes)."""
    parts = urlsplit(uri)
    if parts.scheme.lower() != "file":
        return None
    path = unquote(parts.path)
    if parts.netloc and parts.netloc.lower() != "localhost":
        return Path(f"//{parts.netloc}{path}")
    if len(path) >= 3 and path[0] == "/" and path[2] == ":":  # /C:/x → C:/x
        path = path[1:]
    return Path(path)


def switch(
    c: api.PluginContext,
    view: api.View,
    window: api.Window,
    *,
    found: Callable[[Path | None], None] | None = None,
) -> None:
    """Ask clangd for the other file of ``view``'s (``textDocument/switchSourceHeader``);
    without an answer (no server, an error, ``null``, the feature switched off) look for a
    file of the same name next to it or in the paired folder (``include`` ↔ ``src``)."""
    path = view.path
    if path is None:
        window.status_message("Switch header/source: save the file first")
        return

    def open_it(target: Path | None) -> None:
        if target is None:
            window.status_message(f"No header / source file found for {path.name}")
        else:
            window.open_file(target)
        if found is not None:
            found(target)

    def by_name(_why: object = None) -> None:
        if not project.counterpart_candidates(path):
            window.status_message("Switch header/source: not a C / C++ file")
            if found is not None:
                found(None)
            return
        c.run_async(lambda: project.find_counterpart(path), on_done=open_it)

    def answered(r: api.LspResponse) -> None:
        target = uri_to_path(r.result) if isinstance(r.result, str) and r.result else None
        if target is None:
            by_name()
        else:
            open_it(target)

    try:
        params = {"uri": c.lsp.uri(view)}  # clangd takes a bare TextDocumentIdentifier
    except api.LspError:
        by_name()
        return
    c.lsp.request(view, "textDocument/switchSourceHeader", params, text_document=False).then(
        answered, by_name
    )


@api.command("cpp.switch_header_source", title="C++: Switch Header / Source", kind="text")
def switch_header_source(c: api.CommandContext) -> None:
    """Open the header of the current source file, or the source of the current header.
    Asks clangd first; without an answer, looks for a file of the same name next to it or in
    the paired folder (`include` ↔ `src`)."""
    if ctx is not None and c.view is not None and c.window is not None:
        switch(ctx, c.view, c.window)
