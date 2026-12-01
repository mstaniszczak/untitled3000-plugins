"""Where a MicroPython file uses GPIOs, and what is wrong with it on a given board.

The file is read with ``ast`` (no code runs). A pin is a number, a name bound to a number at
the module's top level (``LED = 2``), a string MicroPython knows on the board
(``Pin("LED")``) or a nested ``Pin(…)``. Calls are recognised by name, with or without a
module (``Pin``, ``machine.Pin``): ``Pin``, ``Signal``, ``ADC``, ``TouchPad``, ``DAC``,
``PWM``, ``I2C`` / ``SoftI2C``, ``SPI`` / ``SoftSPI``, ``UART``, ``I2S``, ``NeoPixel``,
``OneWire``, ``DHT11`` / ``DHT22``. Anything else (a pin computed at run time) is skipped.
"""

from __future__ import annotations

import ast
import re
from bisect import bisect_right
from collections.abc import Sequence
from dataclasses import dataclass

from .boards import Board, PinInfo, Severity

# keyword arguments of the bus constructors → whether the pin drives a signal
BUS_PINS = {
    "scl": True, "sda": True, "sck": True, "mosi": True, "miso": False, "tx": True,
    "rx": False, "cs": True, "rts": True, "cts": False, "ws": True, "sd": False,
}  # fmt: skip
BUSES = {"I2C": "i2c", "SoftI2C": "i2c", "SPI": "spi", "SoftSPI": "spi", "UART": "uart",
         "I2S": "i2s"}  # fmt: skip
WRAPPERS = {  # call → (role, the pin drives a signal)
    "Signal": ("pin", None), "ADC": ("adc", False), "TouchPad": ("touch", False),
    "DAC": ("dac", True), "PWM": ("pwm", True), "NeoPixel": ("neopixel", True),
    "OneWire": ("onewire", True), "DHT11": ("dht", True), "DHT22": ("dht", True),
}  # fmt: skip
OUT_MODES = {"OUT", "OPEN_DRAIN"}
PULLS = {"PULL_UP", "PULL_DOWN"}
BOARD_COMMENT = re.compile(r"^\s*#\s*board\s*[:=]\s*([\w-]+)", re.IGNORECASE | re.MULTILINE)


@dataclass(frozen=True)
class Use:
    pin: int | str  # a GPIO, or a name such as "LED"
    role: str  # pin, adc, touch, dac, pwm, i2c.scl, uart.tx …
    output: bool | None  # drives the pin (None: not known)
    pull: bool
    start: int  # the pin expression as character offsets
    end: int
    line: int  # 0-based

    @property
    def label(self) -> str:
        return f"GPIO {self.pin}" if isinstance(self.pin, int) else f'"{self.pin}"'


@dataclass(frozen=True)
class Finding:
    start: int
    end: int
    severity: Severity
    message: str
    pin: int | str


@dataclass(frozen=True)
class Analysis:
    uses: list[Use]
    wifi: bool  # the file imports network / espnow / bluetooth


def board_comment(text: str) -> str | None:
    """``# board: esp32s3`` in the first lines of a file chooses its board."""
    head = "\n".join(text.splitlines()[:30])
    m = BOARD_COMMENT.search(head)
    return m.group(1) if m else None


def is_micropython(tree: ast.Module) -> bool:
    for node in ast.walk(tree):
        if isinstance(node, ast.Import) and any(a.name == "machine" for a in node.names):
            return True
        if isinstance(node, ast.ImportFrom) and node.module == "machine":
            return True
    return False


def analyze(text: str) -> Analysis | None:
    """The pin uses of a MicroPython file; None when it does not parse or does not import
    ``machine``."""
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return None
    if not is_micropython(tree):
        return None
    return Analysis(_Finder(text, tree).uses, _imports_radio(tree))


def _imports_radio(tree: ast.Module) -> bool:
    radio = {"network", "espnow", "bluetooth", "aioble"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import) and any(a.name.split(".")[0] in radio for a in node.names):
            return True
        if isinstance(node, ast.ImportFrom) and (node.module or "").split(".")[0] in radio:
            return True
    return False


def _name(func: ast.expr) -> str | None:
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        return func.attr
    return None


def _attr(node: ast.expr | None) -> str | None:
    if isinstance(node, ast.Attribute):
        return node.attr
    if isinstance(node, ast.Name):
        return node.id
    return None


def _kw(call: ast.Call, name: str) -> ast.expr | None:
    return next((k.value for k in call.keywords if k.arg == name), None)


