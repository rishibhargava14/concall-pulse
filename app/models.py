"""Output schema.

It extends the example schema from the brief in three ways (rationale in the README):
  * every claim carries an `evidence` quote that was checked against the transcript,
  * a `tone` block (the optional sentiment bonus),
  * a `quality` block so downstream consumers can see how much was dropped or failed.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal, Optional

from pydantic import BaseModel, Field


class Item(BaseModel):
    text: str
    evidence: str = ""


class Segment(BaseModel):
    segment: str
    notes: str
    evidence: str = ""


class Metric(BaseModel):
    metric: str
    value: str
    context: str = ""
    evidence: str = ""


class QA(BaseModel):
    question: str
    answer: str
    asked_by: Optional[str] = None
    evidence: str = ""


class Tone(BaseModel):
    label: Literal["positive", "neutral", "cautious", "negative"]
    score: float = Field(ge=-1, le=1)
    rationale: str


class SourceRef(BaseModel):
    exchange: str
    url: str
    filing_id: str


class Quality(BaseModel):
    model: str
    pages: int
    ocr_used: bool = False
    transcript_chars: int
    chunks: int
    chunks_failed: int = 0
    facts_kept: int = 0
    facts_dropped: int = 0
    partial: bool = False


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Summary(BaseModel):
    schema_version: str = "2.0"
    filing_id: str
    company: str
    scrip_code: str
    nse_symbol: str
    quarter: Optional[str] = None
    call_date: Optional[str] = None
    source: str
    source_url: str
    sources: list[SourceRef] = Field(default_factory=list)
    tldr: list[str] = Field(default_factory=list)
    management_commentary: list[Item] = Field(default_factory=list)
    guidance: list[Item] = Field(default_factory=list)
    segment_performance: list[Segment] = Field(default_factory=list)
    key_metrics: list[Metric] = Field(default_factory=list)
    notable_qa: list[QA] = Field(default_factory=list)
    risks: list[Item] = Field(default_factory=list)
    tone: Optional[Tone] = None
    quality: Quality
    generated_at: str = Field(default_factory=_now)
