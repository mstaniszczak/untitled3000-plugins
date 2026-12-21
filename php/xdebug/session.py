"""What the bridge keeps for one Xdebug connection (one script run or web request)."""

from __future__ import annotations

import asyncio
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field

from . import dbgp
from .dap import DapFailure


@dataclass(frozen=True, slots=True)
class LineBreakpoint:
    id: int
    line: int  # 1-based
    condition: str = ""
    hit_condition: str = ""
    log_message: str = ""


@dataclass(eq=False)
class Connection:
    """One Xdebug connection = one DAP thread."""

    id: int
    writer: asyncio.StreamWriter
    name: str = ""
    state: str = "starting"  # starting | running | break | ended
    entry: bool = False  # the first stop is "entry"
    transaction: int = 0
    pending: dict[int, asyncio.Future[ET.Element]] = field(default_factory=dict)
    # path key -> (the breakpoints sent, the Xdebug ids they got)
    applied: dict[str, tuple[tuple[LineBreakpoint, ...], list[str]]] = field(default_factory=dict)
    applied_filters: dict[str, str] = field(default_factory=dict)  # filter -> Xdebug id
    dap_ids: dict[str, int] = field(default_factory=dict)  # Xdebug breakpoint id -> DAP id
    exception: tuple[str, str] | None = None  # (class / kind, message) of the current stop
    sync_lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    async def send(
        self, name: str, args: dict[str, object] | None = None, data: str = ""
    ) -> ET.Element:
        if self.state == "ended":
            raise DapFailure("the script has ended")
        self.transaction += 1
        fut: asyncio.Future[ET.Element] = asyncio.get_running_loop().create_future()
        self.pending[self.transaction] = fut
        try:
            self.writer.write(dbgp.command(name, self.transaction, args, data))
        except (OSError, RuntimeError):
            self.pending.pop(self.transaction, None)
            raise DapFailure("the script has ended") from None
        return dbgp.check(await fut)

    def fail_pending(self) -> None:
        for fut in self.pending.values():
            if not fut.done():
                fut.set_exception(DapFailure("the script has ended"))
        self.pending.clear()
