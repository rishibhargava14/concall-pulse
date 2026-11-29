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

API = "https://api.bseindia.com/BseIndiaAPI/api/AnnSubCategoryGetData/w"
ATTACH = "https://www.bseindia.com/xml-data/corpfiling"
MAX_PAGES = 10


def make_client(min_interval: float) -> ExchangeClient:
    return ExchangeClient(
        "BSE",
        headers={
            "Accept": "application/json, text/plain, */*",
            "Origin": "https://www.bseindia.com",
            "Referer": "https://www.bseindia.com/",
        },
        warmup_urls=["https://www.bseindia.com/"],
        min_interval=min_interval,
    )


class BSESource(Source):
    name = "BSE"
    download_headers = {"Referer": "https://www.bseindia.com/"}

    async def fetch(self, company: Company, start: date, end: date) -> list[Announcement]:
        out: list[Announcement] = []
        for page in range(1, MAX_PAGES + 1):
            params = {
                "pageno": page,
                "strCat": "-1",
                "subcategory": "-1",
                "strPrevDate": start.strftime("%Y%m%d"),
                "strToDate": end.strftime("%Y%m%d"),
                "strScrip": company.scrip_code,
                "strSearch": "P",
                "strType": "C",
            }
            data = await self.client.request(API, params=params, as_json=True)
            rows = data.get("Table", []) if isinstance(data, dict) else []
            out.extend(a for a in (self._parse(r, company) for r in rows) if a)
            total = _row_count(data)
            if not rows or (total is not None and len(out) >= total):
                break
        return out

    @staticmethod
    def _parse(row: dict[str, Any], company: Company) -> Announcement | None:
        news_id = str(row.get("NEWSID") or "").strip()
        if not news_id:
            return None
        attachment = (row.get("ATTACHMENTNAME") or "").strip()
        # Recent filings live under AttachLive; older ones are moved to AttachHis.
        urls = (f"{ATTACH}/AttachLive/{attachment}", f"{ATTACH}/AttachHis/{attachment}") if attachment else ()
        subject = (row.get("NEWSSUB") or row.get("HEADLINE") or "").strip()
        return Announcement(
            source="BSE",
            source_id=news_id,
            symbol=company.symbol,
            scrip_code=str(row.get("SCRIP_CD") or company.scrip_code),
            company=company.name,
            subject=subject,
            details=(row.get("HEADLINE") or "").strip(),
            category=" / ".join(p for p in (row.get("CATEGORYNAME"), row.get("SUBCATNAME")) if p),
            attachment_urls=urls,
            filed_at=parse_exchange_datetime(row.get("DissemDT") or row.get("NEWS_DT")),
        )


def _row_count(data: Any) -> int | None:
    try:
        return int(data["Table1"][0]["ROWCNT"])
    except (KeyError, IndexError, TypeError, ValueError):
        return None
