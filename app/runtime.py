"""Wires the stages together. Used by the server and by the CLI."""
from __future__ import annotations

import asyncio
import logging
from typing import Optional

from .config import Settings, load_watchlist
from .events import Hub
from .ingest import bse, nse
from .pipeline import Processor
from .store import Store
from .summarize.llm import LLMClient
from .summarize.service import Summarizer
from .watcher import Watcher

log = logging.getLogger(__name__)


class Runtime:
    def __init__(self, settings: Settings):
        settings.ensure_dirs()
        self.settings = settings
        self.companies = load_watchlist(settings.watchlist_path)
        self.store = Store(settings.db_path)
        self.hub = Hub()
        self.sources = {
            "NSE": nse.NSESource(nse.make_client(settings.request_interval)),
            "BSE": bse.BSESource(bse.make_client(settings.request_interval)),
        }
        self.llm = LLMClient(settings.llm_base_url, settings.llm_api_key, settings.llm_model, settings.llm_rpm)
        self.summarizer = Summarizer(self.llm, settings.chunk_chars, settings.chunk_overlap, settings.llm_concurrency)
        self.processor = Processor(settings, self.store, self.sources, self.summarizer, self.hub.publish)
        self.queue: asyncio.Queue[str] = asyncio.Queue()
        self._inflight: set[str] = set()
        self.watcher = Watcher(settings, self.companies, self.sources, self.store, self.enqueue, self.hub.publish)
        self._stop = asyncio.Event()
        self._tasks: list[asyncio.Task] = []

    async def enqueue(self, filing_id: str) -> None:
        if filing_id not in self._inflight:
            self._inflight.add(filing_id)
            await self.queue.put(filing_id)

    async def _worker(self) -> None:
        while True:
            filing_id = await self.queue.get()
            try:
                await self.processor.process(filing_id)
            finally:
                self._inflight.discard(filing_id)
                self.queue.task_done()

    async def start(self, watch: bool = True) -> None:
        if not self.settings.llm_api_key:
            log.warning("LLM_API_KEY is not set: filings will be fetched and extracted but summarising will fail")
        for filing_id in self.store.unfinished():  # pick up work a previous run left behind
            await self.enqueue(filing_id)
        self._tasks = [asyncio.create_task(self._worker()) for _ in range(self.settings.workers)]
        if watch:
            self._tasks.append(asyncio.create_task(self.watcher.run(self._stop)))

    async def stop(self) -> None:
        self._stop.set()
        for t in self._tasks:
            t.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        for src in self.sources.values():
            await src.aclose()
        await self.llm.aclose()

    async def drain(self) -> None:
        await self.queue.join()
