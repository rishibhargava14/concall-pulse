from __future__ import annotations

import asyncio
import json
import secrets
from typing import Optional

from fastapi import APIRouter, BackgroundTasks, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel

from .events import make_event

router = APIRouter()
PING_EVERY = 25


class BackfillRequest(BaseModel):
    symbol: str
    days: int = 365


def _rt(request: Request):
    return request.app.state.runtime


def _brief(row: dict) -> dict:
    s = json.loads(row["json"])
    return {
        "filing_id": s["filing_id"], "symbol": s["nse_symbol"], "company": s["company"],
        "quarter": s["quarter"], "call_date": s["call_date"], "tone": s["tone"],
        "tldr": s["tldr"], "generated_at": s["generated_at"],
    }


@router.get("/api/health")
async def health(request: Request):
    rt = _rt(request)
    return {"ok": True, "subscribers": rt.hub.size, "last_scan": rt.watcher.last_scan, "queue": rt.queue.qsize(), "filings": rt.store.status_counts()}


@router.get("/api/companies")
async def companies(request: Request):
    rt = _rt(request)
    done, pending = rt.store.summary_counts(), rt.store.pending_counts()
    out = []
    for c in rt.companies:
        latest = rt.store.list_summaries(c.symbol, limit=1)
        out.append({
            "symbol": c.symbol, "name": c.name, "sector": c.sector, "scrip_code": c.scrip_code,
            "summaries": done.get(c.symbol, 0), "pending": pending.get(c.symbol, 0),
            "latest": _brief(latest[0]) if latest else None,
        })
    return out


@router.get("/api/summaries")
async def summaries(request: Request, symbol: Optional[str] = None, limit: int = Query(50, le=200)):
    return [_brief(r) for r in _rt(request).store.list_summaries(symbol, limit)]


@router.get("/api/summaries/{filing_id}")
async def summary(request: Request, filing_id: str):
    row = _rt(request).store.get_summary(filing_id)
    if not row:
        raise HTTPException(404, "no summary for that filing")
    return json.loads(row["json"])


@router.get("/api/summaries/{filing_id}/markdown", response_class=PlainTextResponse)
async def summary_markdown(request: Request, filing_id: str):
    row = _rt(request).store.get_summary(filing_id)
    if not row:
        raise HTTPException(404, "no summary for that filing")
    return PlainTextResponse(row["markdown"], media_type="text/markdown; charset=utf-8")


@router.get("/api/filings")
async def filings(request: Request, symbol: Optional[str] = None, status: Optional[str] = None, limit: int = Query(100, le=500)):
    rows = _rt(request).store.list_filings(symbol, status, limit)
    return [{k: v for k, v in r.items() if k != "attachment_urls"} for r in rows]


@router.post("/api/backfill", status_code=202)
async def backfill(request: Request, body: BackfillRequest, background: BackgroundTasks):
    """Pull historical concalls for one watchlist company on demand."""
    rt = _rt(request)
    company = next((c for c in rt.companies if c.symbol == body.symbol.upper()), None)
    if not company:
        raise HTTPException(404, f"{body.symbol} is not in the watchlist")
    background.add_task(rt.watcher.scan, min(max(body.days, 1), 1500), [company])
    return {"accepted": True, "symbol": company.symbol, "days": body.days}


@router.websocket("/ws")
async def ws_feed(
    ws: WebSocket,
    symbols: Optional[str] = None,
    types: Optional[str] = None,
    replay: int = 0,
    token: Optional[str] = None,
):
    """Live feed. Query params: symbols=TCS,INFY  types=summary.created  replay=N (last N summaries first)."""
    rt = ws.app.state.runtime
    required = rt.settings.ws_token
    if required and not secrets.compare_digest(token or "", required):
        await ws.close(code=4401)
        return
    await ws.accept()
    sub = rt.hub.subscribe(
        symbols={s.strip().upper() for s in symbols.split(",") if s.strip()} if symbols else None,
        types={t.strip() for t in types.split(",") if t.strip()} if types else None,
    )
    try:
        await ws.send_json(make_event("hello", None, subscribers=rt.hub.size))
        if replay > 0:
            wanted = sub.symbols or [None]
            for sym in wanted:
                for row in reversed(rt.store.list_summaries(sym, limit=min(replay, 50))):
                    evt = make_event("summary.created", row["symbol"], **json.loads(row["json"]))
                    evt["replay"] = True
                    if sub.wants(evt):
                        await ws.send_json(evt)

        async def pump() -> None:
            while True:
                try:
                    event = await asyncio.wait_for(sub.queue.get(), timeout=PING_EVERY)
                except asyncio.TimeoutError:
                    await ws.send_json({"type": "ping"})
                    continue
                if sub.overflowed:
                    await ws.close(code=1013, reason="consumer too slow")
                    return
                await ws.send_json(event)

        pump_task = asyncio.create_task(pump())
        try:
            while True:
                msg = await ws.receive_text()  # clients may send "ping"; mainly detects disconnects
                if msg.strip().lower() == "ping":
                    await ws.send_json({"type": "pong"})
        finally:
            pump_task.cancel()
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        rt.hub.unsubscribe(sub)
