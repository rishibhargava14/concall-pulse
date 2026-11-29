"""SQLite persistence: one `filings` row per exchange filing, one `summaries` row per summary.

A single connection guarded by a lock is plenty here: writes are tiny and infrequent
compared with the time spent downloading PDFs and waiting on the LLM.
"""
from __future__ import annotations

import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

from .ingest.types import Announcement
from .models import Summary

SCHEMA = """
CREATE TABLE IF NOT EXISTS filings (
    id            TEXT PRIMARY KEY,           -- "<exchange>:<source_id>"
    source        TEXT NOT NULL,
    source_id     TEXT NOT NULL,
    symbol        TEXT NOT NULL,
    scrip_code    TEXT,
    company       TEXT,
    headline      TEXT,
    kind          TEXT NOT NULL,
    attachment_urls TEXT,
    filed_at      TEXT,
    status        TEXT NOT NULL,
    error         TEXT,
    attempts      INTEGER NOT NULL DEFAULT 0,
    file_sha      TEXT,
    text_sha      TEXT,
    duplicate_of  TEXT,
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_filings_symbol ON filings(symbol, filed_at DESC);
CREATE INDEX IF NOT EXISTS idx_filings_text_sha ON filings(text_sha);

CREATE TABLE IF NOT EXISTS summaries (
    filing_id   TEXT PRIMARY KEY REFERENCES filings(id),
    symbol      TEXT NOT NULL,
    quarter     TEXT,
    call_date   TEXT,
    json        TEXT NOT NULL,
    markdown    TEXT NOT NULL,
    created_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_summaries_symbol ON summaries(symbol, call_date DESC);
"""

# queued -> processing -> done | duplicate | skipped | failed ; audio-only filings wait in awaiting_transcript
TERMINAL = ("done", "duplicate", "skipped")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Store:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._lock = threading.RLock()
        with self._lock:
            self._db.execute("PRAGMA journal_mode=WAL")
            self._db.executescript(SCHEMA)

    # -- helpers -----------------------------------------------------------------
    def _run(self, sql: str, params: tuple = ()) -> sqlite3.Cursor:
        with self._lock:
            cur = self._db.execute(sql, params)
            self._db.commit()
            return cur

    def _all(self, sql: str, params: tuple = ()) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(r) for r in self._db.execute(sql, params).fetchall()]

    def _one(self, sql: str, params: tuple = ()) -> Optional[dict[str, Any]]:
        rows = self._all(sql, params)
        return rows[0] if rows else None

    # -- filings -----------------------------------------------------------------
    def add_filing(self, a: Announcement, kind: str, status: str) -> bool:
        """Insert a newly discovered filing. Returns False if we have already seen it."""
        now = _now()
        cur = self._run(
            """INSERT OR IGNORE INTO filings
               (id, source, source_id, symbol, scrip_code, company, headline, kind,
                attachment_urls, filed_at, status, created_at, updated_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                a.filing_id, a.source, a.source_id, a.symbol, a.scrip_code, a.company,
                a.subject, kind, "\n".join(a.attachment_urls),
                a.filed_at.isoformat() if a.filed_at else None, status, now, now,
            ),
        )
        return cur.rowcount == 1

    def get_filing(self, filing_id: str) -> Optional[dict[str, Any]]:
        return self._one("SELECT * FROM filings WHERE id=?", (filing_id,))

    def update_filing(self, filing_id: str, **cols: Any) -> None:
        cols["updated_at"] = _now()
        names = ", ".join(f"{k}=?" for k in cols)
        self._run(f"UPDATE filings SET {names} WHERE id=?", (*cols.values(), filing_id))

    def bump_attempts(self, filing_id: str) -> None:
        self._run("UPDATE filings SET attempts=attempts+1, updated_at=? WHERE id=?", (_now(), filing_id))

    def list_filings(self, symbol: Optional[str] = None, status: Optional[str] = None, limit: int = 100):
        where, params = [], []
        if symbol:
            where.append("symbol=?")
            params.append(symbol.upper())
        if status:
            where.append("status=?")
            params.append(status)
        clause = f"WHERE {' AND '.join(where)}" if where else ""
        return self._all(
            f"SELECT * FROM filings {clause} ORDER BY COALESCE(filed_at, created_at) DESC LIMIT ?",
            (*params, limit),
        )

    def unfinished(self) -> list[str]:
        """Filings left queued/processing by a previous run (e.g. the process was killed)."""
        rows = self._all("SELECT id FROM filings WHERE status IN ('queued','processing') ORDER BY created_at")
        return [r["id"] for r in rows]

    def retryable(self, max_attempts: int, min_age_s: int = 300) -> list[str]:
        cutoff = (datetime.now(timezone.utc) - timedelta(seconds=min_age_s)).isoformat(timespec="seconds")
        rows = self._all(
            "SELECT id FROM filings WHERE status='failed' AND attempts<? AND updated_at<?",
            (max_attempts, cutoff),
        )
        return [r["id"] for r in rows]

    def find_done_by_text_sha(self, sha: str, exclude_id: str) -> Optional[str]:
        row = self._one(
            "SELECT id FROM filings WHERE text_sha=? AND status='done' AND id<>? LIMIT 1", (sha, exclude_id)
        )
        return row["id"] if row else None

    def status_counts(self) -> dict[str, int]:
        return {r["status"]: r["n"] for r in self._all("SELECT status, COUNT(*) n FROM filings GROUP BY status")}

    # -- summaries ---------------------------------------------------------------
    def save_summary(self, summary: Summary, markdown: str) -> None:
        self._run(
            """INSERT OR REPLACE INTO summaries
               (filing_id, symbol, quarter, call_date, json, markdown, created_at)
               VALUES (?,?,?,?,?,?,?)""",
            (
                summary.filing_id, summary.nse_symbol, summary.quarter, summary.call_date,
                summary.model_dump_json(), markdown, summary.generated_at,
            ),
        )

    def get_summary(self, filing_id: str) -> Optional[dict[str, Any]]:
        return self._one("SELECT * FROM summaries WHERE filing_id=?", (filing_id,))

    def list_summaries(self, symbol: Optional[str] = None, limit: int = 50) -> list[dict[str, Any]]:
        if symbol:
            return self._all(
                "SELECT * FROM summaries WHERE symbol=? ORDER BY call_date DESC, created_at DESC LIMIT ?",
                (symbol.upper(), limit),
            )
        return self._all("SELECT * FROM summaries ORDER BY created_at DESC LIMIT ?", (limit,))

    def summary_counts(self) -> dict[str, int]:
        return {r["symbol"]: r["n"] for r in self._all("SELECT symbol, COUNT(*) n FROM summaries GROUP BY symbol")}

    def pending_counts(self) -> dict[str, int]:
        rows = self._all(
            "SELECT symbol, COUNT(*) n FROM filings WHERE status IN ('queued','processing','awaiting_transcript') GROUP BY symbol"
        )
        return {r["symbol"]: r["n"] for r in rows}
