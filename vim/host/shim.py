"""The only module that touches editor internals (untitled3000 0.2.x, plugin API 1.0).

API 1.0 has no context keys for plugins, caret styles or undo groups spanning several
commands. The editor's API objects expose their implementation as public attributes
(``WxWindow.frame``: the ``MainFrame``; ``WxView.editor``: the ``StyledTextCtrl``), so this
module reaches them with ``getattr`` — no import of ``wx`` or ``untitled3000.ui``, which the
plugin import lint forbids. ``wx`` itself is only loaded lazily for the optional raw-key
diagnostics.

Every function degrades: when an attribute is missing (another editor version), it returns
False / None and the caller falls back to plain API behaviour. When plugin API 1.1 brings
official equivalents, switch to them here and keep the rest of the plugin unchanged.
"""

from __future__ import annotations

import contextlib
import importlib
from collections import deque
from collections.abc import Callable, Mapping
from typing import Any

CARETSTYLE_LINE = 1  # Scintilla SC_CARETSTYLE_LINE
CARETSTYLE_BLOCK = 2  # Scintilla SC_CARETSTYLE_BLOCK

ContextProvider = Callable[[Any], Mapping[str, Any]]

GUARD_LOG: deque[str] = deque(maxlen=50)  # what install_key_guards did (Vim: Diagnose)


def diagnostics(window: Any, keys: list[str]) -> list[str]:
    """Editor-side state for **Vim: Diagnose**: context keys, the key map and resolver
    result for ``keys``, the status bar fields."""
    out: list[str] = []
    frame = frame_of(window)
    if frame is None:
        return ["no frame (window.frame missing)"]
    try:
        ctx = frame.context_keys()
        out.append(
            "context: "
            + ", ".join(
                f"{k}={v!r}"
                for k, v in sorted(ctx.items())
                if (k.startswith("vim.") and not k.startswith("vim.ctrl."))
                or k in ("editor_focus", "completion_visible")
            )
        )
        out.append(
            "vim.ctrl on: "
            + "".join(k[-1] for k, v in sorted(ctx.items()) if k.startswith("vim.ctrl.") and v)
        )
        keymap = frame.app.keymap
        for key in keys:
            cands = keymap.candidates(key)
            out.append(
                f"bindings for {key}: "
                + (
                    "; ".join(
                        f"{b.command} {dict(b.args)} [{b.source}] when {b.when}" for b in cands[:4]
                    )
                    or "none"
                )
            )
            when_mod = importlib.import_module("untitled3000.core.when")
            hit = next(
                (b for b in cands if len(b.keys) == 1 and when_mod.evaluate(b.when, ctx)), None
            )
            found = f"{hit.command} {dict(hit.args)}" if hit else "nothing"
            out.append(f"  resolves now to: {found}")
    except Exception as e:  # diagnostics never fail
        out.append(f"context/keymap error: {e!r}")
    try:
        bar = frame.status
        size = frame.GetSize()
        out.append(f"frame size: {size.width}x{size.height}")
        widths = [bar.GetFieldRect(i).width for i in range(bar.GetFieldsCount())]
        out.append(f"status fields (px): {widths}")
        out.append(f"status field 0 text: {bar.GetStatusText(0)!r}")
    except Exception as e:
        out.append(f"status bar error: {e!r}")
    out.append("guard log (newest last):")
    out.extend(f"  {line}" for line in GUARD_LOG)
    return out


def frame_of(window: Any) -> Any | None:
    try:
        return getattr(window, "frame", None)
    except RuntimeError:  # the window was closed
        return None


_LAST_GROUP: dict[int, int] = {}  # id(frame) → the tab group active before the last switch


def focus_group(window: Any, where: str) -> bool | None:
    """CTRL-W w / W / p / t / b / h / j / k / l: make another tab group active (its shown tab
    gets the focus). False: there is no group there; None: no tab groups in this editor."""
    frame = frame_of(window)
    nb = getattr(frame, "notebook", None) if frame is not None else None
    try:
        gids = list(nb.group_ids())  # type: ignore[union-attr]
        current = nb.active_group()  # type: ignore[union-attr]
        pages = {gid: nb.group_selection(gid) for gid in gids}  # type: ignore[union-attr]
    except Exception:
        return None
    gids = [g for g in gids if pages.get(g) is not None]
    if current not in gids or len(gids) < 2:
        return False
    target: int | None = None
    i = gids.index(current)
    if where == "next":
        target = gids[(i + 1) % len(gids)]
    elif where == "prev":
        target = gids[(i - 1) % len(gids)]
    elif where == "top":
        target = gids[0]
    elif where == "bottom":
        target = gids[-1]
    elif where == "last":
        target = _LAST_GROUP.get(id(frame))
        if target not in gids:
            target = None
    else:
        target = _nearest(pages, current, where)
    if target is None or target == current:
        return False
    try:
        nb.select_page(pages[target], focus=True)  # type: ignore[union-attr]
    except Exception:
        return None
    _LAST_GROUP[id(frame)] = current
    return True


