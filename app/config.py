"""Runtime configuration. Everything tunable is an environment variable (see .env.example)."""
from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import yaml
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")


@dataclass(frozen=True)
class Company:
    name: str
    symbol: str
    scrip_code: str
    sector: str = ""


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    watchlist_path: Path
    host: str
    port: int
    poll_interval: int
    initial_lookback_days: int
    poll_lookback_days: int
    workers: int
    request_interval: float
    max_attempts: int
    llm_base_url: str
    llm_api_key: str
    llm_model: str
    llm_rpm: int
    llm_concurrency: int
    chunk_chars: int
    chunk_overlap: int
    ws_token: str

    @property
    def db_path(self) -> Path:
        return self.data_dir / "concalls.db"

    @property
    def filings_dir(self) -> Path:
        return self.data_dir / "filings"

    @property
    def text_dir(self) -> Path:
        return self.data_dir / "text"

    def ensure_dirs(self) -> None:
        for d in (self.data_dir, self.filings_dir, self.text_dir):
            d.mkdir(parents=True, exist_ok=True)


def _path(value: str) -> Path:
    p = Path(value)
    return p if p.is_absolute() else ROOT / p


def _env(name: str, default: str) -> str:
    return os.getenv(name, default).split("#", 1)[0].strip() or default


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings(
        data_dir=_path(_env("DATA_DIR", "data")),
        watchlist_path=_path(_env("WATCHLIST", "config/watchlist.yaml")),
        host=_env("HOST", "0.0.0.0"),
        port=int(_env("PORT", "8000")),
        poll_interval=int(_env("POLL_INTERVAL", "60")),
        initial_lookback_days=int(_env("INITIAL_LOOKBACK_DAYS", "100")),
        poll_lookback_days=int(_env("POLL_LOOKBACK_DAYS", "3")),
        workers=int(_env("WORKERS", "2")),
        request_interval=float(_env("EXCHANGE_REQUEST_INTERVAL", "1.5")),
        max_attempts=int(_env("MAX_ATTEMPTS", "3")),
        llm_base_url=_env("LLM_BASE_URL", "https://generativelanguage.googleapis.com/v1beta/openai").rstrip("/"),
        llm_api_key=os.getenv("LLM_API_KEY", "").strip(),
        llm_model=_env("LLM_MODEL", "gemini-2.5-flash"),
        llm_rpm=int(_env("LLM_RPM", "10")),
        llm_concurrency=int(_env("LLM_CONCURRENCY", "2")),
        chunk_chars=int(_env("CHUNK_CHARS", "24000")),
        chunk_overlap=int(_env("CHUNK_OVERLAP", "1500")),
        ws_token=os.getenv("WS_TOKEN", "").strip(),
    )


def load_watchlist(path: Path) -> list[Company]:
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    companies = [
        Company(
            name=str(c["name"]),
            symbol=str(c["symbol"]).upper(),
            scrip_code=str(c["scrip_code"]),
            sector=str(c.get("sector", "")),
        )
        for c in raw.get("companies", [])
    ]
    if not companies:
        raise ValueError(f"{path} has no companies")
    return companies
