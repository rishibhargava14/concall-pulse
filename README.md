# Concall Pulse

A real-time pipeline that watches NSE and BSE for earnings-call transcripts, extracts the text, writes a
grounded, structured summary with an LLM, and streams every summary over a WebSocket.

```
 NSE + BSE feeds ─► classify ─► download ─► PDF → clean text ─► map-reduce LLM ─► verify ─► SQLite
   (poll, retry,     transcript?   (cached)    (OCR fallback)     (chunked)       (grounding)    │
    de-dupe)                                                                                     ├─► REST API + UI
                                                                                                 └─► WebSocket /ws
```

## Run it

```bash
cp .env.example .env          # put a free key in LLM_API_KEY (https://aistudio.google.com/apikey)
pip install -r requirements.txt
python run.py                 # watcher + extractor + summariser + UI + WebSocket, one process
```

or `docker compose up --build`. Then open <http://localhost:8000>.

On start the watcher looks back 100 days for the companies in `config/watchlist.yaml` (8 companies across
banking, auto, pharma, IT and FMCG), so the latest quarter's calls are picked up immediately. After that it polls
every 60 s and processes anything new with no manual trigger.

| Command | What it does |
|---|---|
| `python -m app.cli probe --symbol TCS` | Print what NSE and BSE return and how each row is classified. Use it first if nothing shows up. |
| `python -m app.cli backfill --symbol TCS --days 400` | Pull historical calls for one company, summarise them, exit. Same as `POST /api/backfill`. |
| `python -m app.cli export-samples --count 3` | Write `transcript.txt`, `summary.json`, `summary.md` per company into `samples/`. |
| `python -m pytest` | Tests (no network needed; the LLM and exchanges are faked). |

### WebSocket

`ws://host:8000/ws` pushes JSON events: `summary.created` (payload is the full summary), plus
`filing.discovered`, `filing.processing`, `filing.failed`, `filing.duplicate`, `filing.skipped`.

Query params: `symbols=TCS,INFY` · `types=summary.created` · `replay=5` (last N summaries first) · `token=…` (if `WS_TOKEN` is set).

```bash
pip install websockets
python -m websockets "ws://localhost:8000/ws?types=summary.created&replay=3"
```

REST: `/api/companies`, `/api/summaries?symbol=`, `/api/summaries/{filing_id}` (+ `/markdown`), `/api/filings`, `/api/health`.

## Design decisions

**Watching.** Per-company polling of NSE's `corporate-announcements` API and BSE's `AnnSubCategoryGetData`.
The brief scopes the task to a handful of companies, and per-company queries keep each response small and the
request rate polite (≥1.5 s between requests per exchange). Both sites reject bare requests, so `ExchangeClient`
sends browser-like headers, warms cookies with a normal page visit, retries with exponential backoff and jitter,
honours `Retry-After`, and resets the session when it is blocked or receives an HTML challenge instead of JSON.
If both exchanges keep failing, the poll interval doubles up to 10 minutes.

**Finding transcripts.** The "Analyst / Investor Meet / Con. Call" category also holds intimations, presentations and
audio links, so `ingest/classify.py` looks at category, headline and attachment text. A filing that only has audio, or says
the transcript "will be uploaded", is recorded as `awaiting_transcript` instead of being fed to the PDF stage. After
extraction, `looks_like_transcript` rejects PDFs that are not conversations (no speaker turns).

**De-duplication, three levels.** (1) `exchange:id` is the primary key, so re-polling is idempotent. (2) Downloaded PDFs are
cached on disk by filing id. (3) The same call filed on NSE and BSE is detected by hashing the normalised opening of the
extracted *text*, not the file bytes, because two exchanges rarely carry byte-identical PDFs. The second filing is
marked `duplicate` and added to the first summary's `sources`.

**Extraction.** PyMuPDF block extraction with a simple two-column reading-order heuristic. Running headers/footers are removed only if
they repeat among the first or last few blocks of many pages (so a body line like `Moderator:` is never mistaken for a
header). Page numbers are dropped, hyphenated line breaks repaired, sentences split across pages re-joined. Image-only pages fall
back to Tesseract OCR through PyMuPDF (installed in the Docker image).

**Long transcripts: map-reduce with verification.**
1. *Map*: the transcript is split on speaker-turn boundaries into ~24k-character chunks with overlap. Each chunk yields facts, each with a verbatim quote.
2. *Verify* (`summarize/grounding.py`): a fact is kept only if its quote is found in the chunk and every number in the claim appears in the chunk. Speaker names must occur in the chunk too. Failed facts are dropped and counted in `quality.facts_dropped`.
3. *Merge*: dedupe across overlapping chunks (token Jaccard), rank by model-assigned importance, cap per section.
4. *Reduce*: one small call sees only the verified facts and writes the TL;DR and tone. Numbers in the TL;DR are re-checked.

Because the final document is assembled in code from verified pieces, and the reduce step never sees the raw transcript, the model has little room to
invent. The trade-off is recall: a correct fact with a sloppy quote gets dropped. I accept that for a "no hallucination" requirement.

**Schema changes vs. the example** (`app/models.py`). Per-item `evidence` quotes so any claim can be audited in one click; `tone` (the sentiment bonus);
`sources[]` because one call can come from both exchanges; `quality` (pages, OCR, chunks failed, facts dropped, `partial`) so consumers know when to trust less;
`schema_version`. `management_commentary`, `guidance` and `risks` became objects (`text` + `evidence`) instead of bare strings.

**Failure handling.** Every filing has a status (`queued → processing → done | failed | duplicate | skipped`). Failures are stored with the error, retried up to
`MAX_ATTEMPTS` with a cool-down, and never kill the worker. If a chunk fails, the summary is still produced and flagged `partial`. Work left unfinished when the process dies is re-queued on start.

**WebSocket fan-out.** An in-process hub with a bounded queue per subscriber so a slow consumer cannot stall the pipeline; it is disconnected instead. Server pings keep proxies from closing idle sockets.

## What I'd do with more time
- Parse the XBRL attachment for exact company, scrip code, period and event date instead of inferring them from headlines and text.
- Replace polling with a market-wide feed scan plus a smarter schedule that polls harder around known call dates.
- Page-level citations (quote → page number) and highlighting in the UI.
- Move SQLite → Postgres and the in-process hub → Redis pub/sub so several instances can share one feed.
- A small evaluation set: hand-labelled calls to measure recall of the grounding filter and tune the quote-match threshold.
- Per-key WebSocket auth and rate limits.

## Limitations and known issues
- NSE and BSE endpoints are undocumented and change without notice; field names are parsed defensively, and `probe` exists to inspect real responses. NSE in particular may block data-centre IP ranges, so run the watcher from a residential or India-region host.
- Classification is keyword-based; unusual headlines can be missed (or a non-transcript PDF can slip through to the transcript check).
- Quarter and call date are inferred from headline/text, with a date-based fallback; the fallback assumes the call is in the quarter after the one reported.
- The grounding filter is strict about numbers: a figure the model *derives* (e.g. a growth rate that is not stated on the call) is dropped even if it is arithmetically right.
- Free-tier LLM limits dominate latency: a 40-page call takes several minutes at 10 requests/minute.
- OCR quality depends on the scan; tables inside PDFs are flattened to text.
- Tone score is a model judgement over the verified facts, not a calibrated sentiment model.
- No authentication on the REST API (the WebSocket has an optional token).
