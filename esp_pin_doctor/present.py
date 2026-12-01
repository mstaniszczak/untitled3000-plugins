"""A pin as text: the hover's Markdown and the pinout pane's rows (plain JSON data)."""

from __future__ import annotations

from typing import Any

from .analyze import Use, resolve
from .boards import Board, PinInfo


def capabilities(info: PinInfo) -> list[str]:
    caps: list[str] = []
    if info.adc:
        caps.append(info.adc)
    if info.touch:
        caps.append(f"touch {info.touch}")
    if info.dac:
        caps.append(info.dac)
    if info.rtc:
        caps.append("RTC (deep-sleep wake)")
    caps.append("input only" if info.input_only else "in / out, PWM")
    if info.no_pull:
        caps.append("no pull-up / pull-down")
    return caps


def hover_markdown(use: Use, gpio: int | None, board: Board, uses: list[Use]) -> str:
    if use.role == "adc.id" and isinstance(use.pin, int) and use.pin in board.adc_internal:
        return f"**ADC({use.pin})** · {board.name}\n\n{board.adc_internal[use.pin].capitalize()}."
    if gpio is None:
        if isinstance(use.pin, str) and board.named.get(use.pin, 0) is None:
            return f'**Pin("{use.pin}")** · {board.name}\n\nNot a GPIO of the chip.'
        return f"**{use.label}** · {board.name}\n\nNot a pin of this board."
    info = board.pin(gpio)
    title = f"**GPIO {gpio}** · {board.name}"
    if isinstance(use.pin, str) or use.role == "adc.id":
        title += f" (`{use.pin}` → GPIO {gpio})"
    if info is None:
        return f"{title}\n\nThe {board.chip} has no GPIO {gpio}."
    lines = [title, "", " · ".join(capabilities(info))]
    marks = {"error": "⛔", "warning": "⚠️", "info": "💡"}
    lines += [f"- {marks[n.severity]} {n.text}" for n in info.notes]
    elsewhere = sorted({u.line + 1 for u in uses if u is not use and _same(u, gpio, board)})
    if elsewhere:
        lines.append("")
        lines.append("Also used on line " + ", ".join(map(str, elsewhere[:12])) + ".")
    return "\n".join(lines)


def _same(use: Use, gpio: int, board: Board) -> bool:
    return resolve(use, board) == gpio


def pane_rows(board: Board, uses: list[Use]) -> list[dict[str, Any]]:
    by_pin: dict[int, list[dict[str, Any]]] = {}
    for u in uses:
        g = resolve(u, board)
        if g is not None:
            by_pin.setdefault(g, []).append({"line": u.line, "role": u.role})
    rows = []
    for info in sorted(board.pins.values(), key=lambda p: p.gpio):
        rows.append(
            {
                "gpio": info.gpio,
                "caps": capabilities(info),
                "tags": [
                    {"tag": n.tag, "severity": n.severity}
                    for i, n in enumerate(info.notes)
                    if n.tag not in {m.tag for m in info.notes[:i]}
                ],
                "notes": [{"severity": n.severity, "text": n.text} for n in info.notes],
                "level": info.worst() or "ok",
                "adc": bool(info.adc),
                "touch": bool(info.touch),
                "dac": bool(info.dac),
                "uses": by_pin.get(info.gpio, []),
            }
        )
    return rows
