from __future__ import annotations

import logging
from datetime import date
from typing import Any

from ..config import Company
from .dates import parse_exchange_datetime
from .http import ExchangeClient
from .source import Source
from .types import Announcement

log = logging.getLogger(__name__)

HOME = "https://www.nseindia.com"
API = f"{HOME}/api/corporate-announcements"


def make_client(min_interval: float) -> ExchangeClient:
    return ExchangeClient(
        "NSE",
        headers={
            "Accept": "application/json, text/plain, */*",
            "Referer": f"{HOME}/companies-listing/corporate-filings-announcements",
            "X-Requested-With": "XMLHttpRequest",
        },
        # The API answers 401/403 until the session has cookies from a normal page visit.
        warmup_urls=[HOME, f"{HOME}/companies-listing/corporate-filings-announcements"],
        min_interval=min_interval,
    )


class NSESource(Source):
    name = "NSE"

    async def fetch(self, company: Company, start: date, end: date) -> list[Announcement]:
        params = {
            "index": "equities",
            "symbol": company.symbol,
            "from_date": start.strftime("%d-%m-%Y"),
            "to_date": end.strftime("%d-%m-%Y"),
        }
        data = await self.client.request(API, params=params, as_json=True)
        rows = data if isinstance(data, list) else data.get("data", []) if isinstance(data, dict) else []
        return [a for a in (self._parse(r, company) for r in rows) if a]

    @staticmethod
    def _parse(row: dict[str, Any], company: Company) -> Announcement | None:
        url = (row.get("attchmntFile") or "").strip()
        filed = parse_exchange_datetime(row.get("an_dt") or row.get("sort_date") or row.get("dt"))
        source_id = str(row.get("seq_id") or "") or f"{company.symbol}-{row.get('an_dt')}-{url.rsplit('/', 1)[-1]}"
        if not source_id.strip("-"):
            return None
        return Announcement(
            source="NSE",
            source_id=source_id,
            symbol=company.symbol,
            scrip_code=company.scrip_code,
            company=company.name,
            subject=(row.get("desc") or "").strip(),
            details=(row.get("attchmntText") or "").strip(),
            category=(row.get("desc") or "").strip(),
            attachment_urls=(url,) if url.lower().startswith("http") else (),
            filed_at=filed,
        )
