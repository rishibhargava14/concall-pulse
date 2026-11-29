"""Stage 1: keep polling NSE and BSE for the watchlist and queue new transcripts."""
from __future__ import annotations

import asyncio
import logging
from datetime import date, timedelta
from typing import Awaitable, Callable, Optional

from .config import Company, Settings
from .events import make_event
from .ingest.classify import Kind, classify
from .ingest.source import Source
from .store import Store

log = logging.getLogger(__name__)
MAX_BACKOFF = 600


class Watcher:
    def __init__(
        self,
        settings: Settings,
        companies: list[Company],
        sources: dict[str, Source],
        store: Store,
        enqueue: Callable[[str], Awaitable[None]],
        publish: Callable[[dict], None],
    ):
        self.s = settings
        self.companies = companies
        self.sources = sources
        self.store = store
        self.enqueue = enqueue
        self.publish = publish
        self.last_scan: Optional[str] = None

    async def run(self, stop: asyncio.Event) -> None:
        await self.scan(self.s.initial_lookback_days)
        interval = self.s.poll_interval
        while not stop.is_set():
            try:
                await asyncio.wait_for(stop.wait(), timeout=interval)
                return
            except asyncio.TimeoutError:
                pass
            ok = await self.scan(self.s.poll_lookback_days)
            # If both exchanges are failing, back off instead of hammering them.
            interval = self.s.poll_interval if ok else min(interval * 2, MAX_BACKOFF)

    async def scan(self, lookback_days: int, companies: Optional[list[Company]] = None) -> bool:
        """One pass over the watchlist. Returns True if at least one fetch worked."""
        end = date.today()
        start = end - timedelta(days=lookback_days)
        any_ok = False
        for company in companies or self.companies:
            results = await asyncio.gather(
                *(src.fetch(company, start, end) for src in self.sources.values()), return_exceptions=True
            )
            for src, result in zip(self.sources.values(), results):
                if isinstance(result, Exception):
                    log.warning("%s fetch for %s failed: %s", src.name, company.symbol, result)
                    continue
                any_ok = True
                for ann in result:
                    await self._register(ann)
        for filing_id in self.store.retryable(self.s.max_attempts):
            self.store.update_filing(filing_id, status="queued")
            await self.enqueue(filing_id)
        from datetime import datetime, timezone

        self.last_scan = datetime.now(timezone.utc).isoformat(timespec="seconds")
        return any_ok

    async def _register(self, ann) -> None:
        kind = classify(ann)
        if kind is Kind.OTHER:
            return
        status = "queued" if kind is Kind.TRANSCRIPT else "awaiting_transcript"
        if not self.store.add_filing(ann, kind.value, status):
            return  # already known (this is also how repeat polls stay idempotent)
        log.info("new %s on %s for %s: %s", kind.value, ann.source, ann.symbol, ann.subject[:80])
        self.publish(make_event("filing.discovered", ann.symbol, filing_id=ann.filing_id, kind=kind.value, source=ann.source, headline=ann.subject))
        if kind is Kind.TRANSCRIPT:
            await self.enqueue(ann.filing_id)
