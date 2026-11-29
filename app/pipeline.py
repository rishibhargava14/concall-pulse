"""Stages 2 and 3 for one filing: download -> extract -> summarise -> store -> publish."""
from __future__ import annotations

import asyncio
import hashlib
import logging
import re
from typing import Callable

from .config import Settings
from .events import make_event
from .extract.pdf import ExtractionError, extract_pdf
from .extract.transcript import infer_call_date, infer_quarter, looks_like_transcript, quarter_from_call_date, to_date
from .ingest.http import FetchError
from .ingest.source import Source
from .models import SourceRef
from .store import TERMINAL, Store
from .summarize.llm import LLMError
from .summarize.markdown import render_markdown
from .summarize.service import CallMeta, Summarizer

log = logging.getLogger(__name__)


class Processor:
    def __init__(self, settings: Settings, store: Store, sources: dict[str, Source], summarizer: Summarizer, publish: Callable[[dict], None]):
        self.s = settings
        self.store = store
        self.sources = sources
        self.summarizer = summarizer
        self.publish = publish

    async def process(self, filing_id: str) -> None:
        filing = self.store.get_filing(filing_id)
        if not filing or filing["status"] in TERMINAL:
            return
        symbol = filing["symbol"]
        self.store.update_filing(filing_id, status="processing", error=None)
        self.store.bump_attempts(filing_id)
        self.publish(make_event("filing.processing", symbol, filing_id=filing_id, headline=filing["headline"]))
        try:
            await self._run(filing)
        except (FetchError, LLMError, ExtractionError) as exc:
            self._fail(filing_id, symbol, str(exc))
        except Exception as exc:  # a bug must park this filing, not kill the worker
            log.exception("unexpected error processing %s", filing_id)
            self._fail(filing_id, symbol, f"internal error: {type(exc).__name__}: {exc}")

    def _fail(self, filing_id: str, symbol: str, error: str) -> None:
        log.warning("%s failed: %s", filing_id, error)
        self.store.update_filing(filing_id, status="failed", error=error[:500])
        self.publish(make_event("filing.failed", symbol, filing_id=filing_id, error=error[:500]))

    async def _run(self, filing: dict) -> None:
        filing_id, symbol = filing["id"], filing["symbol"]
        urls = tuple(u for u in (filing["attachment_urls"] or "").split("\n") if u)

        # 1. download (cached on disk by filing id, so retries and restarts don't re-hit the exchange)
        pdf_path = self.s.filings_dir / f"{filing_id.replace(':', '_')}.pdf"
        if pdf_path.exists():
            data = pdf_path.read_bytes()
        else:
            data = await self.sources[filing["source"]].download(urls)
            pdf_path.write_bytes(data)
        self.store.update_filing(filing_id, file_sha=hashlib.sha256(data).hexdigest())

        # 2. extract
        doc = await asyncio.to_thread(extract_pdf, data)
        if not looks_like_transcript(doc.text):
            self.store.update_filing(filing_id, status="skipped", error="document is not a call transcript")
            self.publish(make_event("filing.skipped", symbol, filing_id=filing_id, reason="not a transcript"))
            return
        (self.s.text_dir / f"{filing_id.replace(':', '_')}.txt").write_text(doc.text, encoding="utf-8")

        # 3. de-duplicate: the same call is usually filed on both exchanges
        text_sha = _text_fingerprint(doc.text)
        self.store.update_filing(filing_id, text_sha=text_sha)
        original = self.store.find_done_by_text_sha(text_sha, exclude_id=filing_id)
        if original:
            self._merge_duplicate(filing, original)
            return

        # 4. summarise
        filed = to_date(_parse_iso(filing["filed_at"]))
        call_date = infer_call_date(doc.text) or filed
        quarter = infer_quarter(filing["headline"] or "", doc.text[:6000]) or (quarter_from_call_date(call_date) if call_date else None)
        meta = CallMeta(
            filing_id=filing_id,
            company=filing["company"],
            symbol=symbol,
            scrip_code=filing["scrip_code"] or "",
            quarter=quarter,
            call_date=call_date,
            source=filing["source"],
            source_url=urls[0] if urls else "",
            sources=[SourceRef(exchange=filing["source"], url=urls[0] if urls else "", filing_id=filing_id)],
        )
        summary = await self.summarizer.summarize(doc, meta)

        # 5. store + publish
        self.store.save_summary(summary, render_markdown(summary))
        self.store.update_filing(filing_id, status="done", error=None)
        self.publish(make_event("summary.created", symbol, **summary.model_dump(mode="json")))
        log.info("%s summarised (%d facts kept, %d dropped)", filing_id, summary.quality.facts_kept, summary.quality.facts_dropped)

    def _merge_duplicate(self, filing: dict, original_id: str) -> None:
        """Same transcript seen on the other exchange: record the extra source on the existing summary."""
        from .models import Summary

        row = self.store.get_summary(original_id)
        if row:
            summary = Summary.model_validate_json(row["json"])
            urls = (filing["attachment_urls"] or "").split("\n")
            if not any(r.filing_id == filing["id"] for r in summary.sources):
                summary.sources.append(SourceRef(exchange=filing["source"], url=urls[0], filing_id=filing["id"]))
                self.store.save_summary(summary, render_markdown(summary))
        self.store.update_filing(filing["id"], status="duplicate", duplicate_of=original_id)
        self.publish(make_event("filing.duplicate", filing["symbol"], filing_id=filing["id"], duplicate_of=original_id))


def _text_fingerprint(text: str) -> str:
    """Hash of the opening of the transcript with case/punctuation/whitespace stripped.

    Two exchanges often carry byte-different PDFs of the same document (re-saved, re-stamped),
    so the file hash alone misses duplicates; the text almost never differs.
    """
    normalised = re.sub(r"[^a-z0-9]+", "", text[:20000].lower())
    return hashlib.sha256(normalised.encode()).hexdigest()


def _parse_iso(value: str | None):
    from datetime import datetime

    try:
        return datetime.fromisoformat(value) if value else None
    except ValueError:
        return None
