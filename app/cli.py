"""Command-line helpers.

  python -m app.cli probe --symbol TCS            show what NSE/BSE actually return (debugging aid)
  python -m app.cli backfill --symbol TCS --days 400   fetch + summarise historical concalls, then exit
  python -m app.cli export-samples --count 3      write transcript/JSON/Markdown for finished summaries to samples/
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
from datetime import date, timedelta
from pathlib import Path

from .config import ROOT, get_settings
from .ingest.classify import classify
from .runtime import Runtime


async def probe(symbol: str, days: int) -> None:
    rt = Runtime(get_settings())
    company = next((c for c in rt.companies if c.symbol == symbol.upper()), None)
    if not company:
        raise SystemExit(f"{symbol} is not in {rt.settings.watchlist_path}")
    end = date.today()
    try:
        for name, src in rt.sources.items():
            print(f"\n=== {name} ({company.symbol}, last {days} days) ===")
            try:
                anns = await src.fetch(company, end - timedelta(days=days), end)
            except Exception as exc:
                print(f"  fetch failed: {exc}")
                continue
            print(f"  {len(anns)} announcements")
            for a in anns[:40]:
                print(f"  [{classify(a).value:<10}] {a.filed_at} | {a.subject[:70]} | {a.details[:60]} | {len(a.attachment_urls)} url(s)")
    finally:
        await rt.stop()


async def backfill(symbol: str, days: int) -> None:
    rt = Runtime(get_settings())
    company = next((c for c in rt.companies if c.symbol == symbol.upper()), None)
    if not company:
        raise SystemExit(f"{symbol} is not in {rt.settings.watchlist_path}")
    await rt.start(watch=False)
    try:
        await rt.watcher.scan(days, [company])
        await rt.drain()
    finally:
        await rt.stop()
    for f in rt.store.list_filings(company.symbol, limit=20):
        print(f"{f['id']:<22} {f['status']:<20} {f['headline'][:60]} {f['error'] or ''}")


def export_samples(count: int) -> None:
    s = get_settings()
    rt = Runtime(s)
    out_root = ROOT / "samples"
    seen: set[str] = set()
    written = 0
    for row in rt.store.list_summaries(limit=200):
        if row["symbol"] in seen:
            continue
        seen.add(row["symbol"])
        folder = out_root / f"{row['symbol']}_{(row['quarter'] or 'unknown').replace(' ', '')}"
        folder.mkdir(parents=True, exist_ok=True)
        text = s.text_dir / f"{row['filing_id'].replace(':', '_')}.txt"
        if text.exists():
            (folder / "transcript.txt").write_text(text.read_text(encoding="utf-8"), encoding="utf-8")
        (folder / "summary.json").write_text(json.dumps(json.loads(row["json"]), indent=2, ensure_ascii=False), encoding="utf-8")
        (folder / "summary.md").write_text(row["markdown"], encoding="utf-8")
        print("wrote", folder.relative_to(ROOT))
        written += 1
        if written >= count:
            break
    if not written:
        print("no summaries yet - run the app (or `backfill`) first")


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s %(name)s: %(message)s")
    p = argparse.ArgumentParser(prog="python -m app.cli")
    sub = p.add_subparsers(dest="cmd", required=True)
    for name in ("probe", "backfill"):
        sp = sub.add_parser(name)
        sp.add_argument("--symbol", required=True)
        sp.add_argument("--days", type=int, default=120 if name == "probe" else 365)
    sp = sub.add_parser("export-samples")
    sp.add_argument("--count", type=int, default=3)
    args = p.parse_args()
    if args.cmd == "probe":
        asyncio.run(probe(args.symbol, args.days))
    elif args.cmd == "backfill":
        asyncio.run(backfill(args.symbol, args.days))
    else:
        export_samples(args.count)


if __name__ == "__main__":
    main()
