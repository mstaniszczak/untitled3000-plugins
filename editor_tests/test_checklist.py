"""The manual test checklist for search and the command line, run in the real editor:
keys go through ``MainFrame._on_char_hook`` (``type_keys``), Option / AltGr letters as
``EVT_CHAR`` (``type_char``), Vim's Ctrl as the physical Control key. Comments give the
checklist item numbers.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import Any

import pytest
import wx
from conftest import press, pump, type_char, type_keys
from untitled3000 import api
from untitled3000.ui.plugins import wx_api

pytestmark = pytest.mark.skipif(
    not hasattr(api, "PluginApiDeprecationWarning"),
    reason='vim declares "api": 2 and needs editor 0.11.0',
)

SAMPLE = """def foo(bar):
    foo_bar = bar + 1
    return foo_bar

class Foo:
    value = 10
    other = 9
    big = 100
# keep
x = foo(2)
# keep"""


# -- helpers -----------------------------------------------------------------------------------
def open_text(frame: Any, text: str = SAMPLE, pos: int = 0) -> Any:
    view = frame.new_file()
    view.SetText(text)
    view.GotoPos(pos)
    pump(lambda: False, timeout=0.05)
    return view


def esc(frame: Any) -> None:
    press(frame, "", code=wx.WXK_ESCAPE)


def key(frame: Any, code: int) -> None:
    press(frame, "", code=code)


def ctrl(frame: Any, view: Any, ch: str) -> None:
    """Vim's Ctrl: the physical Control key (``RawControlDown`` on macOS)."""
    if sys.platform != "darwin":
        press(frame, ch, ctrl=True)
        return
    evt = wx.KeyEvent(wx.wxEVT_CHAR_HOOK)
    evt.SetKeyCode(ord(ch.upper()))
    evt.SetRawControlDown(True)
    evt.SetEventObject(view)
    view.ProcessWindowEvent(evt)
    pump(lambda: False, timeout=0.02)


def cmd(frame: Any) -> str:
    return frame.ext.status.text("plugin:vim.cmdline")


def msg(frame: Any) -> str:
    return frame.ext.status.text("plugin:vim.mode")


def mode(frame: Any) -> str:
    return frame.context_keys()["vim.mode"]


def pos(view: Any) -> int:
    """The caret as a character offset (Scintilla counts bytes)."""
    return view.CountCharacters(0, view.GetCurrentPos())


def line_col(view: Any) -> tuple[int, int]:
    p = view.GetCurrentPos()
    line = view.LineFromPosition(p)
    return line, p - view.PositionFromLine(line)


@pytest.fixture
def painted(monkeypatch: pytest.MonkeyPatch) -> dict[str, list[tuple[int, int]]]:
    """The last regions the plugin highlighted, per key (cleared → [])."""
    seen: dict[str, list[tuple[int, int]]] = {}
    real_hl, real_clear = wx_api.WxView.highlight, wx_api.WxView.clear_decorations

    def highlight(self: Any, key: str, regions: Any, **kw: Any) -> None:
        regions = list(regions)
        seen[key] = [(r.begin, r.end) for r in regions]
        real_hl(self, key, regions, **kw)

    def clear(self: Any, key: str | None = None) -> None:
        if key is None:
            seen.clear()
        else:
            seen[key] = []
        real_clear(self, key)

    monkeypatch.setattr(wx_api.WxView, "highlight", highlight)
    monkeypatch.setattr(wx_api.WxView, "clear_decorations", clear)
    return seen


@pytest.fixture
def ran(frame: Any, monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, Any]]:
    """Editor commands run; save / close are recorded only (no dialogs)."""
    calls: list[tuple[str, Any]] = []
    real = frame.app.registry.execute

    def spy(cid: str, args: Any, ctx: Any) -> bool:
        calls.append((cid, args))
        if cid.startswith(("file.save", "file.close")):
            return True
        return real(cid, args, ctx)

    monkeypatch.setattr(frame.app.registry, "execute", spy)
    return calls


