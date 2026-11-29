from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Optional


@dataclass(frozen=True)
class Announcement:
    """One row from an exchange announcement feed, normalised across NSE and BSE."""

    source: str                      # "NSE" | "BSE"
    source_id: str                   # id unique within the exchange
    symbol: str                      # NSE symbol of the watchlist company
    scrip_code: str
    company: str
    subject: str                     # headline / description
    details: str                     # free text that usually names the attachment
    category: str
    attachment_urls: tuple[str, ...]  # candidates, tried in order
    filed_at: Optional[datetime]

    @property
    def filing_id(self) -> str:
        return f"{self.source}:{self.source_id}"

    @property
    def blob(self) -> str:
        return " ".join(p for p in (self.category, self.subject, self.details) if p)
