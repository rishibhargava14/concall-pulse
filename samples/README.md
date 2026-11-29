Generated sample outputs live here, one folder per company: `transcript.txt`, `summary.json`, `summary.md`.

Create them from real filings with:

    python -m app.cli backfill --symbol TCS --days 200   # repeat for 2 more symbols
    make samples