def _nearest(pages: dict[int, Any], current: int, where: str) -> int | None:
    """The group nearest to the current one in a direction, by the shown tabs' screen
    rectangles: it must lie beyond the current one's edge and overlap it across."""
    try:
        rects = {g: p.GetScreenRect() for g, p in pages.items()}
    except Exception:
        return None
    cur = rects[current]
    best: tuple[int, int] | None = None
    found: int | None = None
    for gid, r in rects.items():
        if gid == current:
            continue
        if where in ("left", "right"):
            beyond = r.x + r.width <= cur.x + 2 if where == "left" else r.x >= cur.x + cur.width - 2
            overlap = r.y < cur.y + cur.height and cur.y < r.y + r.height
            gap = cur.x - (r.x + r.width) if where == "left" else r.x - (cur.x + cur.width)
            centre = abs((r.y + r.height // 2) - (cur.y + cur.height // 2))
        else:
            beyond = r.y + r.height <= cur.y + 2 if where == "up" else r.y >= cur.y + cur.height - 2
            overlap = r.x < cur.x + cur.width and cur.x < r.x + r.width
            gap = cur.y - (r.y + r.height) if where == "up" else r.y - (cur.y + cur.height)
            centre = abs((r.x + r.width // 2) - (cur.x + cur.width // 2))
        if beyond and overlap and (best is None or (gap, centre) < best):
            best = (gap, centre)
            found = gid
    return found


def editor_of(view: Any) -> Any | None:
    try:
        return getattr(view, "editor", None)
    except RuntimeError:  # the view was closed
        return None


def add_context_keys(window: Any, provider: ContextProvider) -> Callable[[], None] | None:
    """Register ``provider(focus)`` → context keys for ``when`` clauses on ``window``.
    Returns a remover, or None when the editor has no such extension point."""
    frame = frame_of(window)
    ext = getattr(frame, "ext", None)
    add = getattr(ext, "add_context_keys", None)
    if add is None:
        return None
    disposable = add(provider)
    return getattr(disposable, "dispose", None) or (lambda: None)


class StatusSlot:
    """A status bar field of our own (``frame.ext.add_status_field``). Contributed fields
    have a fixed width, so the text stays visible even when the editor's message field has
    no room (0.2.x squeezes it to nothing in a 1280 px window)."""

    def __init__(self, ext: Any, name: str, remove: Callable[[], None]) -> None:
        self._ext = ext
        self.name = name
        self._remove = remove
        self.text = ""

    def set(self, text: str) -> None:
        if text == self.text:
            return
        self.text = text
        with contextlib.suppress(KeyError, RuntimeError):  # the field / window is gone
            self._ext.status.set(self.name, text)

    def dispose(self) -> None:
        self._remove()


def add_status_slot(
    window: Any, name: str, width: int, *, order: int = 5, collapse: bool = False
) -> StatusSlot | None:
    """A status field ``name`` of ``width`` px on ``window`` (before the subsystems' fields
    with the default ``order``); None without the extension point."""
    ext = getattr(frame_of(window), "ext", None)
    add = getattr(ext, "add_status_field", None)
    if add is None:
        return None
    try:
        spec_cls = importlib.import_module("untitled3000.ui.extensions").StatusField
        disposable = add(spec_cls(name, width, order=order, collapse_when_empty=collapse))
    except Exception:  # another editor version: no field, the plugin falls back
        return None
    return StatusSlot(ext, name, getattr(disposable, "dispose", lambda: None))


def buffer_id_of(focus: Any) -> int | None:
    """The buffer id of an editor widget (the ``focus`` a context provider gets)."""
    buf = getattr(focus, "buffer", None)
    bid = getattr(buf, "id", None)
    return bid if isinstance(bid, int) else None


def set_caret_style(view: Any, block: bool) -> bool:
    ed = editor_of(view)
    setter = getattr(ed, "SetCaretStyle", None)
    if setter is None:
        return False
    setter(CARETSTYLE_BLOCK if block else CARETSTYLE_LINE)
    return True


def set_overtype(view: Any, on: bool) -> None:
    """``R`` (replace mode): typing overwrites — Scintilla's overtype."""
    ed = editor_of(view)
    if ed is not None and hasattr(ed, "SetOvertype"):
        ed.SetOvertype(on)


def begin_undo_group(view: Any) -> bool:
    ed = editor_of(view)
    begin = getattr(ed, "BeginUndoAction", None)
    if begin is None:
        return False
    begin()
    return True


def end_undo_group(view: Any) -> bool:
    ed = editor_of(view)
    end = getattr(ed, "EndUndoAction", None)
    if end is None:
        return False
    end()
    return True


def install_key_guards(
    view: Any,
    blocks_typing: Callable[[], bool],
    *,
    mac: bool,
    on_text: Callable[[str], bool] | None = None,
) -> Callable[[], None] | None:
    """Two fixes on the editor widget, before the editor's own key routing:

    * **macOS Control**: wx 4.3 reports the physical Control key only as
      ``RawControlDown()`` (not ``MetaDown()``), so the editor's ``key_from_event`` drops it
      and Control+R arrives as a plain ``r``. The guard marks such events ``MetaDown`` —
      the editor then sees ``super+r``, as its key binding docs describe. Editor 0.2.3+
      maps it itself (``ui/keys.py: _super_down``); the guard is kept for older versions.
    * **Typing in normal mode**: every key Vim uses is bound and never reaches the widget,
      but characters the key map cannot see (Option / AltGr letters such as ``ą``, dead
      keys) would still be inserted. While ``blocks_typing()`` is true, ``EVT_CHAR`` —
      the event Scintilla inserts text from — is swallowed; ``on_text(char)`` gets the
      character first (True: the engine used it, e.g. a Polish letter on the command line).

    Returns an unbinder, or None without an editor widget / wx."""
    ed = editor_of(view)
    if ed is None:
        return None
    try:
        wx = importlib.import_module("wx")
    except ImportError:
        return None

    def on_char_hook(evt: Any) -> None:
        if mac and evt.RawControlDown() and not evt.MetaDown():
            evt.SetMetaDown(True)
            GUARD_LOG.append(f"control→super code={evt.GetKeyCode()}")
        evt.Skip()

    def on_char(evt: Any) -> None:
        uni = evt.GetUnicodeKey()
        if on_text is not None and uni > 32 and on_text(chr(uni)):
            return  # the engine took it (the command line, a search pattern, f / t / r)
        if blocks_typing():
            GUARD_LOG.append(f"swallowed char {evt.GetUnicodeKey()}")
            return  # swallowed: no text inserted
        evt.Skip()

    ed.Bind(wx.EVT_CHAR_HOOK, on_char_hook)
    ed.Bind(wx.EVT_CHAR, on_char)

    def unbind() -> None:
        target = editor_of(view)
        if target:
            target.Unbind(wx.EVT_CHAR_HOOK, handler=on_char_hook)
            target.Unbind(wx.EVT_CHAR, handler=on_char)

    return unbind


def visible_lines(view: Any) -> tuple[int, int] | None:
    """First and last document line on screen (folding / wrapping respected)."""
    ed = editor_of(view)
    if ed is None or not hasattr(ed, "GetFirstVisibleLine"):
        return None
    first = ed.GetFirstVisibleLine()
    count = max(ed.LinesOnScreen(), 1)
    return ed.DocLineFromVisible(first), ed.DocLineFromVisible(first + count - 1)


def scroll(view: Any, kind: str, n: int, cursor_line: int) -> int | None:
    """``zt`` / ``zz`` / ``zb`` (``top`` / ``center`` / ``bottom``: the cursor line there)
    and Ctrl-E / Y (``lines``), Ctrl-D / U (``half``), Ctrl-F / B (``page``). Returns the
    line the cursor should go to (it stays on screen), None without an editor widget."""
    ed = editor_of(view)
    if ed is None or not hasattr(ed, "SetFirstVisibleLine"):
        return None
    screen = max(ed.LinesOnScreen(), 1)
    vis = ed.VisibleFromDocLine(cursor_line)
    if kind == "top":
        ed.SetFirstVisibleLine(max(vis, 0))
        return cursor_line
    if kind == "center":
        ed.SetFirstVisibleLine(max(vis - screen // 2, 0))
        return cursor_line
    if kind == "bottom":
        ed.SetFirstVisibleLine(max(vis - screen + 1, 0))
        return cursor_line
    step = {"lines": 1, "half": max(screen // 2, 1), "page": max(screen - 2, 1)}.get(kind, 1)
    delta = step * n
    ed.SetFirstVisibleLine(max(ed.GetFirstVisibleLine() + delta, 0))
    first = ed.DocLineFromVisible(ed.GetFirstVisibleLine())
    last = ed.DocLineFromVisible(ed.GetFirstVisibleLine() + screen - 1)
    if kind == "lines":  # the cursor only moves when it would leave the screen
        return min(max(cursor_line, first), last)
    target = ed.DocLineFromVisible(vis + delta)
    return min(max(target, first), last)


def watch_raw_keys(view: Any, log: Callable[[str], None]) -> Callable[[], None] | None:
    """Diagnostics: log every key event the editor widget sees (key code, unicode key,
    modifiers) before the editor's own key routing. Returns an unbinder."""
    ed = editor_of(view)
    if ed is None:
        return None
    try:
        wx = importlib.import_module("wx")
    except ImportError:
        return None

    def on_key(evt: Any) -> None:
        try:
            code = evt.GetKeyCode()
            uni = evt.GetUnicodeKey()
            mods = [
                name
                for name, down in (
                    ("ctrl", evt.ControlDown()),
                    ("rawctrl", evt.RawControlDown()),
                    ("alt", evt.AltDown()),
                    ("shift", evt.ShiftDown()),
                    ("meta", evt.MetaDown()),
                )
                if down
            ]
            shown = chr(uni) if 32 < uni < 0x110000 else ""
            log(f"raw key: code={code} unicode={uni} {shown!r} mods={'+'.join(mods) or '-'}")
        finally:
            evt.Skip()

    ed.Bind(wx.EVT_CHAR_HOOK, on_key)

    def unbind() -> None:
        target = editor_of(view)
        if target:
            target.Unbind(wx.EVT_CHAR_HOOK, handler=on_key)

    return unbind