def ids(calls: list[tuple[str, Any]]) -> list[str]:
    return [c for c, _ in calls if c != "vim.feed"]


# -- search ------------------------------------------------------------------------------------
def test_01_incsearch_then_hlsearch(frame: Any, painted: dict) -> None:
    view = open_text(frame)
    type_keys(frame, "/foo")
    assert cmd(frame) == "/foo▏"
    first = SAMPLE.index("foo", 1)  # the match after the cursor
    assert painted["vim.incsearch"] == [(first, first + 3)]
    type_keys(frame, "\n")
    assert pos(view) == first
    assert painted["vim.incsearch"] == []
    every = [i for i in range(len(SAMPLE)) if SAMPLE.lower().startswith("foo", i)]
    assert [a for a, _ in painted["vim.search"]] == every  # smartcase: "Foo" too


def test_02_n_N_count(frame: Any) -> None:
    view = open_text(frame)
    hits = [i for i in range(len(SAMPLE)) if SAMPLE.lower().startswith("foo", i)]
    type_keys(frame, "/foo\n")
    assert pos(view) == hits[0]
    type_keys(frame, "n")
    assert pos(view) == hits[1]
    type_keys(frame, "N")
    assert pos(view) == hits[0]
    type_keys(frame, "3n")
    assert pos(view) == hits[3]


def test_03_wrap_message(frame: Any) -> None:
    view = open_text(frame)
    type_keys(frame, "G")
    type_keys(frame, "/def\n")
    assert pos(view) == 0
    assert "BOTTOM" in msg(frame)


def test_04_backward_search(frame: Any) -> None:
    view = open_text(frame)
    type_keys(frame, "G?bar\n")
    assert pos(view) == SAMPLE.rindex("bar")


def test_05_smartcase(frame: Any) -> None:
    view = open_text(frame)
    type_keys(frame, "/Foo\n")
    assert pos(view) == SAMPLE.index("Foo")
    type_keys(frame, "gg/foo\n")
    assert pos(view) == SAMPLE.index("foo", 1)  # lowercase: any case, nearest first


def test_06_not_found(frame: Any) -> None:
    view = open_text(frame, pos=5)
    type_keys(frame, "/zzz\n")
    assert "E486" in msg(frame)
    assert pos(view) == 5
    assert mode(frame) == "normal"


def test_07_star_hash_gstar(frame: Any) -> None:
    view = open_text(frame, pos=SAMPLE.index("foo_bar"))
    type_keys(frame, "*")
    assert pos(view) == SAMPLE.rindex("foo_bar")
    type_keys(frame, "#")
    assert pos(view) == SAMPLE.index("foo_bar")
    view.GotoPos(SAMPLE.index("foo"))
    type_keys(frame, "g*")
    assert pos(view) == SAMPLE.index("foo_bar")  # g*: not a whole word


def test_08_delete_to_search(frame: Any) -> None:
    view = open_text(frame, pos=SAMPLE.index("foo_bar ="))
    type_keys(frame, "d/return\n")
    assert view.GetText() == SAMPLE.replace("foo_bar = bar + 1\n    ", "")
    type_keys(frame, "u")
    assert view.GetText() == SAMPLE


def test_09_patterns(frame: Any) -> None:
    view = open_text(frame)
    type_keys(frame, "/\\<bar\\>\n")
    assert pos(view) == SAMPLE.index("(bar)") + 1  # not inside foo_bar
    type_keys(frame, "gg/\\v\\d+\n")
    assert pos(view) == SAMPLE.index("1")


def test_10_search_input_editing_and_history(frame: Any) -> None:
    view = open_text(frame)
    type_keys(frame, "/xyz")
    key(frame, wx.WXK_BACK)
    assert cmd(frame) == "/xy▏"
    ctrl(frame, view, "u")
    assert cmd(frame) == "/▏"
    esc(frame)
    assert cmd(frame) == "" and mode(frame) == "normal" and pos(view) == 0
    type_keys(frame, "/value\n")
    type_keys(frame, "gg/")
    key(frame, wx.WXK_UP)
    assert cmd(frame) == "/value▏"
    key(frame, wx.WXK_RETURN)
    assert pos(view) == SAMPLE.index("value")


