"""C++: Switch Header / Source (cpp/main.py): clangd's answer through ctx.lsp first, the
file of the same name as the fallback — with small stand-ins for the editor's objects."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from untitled3000 import api

from cpp import main


class Pending:
    def __init__(self, result: Any = None, error: BaseException | None = None) -> None:
        self.result, self.error = result, error

    def then(self, fn: Callable[[Any], None], on_error: Callable[[Any], None]) -> None:
        if self.error is not None:
            on_error(self.error)
        else:
            fn(api.LspResponse("clangd", self.result))


class Lsp:
    def __init__(self, answer: Pending | None, uri: str | None = "file:///p/a.cpp") -> None:
        self.answer, self._uri = answer, uri
        self.calls: list[tuple[str, Any, bool]] = []

    def uri(self, view: Any, server: str | None = None) -> str:
        if self._uri is None:
            raise api.LspError("the file is not open in a language server")
        return self._uri

    def request(self, view: Any, method: str, params: Any, *, text_document: bool) -> Pending:
        self.calls.append((method, params, text_document))
        assert self.answer is not None
        return self.answer


class Ctx:
    def __init__(self, lsp: Lsp) -> None:
        self.lsp = lsp

    def run_async(self, work: Callable[[], Any], *, on_done: Callable[[Any], None]) -> None:
        on_done(work())  # the editor runs it in a worker; the order is the same


class View:
    def __init__(self, path: Path | None) -> None:
        self.path = path


class Window:
    def __init__(self) -> None:
        self.opened: list[Path] = []
        self.messages: list[str] = []

    def open_file(self, path: Any) -> None:
        self.opened.append(Path(path))

    def status_message(self, text: str) -> None:
        self.messages.append(text)


def _run(ctx: Ctx, view: View) -> Window:
    window = Window()
    main.switch(ctx, view, window)  # type: ignore[arg-type]
    return window


def test_clangd_answers(tmp_path: Path) -> None:
    other = tmp_path / "include" / "geometry.h"
    lsp = Lsp(Pending(other.as_uri()), uri=(tmp_path / "geometry.cpp").as_uri())
    window = _run(Ctx(lsp), View(tmp_path / "geometry.cpp"))
    assert window.opened == [other]
    # clangd's shape: {"uri": …} and nothing added by the editor
    assert lsp.calls == [
        ("textDocument/switchSourceHeader", {"uri": (tmp_path / "geometry.cpp").as_uri()}, False)
    ]


def test_without_an_answer_the_file_of_the_same_name(tmp_path: Path) -> None:
    src = tmp_path / "src" / "geometry.cpp"
    header = tmp_path / "include" / "geometry.h"
    for f in (src, header):
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("", encoding="utf-8")
    for lsp in (
        Lsp(Pending(None)),  # null: clangd does not know
        Lsp(Pending(error=api.LspError("switch_source_header is disabled"))),
        Lsp(None, uri=None),  # no server for the file
    ):
        window = _run(Ctx(lsp), View(src))
        assert window.opened == [header]
    nothing = tmp_path / "src" / "alone.cpp"
    window = _run(Ctx(Lsp(Pending(None))), View(nothing))
    assert window.opened == []
    assert window.messages == ["No header / source file found for alone.cpp"]


def test_not_a_c_file_or_not_saved(tmp_path: Path) -> None:
    window = _run(Ctx(Lsp(None, uri=None)), View(tmp_path / "notes.md"))
    assert window.messages == ["Switch header/source: not a C / C++ file"]
    window = _run(Ctx(Lsp(None)), View(None))
    assert window.messages == ["Switch header/source: save the file first"]


def test_uri_to_path() -> None:
    assert main.uri_to_path("file:///C:/a%20b/x.h") == Path("C:/a b/x.h")
    assert main.uri_to_path("file:///usr/include/x.h") == Path("/usr/include/x.h")
    assert main.uri_to_path("file://server/share/x.h") == Path("//server/share/x.h")
    assert main.uri_to_path("untitled:1") is None
