# ADR 0001 — Trust and reporting window

Status: accepted (2026-12-07, chosen together with Keshav)

## Context
We need one public auto ABS trust with clean monthly Reg AB II filings: an ABS-EE (EX-102 loan
tape, EX-103 notes) and a 10-D (EX-99 servicer report) for the same reporting period, plus a
424B prospectus. The deal should be **mid-life** — enough seasoning that delinquencies and
charge-offs exist, but not so amortised that the pool is a small tail.

## Evidence (all from EDGAR, 2026-12-07)
Every CarMax and Ally retail auto trust from 2022–2025 was listed via the EDGAR company
search and each trust's `submissions` JSON. Pool factors come from each trust's October 2026
servicer report (CarMax: line 5 / line 7; Ally: "Pool Factor" row).

| Trust | CIK | Pool factor (Oct-26) | 10-Ds filed | Delinquent % of pool | Cum. net loss % |
|---|---|---|---|---|---|
| **CarMax 2025-2** | 0002063979 | **48.8%** | 19 | 2.27 | 0.70 |
| CarMax 2025-1 | 0002049715 | 43.1% | 22 | 1.49 | 0.56 |
| Ally 2025-1 | 0002087070 | 53.9% | 13 | (stratified table) | — |
| CarMax 2024-4 | 0002037519 | 38.5% | 25 | 2.26 | 0.91 |
| CarMax 2023-x / Ally 2023–24 | — | 15–34% | — | — | — |

Latest 3 consecutive periods with both ABS-EE and 10-D filed: **2026-08-31, 2026-09-30,
2026-10-31** (identical across all active candidates; the November 2026 period is not yet
filed). The fetcher computes this itself (`--latest-paired 3`) rather than hard-coding it.

## Options
1. CarMax 2025-2 — closest to mid-life; numbered servicer certificate.
2. CarMax 2025-1 — same format, slightly more amortised, fewer delinquencies.
3. Ally 2025-1 — smaller tapes but a stratified, multi-column report; youngest deal.

## Decision
**CarMax Auto Owner Trust 2025-2 (CIK 0002063979), periods Aug–Oct 2026.**

## Why
- Pool factor 48.8% after 19 distributions: genuinely mid-life.
- CarMax's Monthly Servicer's Certificate numbers every line and states formulas
  ("Ln 74e / Ln 5"), so every reported figure can be cited to a line — ideal for the
  reconciler and the audit trail.
- More delinquency than 2025-1 → more for the rule engine and break investigator to do.
- Ally 2025-1 is kept as a second servicer for a later generalisation test.

## Consequences
- EX-102 is ~240 MB/month for this trust; ~720 MB for 3 months. Must be streamed (iterparse).
- Tape size barely shrinks as the pool amortises → we must check in M1 whether paid-off loans
  remain in the tape (see `docs/open_questions.md`).