def test_11_noh_clears_highlights(frame: Any, painted: dict) -> None:
    open_text(frame)
    type_keys(frame, "/foo\n")
    assert painted["vim.search"]
    type_keys(frame, ":noh\n")
    assert painted["vim.search"] == []


# -- the command line --------------------------------------------------------------------------
def test_12_cmdline_shows_and_edits(frame: Any) -> None:
    view = open_text(frame)
    type_keys(frame, ":")
    assert mode(frame) == "cmdline" and cmd(frame) == ":▏"
    type_keys(frame, "set ic")
    ctrl(frame, view, "w")
    assert cmd(frame) == ":set ▏"
    key(frame, wx.WXK_BACK)
    assert cmd(frame) == ":set▏"
    esc(frame)
    assert mode(frame) == "normal" and cmd(frame) == ""


def test_13_tab_completion(frame: Any) -> None:
    open_text(frame)
    type_keys(frame, ":noh")
    key(frame, wx.WXK_TAB)
    assert cmd(frame) == ":nohlsearch▏"


def test_14_line_numbers(frame: Any) -> None:
    view = open_text(frame)
    type_keys(frame, ":5\n")
    assert line_col(view)[0] == 4
    type_keys(frame, ":$\n")
    assert line_col(view)[0] == SAMPLE.count("\n")


def test_15_cmdline_history(frame: Any) -> None:
    view = open_text(frame)
    type_keys(frame, ":3\ngg:")
    key(frame, wx.WXK_UP)
    assert cmd(frame) == ":3▏"
    key(frame, wx.WXK_RETURN)
    assert line_col(view)[0] == 2


def test_16_polish_letters(frame: Any) -> None:
    view = open_text(frame, "zolw kot", 0)
    type_keys(frame, ":s/o/")
    type_char(view, "ą")
    type_char(view, "ę")
    assert cmd(frame) == ":s/o/ąę▏"
    type_keys(frame, "/\n")
    assert view.GetText() == "ząęlw kot"
    type_keys(frame, "0f")
    type_char(view, "ę")
    assert pos(view) == 2
    assert view.GetText() == "ząęlw kot"  # nothing leaked into the text


# -- Ex: editing -------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("item", "text", "start", "typed", "want"),
    [
        ("17", SAMPLE, 0, ":%s/foo/baz/g\n", re.sub("(?i)foo", "baz", SAMPLE)),  # ic + scs
        (
            "18",
            "value = 10\n",
            0,
            ":s/\\(\\w\\+\\) = \\(\\d\\+\\)/\\2 = \\1/\n",
            "10 = value\n",
        ),
        ("19", "foo bar bar", 0, ":%s/bar/\\U&/g\n", "foo BAR BAR"),
        ("20", "a a\na a", 0, ":s/a/b/\nj&", "b a\nb a"),
        ("21g", SAMPLE, 0, ":g/keep/d\n", SAMPLE.replace("# keep\n", "").replace("\n# keep", "")),
        ("21v", SAMPLE, 0, ":v/keep/d\n", "# keep\n# keep"),
        ("22", "a\nb\nc", 0, ":g/^/m0\n", "c\nb\na"),
        ("23", "a\nb\nc\nd", 0, "Vjj:s/$/;/\n", "a;\nb;\nc;\nd"),
        ("24", "10\n9\n100", 0, ":sort n\n", "9\n10\n100"),
        ("25m", "a\nb\nc", 0, ":1m$\n", "b\nc\na"),
        ("25t", "a\nb\nc", 0, ":1t.\n", "a\na\nb\nc"),
        ("25d", "a\nb\nc\nd", 0, ":2,3d\n", "a\nd"),
        ("25>", "a\nb", 0, ":%>\n", "    a\n    b"),
        ("25j", "a\nb\nc", 0, ":1,2j\n", "a b\nc"),
        ("26", "a\nb", 0, ":%norm A;\n", "a;\nb;"),
        ("27", "hello", 0, ":center 11\n", "   hello"),
    ],
)
def test_ex_editing_is_one_undo_step(
    frame: Any, item: str, text: str, start: int, typed: str, want: str
) -> None:
    view = open_text(frame, text, start)
    type_keys(frame, typed)
    assert view.GetText() == want, item
    assert mode(frame) == "normal", item
    type_keys(frame, "u")
    if item == "20":  # two commands: :s and &
        type_keys(frame, "u")
    assert view.GetText() == text, item


