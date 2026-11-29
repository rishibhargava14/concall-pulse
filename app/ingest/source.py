from __future__ import annotations

import io
import zipfile
from abc import ABC, abstractmethod
from datetime import date
from typing import Optional

from ..config import Company
from .http import ExchangeClient, FetchError, NotFoundError
from .types import Announcement


class Source(ABC):
    name: str
    download_headers: dict[str, str] = {}

    def __init__(self, client: ExchangeClient):
        self.client = client

    @abstractmethod
    async def fetch(self, company: Company, start: date, end: date) -> list[Announcement]:
        """All announcements for one company in [start, end]."""

    async def download(self, urls: tuple[str, ...] | list[str]) -> bytes:
        """Download the first working candidate URL and return PDF bytes."""
        errors: list[str] = []
        for url in urls:
            try:
                resp = await self.client.request(url, headers=self.download_headers)
            except (NotFoundError, FetchError) as exc:
                errors.append(str(exc))
                continue
            pdf = as_pdf(resp.content)
            if pdf:
                return pdf
            errors.append(f"{url}: not a PDF (starts with {resp.content[:8]!r})")
        raise FetchError("; ".join(errors) or "no attachment URL")

    async def aclose(self) -> None:
        await self.client.aclose()


def as_pdf(data: bytes) -> Optional[bytes]:
    """Return PDF bytes from a raw payload, unwrapping a zip if needed."""
    if data[:5] == b"%PDF-":
        return data
    if data[:2] == b"PK":
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as zf:
                for info in zf.infolist():
                    if info.filename.lower().endswith(".pdf"):
                        return zf.read(info)
        except zipfile.BadZipFile:
            return None
    return None