class _Finder:
    def __init__(self, text: str, tree: ast.Module) -> None:
        self.starts = [0]
        for line in text.splitlines(keepends=True):
            self.starts.append(self.starts[-1] + len(line))
        self.lines = text.splitlines()
        self.consts = self._constants(tree)
        self.uses: list[Use] = []
        self.inner: set[int] = set()  # Pin(…) calls already counted by their wrapper
        calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call)]
        calls.sort(key=lambda c: (c.lineno, c.col_offset))
        for call in calls:  # wrappers first, so their inner Pin(…) is not a plain use
            if _name(call.func) in WRAPPERS or _name(call.func) in BUSES:
                self._wrapper(call)
        for call in calls:
            if _name(call.func) == "Pin" and id(call) not in self.inner:
                self._pin(call, "pin", None)
        self.uses.sort(key=lambda u: u.start)

    @staticmethod
    def _constants(tree: ast.Module) -> dict[str, int | str]:
        out: dict[str, int | str] = {}
        for node in tree.body:
            targets: list[ast.expr] = []
            value: ast.expr | None = None
            if isinstance(node, ast.Assign):
                targets, value = node.targets, node.value
            elif isinstance(node, ast.AnnAssign) and node.value is not None:
                targets, value = [node.target], node.value
            if isinstance(value, ast.Constant) and isinstance(value.value, int | str):
                if isinstance(value.value, bool):
                    continue
                for t in targets:
                    if isinstance(t, ast.Name):
                        out[t.id] = value.value
        return out

    def _offset(self, line: int, col: int) -> int:
        # ast columns are UTF-8 byte offsets: count characters of the line's prefix
        text = self.lines[line - 1] if 0 < line <= len(self.lines) else ""
        chars = len(text.encode("utf-8")[:col].decode("utf-8", errors="ignore"))
        return self.starts[line - 1] + chars

    def _span(self, node: ast.expr) -> tuple[int, int, int]:
        start = self._offset(node.lineno, node.col_offset)
        end_line = node.end_lineno or node.lineno
        end = self._offset(end_line, node.end_col_offset or node.col_offset)
        return start, end, node.lineno - 1

    def _value(self, node: ast.expr | None) -> int | str | None:
        if isinstance(node, ast.Constant) and isinstance(node.value, int | str):
            return None if isinstance(node.value, bool) else node.value
        if isinstance(node, ast.Name):
            return self.consts.get(node.id)
        return None

    def _pin(
        self, call: ast.Call, role: str, output: bool | None, *, at: ast.expr | None = None
    ) -> None:
        """A ``Pin(id, mode, pull)`` call (``at``: where to point, default its id)."""
        ident = call.args[0] if call.args else _kw(call, "id")
        pin = self._value(ident)
        if pin is None or ident is None:
            return
        mode = _attr(call.args[1] if len(call.args) > 1 else _kw(call, "mode"))
        pull = _attr(call.args[2] if len(call.args) > 2 else _kw(call, "pull"))
        if output is None and mode is not None:
            output = mode in OUT_MODES if mode in OUT_MODES | {"IN"} else None
        start, end, line = self._span(at or ident)
        self.uses.append(Use(pin, role, output, pull in PULLS, start, end, line))

    def _pin_arg(self, node: ast.expr | None, role: str, output: bool | None) -> None:
        """A wrapper's pin argument: a ``Pin(…)`` call or a plain number / name."""
        if node is None:
            return
        if isinstance(node, ast.Call) and _name(node.func) == "Pin":
            self.inner.add(id(node))
            self._pin(node, role, output)
            return
        pin = self._value(node)
        if pin is None:
            return
        start, end, line = self._span(node)
        self.uses.append(Use(pin, role, output, False, start, end, line))

    def _wrapper(self, call: ast.Call) -> None:
        name = _name(call.func) or ""
        if name in BUSES:
            bus = BUSES[name]
            for kw in call.keywords:
                if kw.arg in BUS_PINS:
                    self._pin_arg(kw.value, f"{bus}.{kw.arg}", BUS_PINS[kw.arg])
            return
        role, output = WRAPPERS[name]
        arg = call.args[0] if call.args else _kw(call, "pin") or _kw(call, "id")
        if name == "ADC" and isinstance(arg, ast.Constant | ast.Name):
            value = self._value(arg)
            if isinstance(value, int):  # rp2: ADC(0..3) is a channel; the glue maps it
                start, end, line = self._span(arg)
                self.uses.append(Use(value, "adc.id", False, False, start, end, line))
                return
        if name == "Signal" and isinstance(arg, ast.Call) and _name(arg.func) == "Pin":
            return  # the Pin(…) inside is a plain use
        self._pin_arg(arg, role, output)