# -- Ex: files, tabs, the rest -----------------------------------------------------------------
def test_28_write_and_quit(frame: Any, ran: list) -> None:
    open_text(frame, "x")
    type_keys(frame, ":w\n")
    pump(lambda: "file.save" in ids(ran), timeout=1)
    assert ids(ran) == ["file.save"]
    type_keys(frame, ":wq\n")
    pump(lambda: "file.close" in ids(ran), timeout=1)
    assert ids(ran)[1:] == ["file.save", "file.close"]


def test_29_edit_and_enew(frame: Any, tmp_path: Path) -> None:
    target = tmp_path / "other.txt"
    target.write_bytes(b"from disk\n")  # LF on Windows too
    open_text(frame, "x")
    before = len(frame.views())
    type_keys(frame, f":e {target}\n")
    pump(lambda: len(frame.views()) > before, timeout=2)
    assert frame.active_view().GetText() == "from disk\n"
    type_keys(frame, ":enew\n")
    pump(lambda: len(frame.views()) > before + 1, timeout=2)
    assert frame.active_view().GetText() == ""


def test_30_buffer_switching(frame: Any) -> None:
    one = open_text(frame, "one")
    two = open_text(frame, "two")
    assert frame.active_view() is two
    type_keys(frame, ":bp\n")
    pump(lambda: frame.active_view() is one, timeout=1)
    assert frame.active_view() is one
    type_keys(frame, ":bn\n")
    pump(lambda: frame.active_view() is two, timeout=1)
    assert frame.active_view() is two
    index = frame.views().index(one) + 1
    type_keys(frame, f":b {index}\n")
    pump(lambda: frame.active_view() is one, timeout=1)
    assert frame.active_view() is one


def test_31_registers_listing(frame: Any) -> None:
    open_text(frame, "alpha\nbeta")
    before = len(frame.views())
    type_keys(frame, '"ayy:reg\n')
    pump(lambda: len(frame.views()) > before, timeout=2)
    listing = frame.active_view().GetText()
    assert '"a' in listing and "alpha" in listing


def test_32_registers_across_tabs(frame: Any) -> None:
    open_text(frame, "alpha")
    type_keys(frame, "yiw")
    two = open_text(frame, "x ")
    type_keys(frame, "$p")
    assert two.GetText() == "x alpha"


def test_33_search_across_tabs(frame: Any) -> None:
    open_text(frame, "foo")
    type_keys(frame, "/foo\n")
    two = open_text(frame, "a foo b foo")
    type_keys(frame, "n")
    assert pos(two) == 2


def test_34_set_options(frame: Any) -> None:
    open_text(frame)
    type_keys(frame, ":set noic\n:set ic?\n")
    assert "noignorecase" in msg(frame)
    type_keys(frame, ":set ic\n:set ic?\n")
    assert "noignorecase" not in msg(frame) and "ignorecase" in msg(frame)


def test_35_unknown_command(frame: Any) -> None:
    open_text(frame)
    type_keys(frame, ":frob\n")
    assert "E492" in msg(frame)


def test_36_editor_command_by_id(frame: Any, ran: list) -> None:
    open_text(frame, "x")
    type_keys(frame, ":view.select_tab\n")
    pump(lambda: "view.select_tab" in ids(ran), timeout=1)
    assert "view.select_tab" in ids(ran)
