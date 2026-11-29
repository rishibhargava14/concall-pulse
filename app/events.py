"""In-process pub/sub that feeds the WebSocket endpoint."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Optional


def make_event(type_: str, symbol: Optional[str] = None, **data: Any) -> dict[str, Any]:
    return {"type": type_, "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"), "symbol": symbol, "data": data}


@dataclass(eq=False)
class Subscriber:
    symbols: Optional[set[str]] = None
    types: Optional[set[str]] = None
    queue: asyncio.Queue = field(default_factory=lambda: asyncio.Queue(maxsize=200))
    overflowed: bool = False

    def wants(self, event: dict[str, Any]) -> bool:
        if self.types and event["type"] not in self.types:
            return False
        if self.symbols and event.get("symbol") and event["symbol"] not in self.symbols:
            return False
        return True


class Hub:
    """Fan-out with a bounded queue per subscriber, so one slow consumer cannot stall the pipeline."""

    def __init__(self) -> None:
        self._subs: set[Subscriber] = set()

    def subscribe(self, symbols=None, types=None) -> Subscriber:
        sub = Subscriber(symbols=symbols or None, types=types or None)
        self._subs.add(sub)
        return sub

    def unsubscribe(self, sub: Subscriber) -> None:
        self._subs.discard(sub)

    def publish(self, event: dict[str, Any]) -> None:
        for sub in list(self._subs):
            if not sub.wants(event):
                continue
            try:
                sub.queue.put_nowait(event)
            except asyncio.QueueFull:
                sub.overflowed = True

    @property
    def size(self) -> int:
        return len(self._subs)
