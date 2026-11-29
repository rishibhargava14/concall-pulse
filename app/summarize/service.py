"""Map-reduce summariser.

  map     each chunk -> structured facts, every fact with a verbatim quote
  verify  drop facts whose quote is not in the chunk or whose numbers are not in the chunk
  merge   dedupe across chunks (chunks overlap), rank by importance, cap per section
  reduce  one small call over the verified facts -> TL;DR + tone (numbers re-checked)

Because the reduce step never sees the raw transcript, it cannot invent facts from it,
and the final document is assembled in code from verified pieces.
"""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import date
from typing import Any, Optional

from ..extract.pdf import ExtractedDoc
from ..models import QA, Item, Metric, Quality, Segment, SourceRef, Summary, Tone
from .chunking import chunk_text
from .grounding import SourceIndex, jaccard, numbers
from .llm import JSONModel, LLMError
from .prompts import MAP_SYSTEM, MAP_USER, REDUCE_SYSTEM, REDUCE_USER

log = logging.getLogger(__name__)

LIMITS = {
    "management_commentary": 8,
    "guidance": 8,
    "segment_performance": 8,
    "key_metrics": 15,
    "notable_qa": 8,
    "risks": 8,
}
SECTIONS = tuple(LIMITS)
SIMILARITY = 0.6


@dataclass
class CallMeta:
    filing_id: str
    company: str
    symbol: str
    scrip_code: str
    quarter: Optional[str]
    call_date: Optional[date]
    source: str
    source_url: str
    sources: list[SourceRef]


class Summarizer:
    def __init__(self, llm: JSONModel, chunk_chars: int, overlap: int, concurrency: int = 2):
        self.llm = llm
        self.chunk_chars = chunk_chars
        self.overlap = overlap
        self.concurrency = concurrency

    async def summarize(self, doc: ExtractedDoc, meta: CallMeta) -> Summary:
        chunks = chunk_text(doc.text, self.chunk_chars, self.overlap)
        sem = asyncio.Semaphore(self.concurrency)
        results = await asyncio.gather(
            *(self._map_chunk(i, c, len(chunks), meta, sem) for i, c in enumerate(chunks, 1)),
            return_exceptions=True,
        )

        merged: dict[str, list[dict]] = {s: [] for s in SECTIONS}
        failed = dropped = kept = 0
        for res in results:
            if isinstance(res, Exception):
                failed += 1
                log.warning("%s: chunk failed: %s", meta.filing_id, res)
                continue
            facts, n_dropped = res
            dropped += n_dropped
            for section, items in facts.items():
                merged[section].extend(items)
        if failed == len(chunks):
            raise LLMError(f"all {len(chunks)} chunks failed")

        final = {s: _dedupe(s, merged[s]) for s in SECTIONS}
        kept = sum(len(v) for v in final.values())

        full_index = SourceIndex(doc.text)
        tldr, tone = await self._reduce(final, meta, full_index)

        return Summary(
            filing_id=meta.filing_id,
            company=meta.company,
            scrip_code=meta.scrip_code,
            nse_symbol=meta.symbol,
            quarter=meta.quarter,
            call_date=meta.call_date.isoformat() if meta.call_date else None,
            source=meta.source,
            source_url=meta.source_url,
            sources=meta.sources,
            tldr=tldr,
            management_commentary=[Item(**_pick(i, "text", "evidence")) for i in final["management_commentary"]],
            guidance=[Item(**_pick(i, "text", "evidence")) for i in final["guidance"]],
            segment_performance=[Segment(**_pick(i, "segment", "notes", "evidence")) for i in final["segment_performance"]],
            key_metrics=[Metric(**_pick(i, "metric", "value", "context", "evidence")) for i in final["key_metrics"]],
            notable_qa=[QA(**_pick(i, "question", "answer", "asked_by", "evidence")) for i in final["notable_qa"]],
            risks=[Item(**_pick(i, "text", "evidence")) for i in final["risks"]],
            tone=tone,
            quality=Quality(
                model=self.llm.model,
                pages=doc.pages,
                ocr_used=doc.ocr_used,
                transcript_chars=len(doc.text),
                chunks=len(chunks),
                chunks_failed=failed,
                facts_kept=kept,
                facts_dropped=dropped,
                partial=failed > 0 or tone is None,
            ),
        )

    # -- map -----------------------------------------------------------------------
    async def _map_chunk(self, i: int, chunk: str, n: int, meta: CallMeta, sem: asyncio.Semaphore):
        prompt = MAP_USER.format(
            company=meta.company, symbol=meta.symbol, quarter=meta.quarter or "unknown quarter", i=i, n=n, chunk=chunk
        )
        async with sem:
            raw = await self.llm.json_chat(MAP_SYSTEM, prompt)
        index = SourceIndex(chunk)
        facts: dict[str, list[dict]] = {}
        dropped = 0
        for section in SECTIONS:
            facts[section] = []
            for item in _as_list(raw.get(section)):
                clean = _verify(section, item, index)
                if clean is None:
                    dropped += 1
                else:
                    facts[section].append(clean)
        return facts, dropped

    # -- reduce --------------------------------------------------------------------
    async def _reduce(self, final: dict[str, list[dict]], meta: CallMeta, index: SourceIndex):
        facts_text = _facts_for_prompt(final)
        if not facts_text:
            return [], None
        prompt = REDUCE_USER.format(
            company=meta.company, symbol=meta.symbol, quarter=meta.quarter or "unknown quarter", facts=facts_text
        )
        allowed = numbers(facts_text) | index.numbers
        for _ in range(2):
            try:
                raw = await self.llm.json_chat(REDUCE_SYSTEM, prompt, max_tokens=1024)
            except LLMError as exc:
                log.warning("%s: reduce failed: %s", meta.filing_id, exc)
                break
            tldr = [str(x).strip() for x in _as_list(raw.get("tldr")) if str(x).strip()][:5]
            if tldr and all(numbers(line) <= allowed for line in tldr):
                return tldr, _tone(raw.get("tone"))
            log.warning("%s: TL;DR contained ungrounded numbers; retrying", meta.filing_id)
        return _fallback_tldr(final), None


