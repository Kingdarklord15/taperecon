# ADR 0005 - Data-quality design: hard schema vs soft findings

Status: accepted (2026-12-07)

## Context
The brief asks for schema validation *and* a DQ report with nulls, out-of-range values,
duplicates, balance identities and disappearing loans.

## Decision
- **Hard validation** (Pandera, `validate_schema`): required fields, SEC code lists, unique
  `(period, assetNumber)`, unique `source_row`, no extra columns. Arrow enforces physical
  types when the table is built. Failure stops the pipeline.
- **Soft findings** (`run_dq`): every check is a named `Finding` (count, denominator, up to 5
  example assetNumbers, severity). Written as Markdown and JSON. Never stops the pipeline.
- **Unparseable values** become null plus a `ParseIssue` (never silently dropped); elements not
  in the XSD are counted.
- **Balance identity** chosen *empirically*: we tested six candidate identities on all 3 months
  and kept the only one that fits 100% of loans (`begin - principal - charge-off - otherAdj = end`),
  then confirmed it against CarMax's EX-103. Tolerance $0.01.
- **Sanity ranges** (rate in [0,1], score 300-900, PTI in [0,1], ...) are labelled as *our*
  plausibility bounds, not SEC rules.

## Why
Real tapes have legitimate oddities (credit balances, reinstated charge-offs). Treating them
as hard failures would block every run; ignoring them would hide real breaks. Named, counted,
exemplified findings let a human decide, and give the M7 corruptor a measurable baseline:
clean real data scores 0 on the error checks, so injected errors are detectable.