def check(analysis: Analysis, board: Board) -> list[Finding]:
    """What is wrong with each use on ``board``."""
    out: list[Finding] = []
    roles: dict[int, list[Use]] = {}
    for use in analysis.uses:
        if use.role == "adc.id" and isinstance(use.pin, int) and use.pin in board.adc_internal:
            continue
        gpio = resolve(use, board)
        if gpio is None:
            if isinstance(use.pin, str) and use.pin not in board.named:
                out.append(_f(use, "warning", f'{board.name} has no pin named "{use.pin}"'))
            elif isinstance(use.pin, str) and board.named.get(use.pin) is None:
                continue  # Pin("LED") on the Pico W: fine, not a GPIO
            elif use.role == "adc.id":
                out.append(_f(use, "error", f"{board.name} has no ADC channel {use.pin}"))
            continue
        info = board.pin(gpio)
        if info is None:
            out.append(_f(use, "error", f"GPIO {gpio} does not exist on {board.name}"))
            continue
        out.extend(_problems(use, gpio, info, board, analysis.wifi))
        if use.role != "pin":  # a peripheral: two different ones on a pin clash
            roles.setdefault(gpio, []).append(use)
    for gpio, uses in roles.items():
        kinds = {"adc" if u.role == "adc.id" else u.role for u in uses}
        if len(kinds) > 1:
            for u in uses[1:]:
                other = next(x for x in uses if x.role != u.role and x is not u)
                out.append(
                    _f(u, "warning", f"GPIO {gpio} is also {other.role} on line {other.line + 1}")
                )
    out.sort(key=lambda f: f.start)
    return out


def resolve(use: Use, board: Board) -> int | None:
    """The GPIO a use names on ``board`` (None: a name that is not a GPIO, or a channel the
    board does not have)."""
    if isinstance(use.pin, str):
        return board.named.get(use.pin)
    if use.role == "adc.id" and board.adc_channels:
        if use.pin in board.adc_channels:
            return board.adc_channels[use.pin]
        return use.pin if use.pin >= 26 else None
    return use.pin


def _f(use: Use, severity: Severity, message: str) -> Finding:
    return Finding(use.start, use.end, severity, message, use.pin)


def _problems(use: Use, gpio: int, info: PinInfo, board: Board, wifi: bool) -> list[Finding]:
    out: list[Finding] = []
    for note in info.notes:
        if note.severity in ("error", "warning"):
            out.append(_f(use, note.severity, f"GPIO {gpio}: {note.text}"))
    role = use.role.split(".")[0]
    if role in ("adc",) and info.adc is None:
        out.append(_f(use, "error", f"GPIO {gpio} has no ADC on {board.name}{_hint(board, 'adc')}"))
    elif role == "adc" and info.adc2 and wifi and board.adc2_needs_wifi_off:
        out.append(
            _f(use, "warning", f"GPIO {gpio} is {info.adc}: ADC2 cannot read while WiFi is on")
        )
    if role == "touch" and info.touch is None:
        out.append(_f(use, "error", f"GPIO {gpio} is no touch pin{_hint(board, 'touch')}"))
    if role == "dac" and info.dac is None:
        out.append(_f(use, "error", f"GPIO {gpio} has no DAC{_hint(board, 'dac')}"))
    if use.output and info.input_only:
        what = "Pin.OUT" if use.role == "pin" else use.role
        out.append(_f(use, "error", f"GPIO {gpio} is input only: {what} cannot drive it"))
    if use.pull and info.no_pull:
        out.append(_f(use, "warning", f"GPIO {gpio} has no internal pull: add a resistor"))
    return out


def _hint(board: Board, cap: str) -> str:
    pins = [p.gpio for p in board.pins.values() if getattr(p, cap) and p.worst() != "error"]
    if not pins:
        return f" (the {board.chip} has none)"
    return f" (these do: {_ranges(pins)})"


def _ranges(nums: Sequence[int]) -> str:
    nums = sorted(nums)
    parts: list[str] = []
    i = 0
    while i < len(nums):
        j = i
        while j + 1 < len(nums) and nums[j + 1] == nums[j] + 1:
            j += 1
        parts.append(str(nums[i]) if i == j else f"{nums[i]}-{nums[j]}")
        i = j + 1
    return ", ".join(parts)


def use_at(analysis: Analysis, pos: int) -> Use | None:
    """The use whose pin expression covers ``pos`` (hover)."""
    starts = [u.start for u in analysis.uses]
    i = bisect_right(starts, pos) - 1
    if i >= 0 and analysis.uses[i].start <= pos <= analysis.uses[i].end:
        return analysis.uses[i]
    return None