# -- helpers --------------------------------------------------------------------------
def _as_list(value: Any) -> list:
    return value if isinstance(value, list) else []


def _pick(d: dict, *keys: str) -> dict:
    return {k: d.get(k) if d.get(k) is not None else ("" if k != "asked_by" else None) for k in keys}


def _s(value: Any) -> str:
    return str(value).strip() if value is not None else ""


def _importance(value: Any) -> int:
    try:
        return max(1, min(5, int(value)))
    except (TypeError, ValueError):
        return 3


def _verify(section: str, item: Any, index: SourceIndex) -> Optional[dict]:
    """Return a cleaned fact if it is grounded in `index`, else None."""
    if not isinstance(item, dict):
        return None
    evidence = _s(item.get("evidence"))
    if not index.quote_ok(evidence):
        return None
    out: dict[str, Any] = {"evidence": evidence, "importance": _importance(item.get("importance"))}

    if section in ("management_commentary", "guidance", "risks"):
        out["text"] = _s(item.get("text"))
        claims = [out["text"]]
        required = ["text"]
    elif section == "segment_performance":
        out["segment"], out["notes"] = _s(item.get("segment")), _s(item.get("notes"))
        claims, required = [out["notes"]], ["segment", "notes"]
    elif section == "key_metrics":
        out["metric"], out["value"], out["context"] = _s(item.get("metric")), _s(item.get("value")), _s(item.get("context"))
        claims, required = [out["value"], out["context"]], ["metric", "value"]
    else:  # notable_qa
        out["question"], out["answer"] = _s(item.get("question")), _s(item.get("answer"))
        asked = _s(item.get("asked_by"))
        out["asked_by"] = asked if asked and asked.lower() not in ("null", "none", "unknown") and index.name_ok(asked) else None
        claims, required = [out["question"], out["answer"]], ["question", "answer"]

    if any(not out[k] for k in required):
        return None
    if not index.numbers_ok(*claims):
        return None
    return out


def _key(section: str, d: dict) -> str:
    if section == "key_metrics":
        return f"{d['metric']} {d['value']}"
    if section == "notable_qa":
        return d["question"]
    if section == "segment_performance":
        return f"{d['segment']} {d['notes']}"
    return d["text"]


def _dedupe(section: str, items: list[dict]) -> list[dict]:
    ranked = sorted(enumerate(items), key=lambda p: (-p[1]["importance"], p[0]))
    kept: list[dict] = []
    for _, item in ranked:
        k = _key(section, item)
        if any(jaccard(k, _key(section, other)) >= SIMILARITY for other in kept):
            continue
        kept.append(item)
        if len(kept) >= LIMITS[section]:
            break
    return kept


def _facts_for_prompt(final: dict[str, list[dict]]) -> str:
    lines: list[str] = []
    for section in SECTIONS:
        for d in final[section]:
            if section == "key_metrics":
                body = f"{d['metric']}: {d['value']} ({d['context']})"
            elif section == "notable_qa":
                body = f"Q: {d['question']} A: {d['answer']}"
            elif section == "segment_performance":
                body = f"{d['segment']}: {d['notes']}"
            else:
                body = d["text"]
            lines.append(f"[{section}] {body}")
    return "\n".join(lines)


def _tone(raw: Any) -> Optional[Tone]:
    if not isinstance(raw, dict):
        return None
    label = _s(raw.get("label")).lower()
    try:
        score = max(-1.0, min(1.0, float(raw.get("score"))))
    except (TypeError, ValueError):
        return None
    if label not in ("positive", "neutral", "cautious", "negative"):
        return None
    return Tone(label=label, score=score, rationale=_s(raw.get("rationale")))


def _fallback_tldr(final: dict[str, list[dict]]) -> list[str]:
    pool = final["guidance"] + final["management_commentary"]
    pool.sort(key=lambda d: -d["importance"])
    return [d["text"] for d in pool[:3]]
