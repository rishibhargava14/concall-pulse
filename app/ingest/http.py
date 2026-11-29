"""HTTP plumbing for the exchange sites.

NSE and BSE sit behind bot protection: requests without browser-like headers and
the cookies from a normal page visit are rejected (401/403) or answered with an HTML
challenge instead of JSON. This client handles that in one place:

  * browser-like headers and a cookie "warm-up" visit,
  * a minimum gap between requests (we are guests),
  * retries with exponential backoff + jitter, honouring Retry-After,
  * a session reset (fresh cookies) whenever we get blocked or a non-JSON body.
"""
from __future__ import annotations

import asyncio
import logging
import random
import time
from typing import Any, Optional

import httpx

log = logging.getLogger(__name__)

BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)


class FetchError(Exception):
    pass


class NotFoundError(FetchError):
    pass


class _Retry(Exception):
    def __init__(self, reason: str, retry_after: Optional[float] = None):
        super().__init__(reason)
        self.retry_after = retry_after


class ExchangeClient:
    def __init__(
        self,
        name: str,
        headers: dict[str, str],
        warmup_urls: list[str],
        min_interval: float = 1.5,
        timeout: float = 30.0,
        max_retries: int = 4,
    ):
        self.name = name
        self._headers = {
            "User-Agent": BROWSER_UA,
            "Accept-Language": "en-US,en;q=0.9",
            # No "br": httpx only decodes brotli when the extra package is installed.
            "Accept-Encoding": "gzip, deflate",
            **headers,
        }
        self._warmup_urls = warmup_urls
        self._min_interval = min_interval
        self._timeout = timeout
        self._max_retries = max_retries
        self._client: Optional[httpx.AsyncClient] = None
        self._gate = asyncio.Lock()
        self._last = 0.0

    async def _ensure(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                headers=self._headers, timeout=self._timeout, follow_redirects=True
            )
            for url in self._warmup_urls:
                try:
                    await self._throttle()
                    await self._client.get(url)
                except httpx.HTTPError as exc:
                    log.debug("%s warm-up %s failed: %s", self.name, url, exc)
        return self._client

    async def _reset(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def _throttle(self) -> None:
        async with self._gate:
            wait = self._min_interval - (time.monotonic() - self._last)
            if wait > 0:
                await asyncio.sleep(wait)
            self._last = time.monotonic()

    async def aclose(self) -> None:
        await self._reset()

    async def request(
        self,
        url: str,
        *,
        params: Optional[dict[str, Any]] = None,
        headers: Optional[dict[str, str]] = None,
        as_json: bool = False,
    ) -> Any:
        """GET `url`. Returns parsed JSON if `as_json`, else the httpx.Response."""
        reason = "unknown"
        for attempt in range(self._max_retries + 1):
            try:
                client = await self._ensure()
                await self._throttle()
                resp = await client.get(url, params=params, headers=headers)
                if resp.status_code == 404:
                    raise NotFoundError(f"404 {url}")
                if resp.status_code in (401, 403):
                    await self._reset()
                    raise _Retry(f"HTTP {resp.status_code} (blocked, resetting session)")
                if resp.status_code == 429 or resp.status_code >= 500:
                    raise _Retry(f"HTTP {resp.status_code}", _retry_after(resp))
                resp.raise_for_status()
                if as_json:
                    try:
                        return resp.json()
                    except ValueError:
                        await self._reset()
                        raise _Retry("non-JSON body (bot challenge?)")
                return resp
            except _Retry as exc:
                reason, delay = str(exc), exc.retry_after
            except httpx.TransportError as exc:
                reason, delay = f"{type(exc).__name__}: {exc}", None
            except httpx.HTTPStatusError as exc:
                raise FetchError(f"{exc.response.status_code} for {url}") from exc
            if attempt == self._max_retries:
                break
            delay = delay if delay is not None else min(30.0, 1.5 * 2**attempt) + random.uniform(0, 0.5)
            log.warning("%s: %s - retry %d/%d in %.1fs", self.name, reason, attempt + 1, self._max_retries, delay)
            await asyncio.sleep(delay)
        raise FetchError(f"{self.name}: giving up on {url}: {reason}")


def _retry_after(resp: httpx.Response) -> Optional[float]:
    value = resp.headers.get("Retry-After")
    try:
        return min(float(value), 120.0) if value else None
    except ValueError:
        return None
