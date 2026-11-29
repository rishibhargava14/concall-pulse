"""Light-weight understanding of a transcript: is it one, which quarter, which date."""
from __future__ import annotations

import re
from datetime import date, datetime
from typing import Optional

# "Name:" or "Name - Company:" at the start of a paragraph.
_SPEAKER = re.compile(
    r"^(?P<who>[A-Z][A-Za-z.'’\-]*(?:\s+[A-Za-z.'’\-&]+){0,6}?)\s*(?:[-–—]\s*[^:\n]{2,70})?:\s"
)
_NOT_SPEAKERS = {
    "note", "notes", "disclaimer", "date", "time", "subject", "venue", "source", "ref", "re", "to",
    "from", "sub", "symbol", "scrip code", "attention", "dear sirs", "dear sir", "regards", "encl",
}


def count_speaker_turns(text: str) -> int:
    n = 0
    for para in text.split("\n\n"):
        m = _SPEAKER.match(para)
        if m and m.group("who").strip().lower() not in _NOT_SPEAKERS:
            n += 1
    return n


def looks_like_transcript(text: str) -> bool:
    """Reject intimation letters, presentations etc. that were filed under the same heading."""
    lowered = text.lower()
    return count_speaker_turns(text) >= 6 or ("moderator" in lowered and "question" in lowered)


# -- quarter -------------------------------------------------------------------------
_Q_FY = re.compile(
    r"\bQ\s?([1-4])\s*[-/]?\s*(?:FY|F\.Y\.?)\s*[-']?\s*(\d{2,4})(?:\s*[-–/]\s*(\d{2,4}))?", re.I
)
_ORD = {"first": 1, "second": 2, "third": 3, "fourth": 4}
_Q_WORD = re.compile(
    r"\b(first|second|third|fourth)\s+quarter[^.\n]{0,40}?(?:FY|fiscal\s+year|financial\s+year)\s*[-']?\s*(\d{2,4})(?:\s*[-–/]\s*(\d{2,4}))?",
    re.I,
)
_MONTHS = {m: i for i, m in enumerate(
    ["january", "february", "march", "april", "may", "june", "july", "august", "september",
     "october", "november", "december"], start=1)}
_QUARTER_ENDED = re.compile(
    r"quarter\s+ended\s+(?:on\s+)?(?:(\d{1,2})(?:st|nd|rd|th)?[\s,]+)?([A-Za-z]+)[\s,]+(?:(\d{1,2})[\s,]+)?(\d{4})", re.I
)


def _fy_label(q: int, y1: str, y2: Optional[str]) -> str:
    year = (y2 or y1)[-2:]
    return f"Q{q} FY{year}"


def infer_quarter(*texts: str) -> Optional[str]:
    """Find a label like "Q1 FY26" in headline/body text. Returns None if nothing matches."""
    for text in texts:
        if not text:
            continue
        m = _Q_FY.search(text)
        if m:
            return _fy_label(int(m.group(1)), m.group(2), m.group(3))
        m = _Q_WORD.search(text)
        if m:
            return _fy_label(_ORD[m.group(1).lower()], m.group(2), m.group(3))
        m = _QUARTER_ENDED.search(text)
        if m and m.group(2).lower() in _MONTHS:
            month, year = _MONTHS[m.group(2).lower()], int(m.group(4))
            q = {6: 1, 9: 2, 12: 3, 3: 4}.get(month)
            if q:
                return f"Q{q} FY{str(year + (0 if month == 3 else 1))[-2:]}"
    return None


def quarter_from_call_date(d: date) -> str:
    """Fallback. Indian FY runs Apr-Mar and results calls follow the quarter, so a July call is Q1."""
    if d.month in (7, 8, 9):
        q, fy = 1, d.year + 1
    elif d.month in (10, 11, 12):
        q, fy = 2, d.year + 1
    elif d.month in (1, 2, 3):
        q, fy = 3, d.year
    else:
        q, fy = 4, d.year
    return f"Q{q} FY{str(fy)[-2:]}"


# -- call date -----------------------------------------------------------------------
_DMY = re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)?[\s,\-]+([A-Za-z]{3,9})\.?[\s,\-]+(\d{4})\b")
_MDY = re.compile(r"\b([A-Za-z]{3,9})\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})\b")


def _month(name: str) -> Optional[int]:
    n = name.lower()
    for full, i in _MONTHS.items():
        if n in (full, full[:3]) or (n == "sept" and i == 9):
            return i
    return None


def infer_call_date(text: str, today: Optional[date] = None) -> Optional[date]:
    """First plausible date in the opening of the transcript that is not a period-end date."""
    today = today or date.today()
    head = text[:4000]
    found: list[tuple[int, date]] = []
    for rx, order in ((_DMY, "dmy"), (_MDY, "mdy")):
        for m in rx.finditer(head):
            if order == "dmy":
                day, mon, year = int(m.group(1)), _month(m.group(2)), int(m.group(3))
            else:
                mon, day, year = _month(m.group(1)), int(m.group(2)), int(m.group(3))
            if not mon:
                continue
            context = head[max(0, m.start() - 30): m.start()].lower()
            if "ended" in context or "ending" in context:
                continue
            try:
                d = date(year, mon, day)
            except ValueError:
                continue
            if 2015 <= d.year <= today.year + 1 and d <= today:
                found.append((m.start(), d))
    return min(found)[1] if found else None


def to_date(value: Optional[datetime | date]) -> Optional[date]:
    return value.date() if isinstance(value, datetime) else value
