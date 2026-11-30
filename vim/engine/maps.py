"""Key mappings (``:help map.txt``): ``:map`` / ``:noremap`` / ``:unmap`` for normal (``n``),
visual (``x``) and operator-pending (``o``) mode, in Vim key notation with ``<Leader>``.

Insert and command-line mappings are not possible: typing in insert mode goes to the editor
and never reaches the plugin.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Literal

MapMode = Literal["n", "x", "o"]
MAP_MODES: tuple[MapMode, ...] = ("n", "x", "o")
MAX_DEPTH = 100  # 'maxmapdepth' (Vim: 1000; Python's own stack is the limit here)

# key names (lowercase) → the engine's keys
NAMES: dict[str, str] = {
    "cr": "<CR>", "return": "<CR>", "enter": "<CR>", "nl": "<CR>", "esc": "<Esc>",
    "bs": "<BS>", "backspace": "<BS>", "tab": "<Tab>", "space": " ", "lt": "<", "bar": "|",
    "bslash": "\\", "del": "<Del>", "delete": "<Del>", "insert": "<Insert>", "home": "<Home>",
    "end": "<End>", "pageup": "<PageUp>", "pagedown": "<PageDown>", "up": "<Up>",
    "down": "<Down>", "left": "<Left>", "right": "<Right>",
}  # fmt: skip
_TOKEN = re.compile(r"<([A-Za-z][A-Za-z0-9-]*|[CSM]-.)>")


class MapError(Exception):
    pass


def parse_keys(text: str, leader: str = "\\") -> list[str]:
    """``<Leader>w:w<CR>`` → ``["\\", "w", ":", "w", "<CR>"]``. Unknown ``<…>`` stays as its
    characters, as in Vim."""
    out: list[str] = []
    i = 0
    while i < len(text):
        m = _TOKEN.match(text, i) if text[i] == "<" else None
        if m is not None:
            key = _key_name(m.group(1), leader)
            if key is not None:
                out.extend(key)
                i = m.end()
                continue
        out.append(text[i])
        i += 1
    return out


def _key_name(name: str, leader: str) -> list[str] | None:
    low = name.lower()
    if low == "leader":
        return parse_keys(leader, "\\")
    if low == "nop":
        return []
    if low in NAMES:
        return [NAMES[low]]
    m = re.fullmatch(r"([cC])-(.)", name)
    if m:
        ch = m.group(2)
        if ch == "[":
            return ["<Esc>"]
        return [f"<C-{ch.lower()}>"]
    return None


def notation(keys: list[str] | tuple[str, ...]) -> str:
    """Keys → Vim notation for listings (``<Space>``, ``<lt>``, ``<Bar>``)."""
    names = {" ": "<Space>", "<": "<lt>", "|": "<Bar>"}
    return "".join(names.get(k, k) for k in keys)


@dataclass(frozen=True)
class Mapping:
    rhs: tuple[str, ...]
    noremap: bool
    nowait: bool = False


@dataclass
class Maps:
    tables: dict[str, dict[tuple[str, ...], Mapping]] = field(
        default_factory=lambda: {m: {} for m in MAP_MODES}
    )
    leader: str = "\\"

    def set(self, modes: str, lhs: list[str], mapping: Mapping) -> None:
        if not lhs:
            raise MapError("E474: Invalid argument")
        for m in modes:
            self.tables[m][tuple(lhs)] = mapping

    def remove(self, modes: str, lhs: list[str]) -> None:
        found = False
        for m in modes:
            if self.tables[m].pop(tuple(lhs), None) is not None:
                found = True
        if not found:
            raise MapError("E31: No such mapping")

    def clear(self, modes: str) -> None:
        for m in modes:
            self.tables[m].clear()

    def lookup(
        self, mode: MapMode, seq: list[str]
    ) -> tuple[Literal["wait", "map", "none"], tuple[str, ...], Mapping | None]:
        """What the keys typed so far mean in ``mode``: ``wait`` (a longer mapping may still
        come), ``map`` (the mapping with its lhs, which may be shorter than ``seq`` after a
        wait), ``none``."""
        table = self.tables[mode]
        if not table:
            return "none", (), None
        key = tuple(seq)
        exact = table.get(key)
        longer = any(len(lhs) > len(key) and lhs[: len(key)] == key for lhs in table)
        if longer and not (exact is not None and exact.nowait):
            return "wait", (), None
        if exact is not None:
            return "map", key, exact
        for n in range(len(key) - 1, 0, -1):  # after a wait: the longest mapping typed
            m = table.get(key[:n])
            if m is not None:
                return "map", key[:n], m
        return "none", (), None

    def listing(self, modes: str, prefix: list[str] | None = None) -> list[str]:
        rows: dict[tuple[tuple[str, ...], Mapping], str] = {}
        for m in modes:
            for lhs, mapping in self.tables[m].items():
                if prefix and lhs[: len(prefix)] != tuple(prefix):
                    continue
                rows[(lhs, mapping)] = rows.get((lhs, mapping), "") + m
        out = []
        for (lhs, mapping), ms in sorted(rows.items(), key=lambda r: notation(r[0][0])):
            label = " " if set(ms) == set(MAP_MODES) else ("v" if ms == "x" else ms)
            star = "*" if mapping.noremap else " "
            out.append(f"{label:<3}{notation(lhs):<16}{star} {notation(mapping.rhs)}")
        return out


# :command → (modes, what it does)
COMMANDS: dict[str, tuple[str, Literal["map", "noremap", "unmap", "clear"]]] = {
    "map": ("nxo", "map"), "noremap": ("nxo", "noremap"), "unmap": ("nxo", "unmap"),
    "mapclear": ("nxo", "clear"),
    "nmap": ("n", "map"), "nnoremap": ("n", "noremap"), "nunmap": ("n", "unmap"),
    "nmapclear": ("n", "clear"),
    "vmap": ("x", "map"), "vnoremap": ("x", "noremap"), "vunmap": ("x", "unmap"),
    "vmapclear": ("x", "clear"),
    "xmap": ("x", "map"), "xnoremap": ("x", "noremap"), "xunmap": ("x", "unmap"),
    "xmapclear": ("x", "clear"),
    "omap": ("o", "map"), "onoremap": ("o", "noremap"), "ounmap": ("o", "unmap"),
    "omapclear": ("o", "clear"),
}  # fmt: skip
# insert / command-line / select mode mappings: not possible (see the module docstring)
UNSUPPORTED = frozenset(
    "imap inoremap iunmap imapclear cmap cnoremap cunmap cmapclear lmap lnoremap lunmap "
    "smap snoremap sunmap smapclear tmap tnoremap tunmap".split()
)
# (full name, shortest abbreviation), for the ex command table
NAMES_EX = [
    ("map", "map"), ("noremap", "no"), ("unmap", "unm"), ("mapclear", "mapc"),
    ("nmap", "nm"), ("nnoremap", "nn"), ("nunmap", "nun"), ("nmapclear", "nmapc"),
    ("vmap", "vm"), ("vnoremap", "vn"), ("vunmap", "vu"), ("vmapclear", "vmapc"),
    ("xmap", "xm"), ("xnoremap", "xn"), ("xunmap", "xu"), ("xmapclear", "xmapc"),
    ("omap", "om"), ("onoremap", "ono"), ("ounmap", "ou"), ("omapclear", "omapc"),
    ("imap", "im"), ("inoremap", "ino"), ("iunmap", "iu"), ("imapclear", "imapc"),
    ("cmap", "cm"), ("cnoremap", "cno"), ("cunmap", "cu"), ("cmapclear", "cmapc"),
    ("lmap", "lm"), ("lnoremap", "ln"), ("lunmap", "lu"), ("smap", "smap"),
    ("snoremap", "snor"), ("sunmap", "sunm"), ("smapclear", "smapc"), ("tmap", "tma"),
    ("tnoremap", "tno"), ("tunmap", "tunma"),
]  # fmt: skip
_OPTIONS = re.compile(r"\s*<(silent|nowait|unique|buffer|special|script|expr)>", re.I)


def run_map_command(maps: Maps, name: str, bang: bool, arg: str) -> list[str] | None:
    """One ``:map``-family command; a listing (lines) for ``:map`` / ``:nmap lhs``, else
    None. Raises :class:`MapError`."""
    if name in UNSUPPORTED or bang:
        raise MapError(
            f":{name}{'!' if bang else ''}: insert and command-line mappings are not "
            "supported (typing in insert mode goes to the editor)"
        )
    modes, kind = COMMANDS[name]
    if kind == "clear":
        maps.clear(modes)
        return None
    options: set[str] = set()
    while m := _OPTIONS.match(arg):
        options.add(m.group(1).lower())
        arg = arg[m.end() :]
    if "expr" in options:
        raise MapError("<expr> mappings are not supported")
    arg = arg.lstrip()
    lhs_text, _, rhs_text = _split_lhs(arg)
    if kind == "unmap":
        if not lhs_text:
            raise MapError("E474: Invalid argument")
        maps.remove(modes, parse_keys(lhs_text, maps.leader))
        return None
    lhs = parse_keys(lhs_text, maps.leader) if lhs_text else []
    if not rhs_text:  # :map, :nmap x — list
        rows = maps.listing(modes, lhs or None)
        return rows or ["No mapping found"]
    rhs = tuple(parse_keys(rhs_text, maps.leader))
    if "unique" in options and any(tuple(lhs) in maps.tables[m] for m in modes):
        raise MapError(f"E227: Mapping already exists for {lhs_text}")
    maps.set(modes, lhs, Mapping(rhs, kind == "noremap", "nowait" in options))
    return None


def _split_lhs(arg: str) -> tuple[str, str, str]:
    """``lhs rhs`` — the lhs ends at the first unescaped blank (``\\<Space>`` / ``<Space>``
    inside it); the rhs keeps its trailing blanks."""
    i = 0
    while i < len(arg) and not arg[i].isspace():
        if arg[i] == "\\" and i + 1 < len(arg):
            i += 2
            continue
        i += 1
    lhs = arg[:i].replace("\\ ", " ")
    rest = arg[i:].lstrip()
    return lhs, " " if rest else "", rest
