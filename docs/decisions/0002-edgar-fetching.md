# ADR 0002 — How we fetch from EDGAR

Status: accepted (2026-12-07)

## Context
We need reproducible, polite downloads of ABS-EE, 10-D and prospectus filings for any
issuer. While shortlisting, we found that Ally's documents are stored under a filer CIK folder
(`/Archives/edgar/data/1477336/...`) rather than the trust's own CIK.

## Options
1. Build document URLs from `trust CIK + accession + primaryDocument`.
2. Download the "Complete submission text file" and split it.
3. Read each filing's `-index.htm` and take document links and types from its table.

## Decision
Option 3. Pipeline: `submissions JSON → select_filings (by form + reportDate) → -index.htm →
filter by document Type (EX-102, EX-103, EX-99*, 424B*) → stream each document to disk`.

## Details and why
- **Index-driven URLs** work for every issuer (CarMax and Ally both tested), and the index
  gives the exhibit *type*, which a URL alone doesn't tell us.
- **Skip the complete submission .txt**: for an ABS-EE it duplicates the 240 MB tape.
- **Filter by `reportDate`**, not `filingDate`: the October period is filed in November.
- **Rate limit 2 req/s** (SEC allows 10) with a `RateLimiter` taking an injectable clock, and
  retry with backoff on 429/5xx (honouring `Retry-After`).
- **Cache**: `data/raw/<cik>/<accession>/<file>` plus `data/raw/manifest.jsonl` (url, sha256,
  bytes, fetched_at, form, doc_type, report_date). A file is cached only if it's in the
  manifest *and* on disk with the same size; downloads go to `.part` then are renamed
  atomically, so a killed run never leaves a "cached" half-file.
- **Size check**: the downloaded byte count must equal the index's Size column.
- The submissions JSON is the only thing re-fetched (`--refresh-submissions`), because it
  grows monthly; accepted filings are immutable.
- Amendments (`10-D/A`, `ABS-EE/A`) are excluded by exact form match. None exist for our
  trust; if one appears we'll handle it explicitly rather than silently mixing versions.
