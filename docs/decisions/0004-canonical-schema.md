# ADR 0004 - Canonical loan schema and physical types

Status: accepted (2026-12-07)

## Context
We need one canonical loan schema that the cracker, analytics, rule engine, Postgres and the
column-mapping agent (M6) all share. The SEC already defines one for auto loans (Schedule AL,
`eis_ABS_AutoLoanAssetData.xsd`, 72 elements).

## Options
1. Invent friendly names (`end_balance`, `rate`, ...) and map SEC elements to them.
2. Use the SEC element names verbatim, with types and codes from the XSD.

## Decision
Option 2. Canonical columns = XSD element names (camelCase, unchanged) + provenance columns
`period`, `source_file`, `source_row`. Field metadata is generated from the XSD
(`autoloan_fields.json`), never typed by hand.

Physical types: decimals as `decimal128(20,8)` (lossless, matches `DECIMAL_TYPE20_8`); `MM/YYYY`
months as the 1st of the month; multi-valued elements as `list<string>`; codes kept as raw SEC
strings with labels looked up from the official code list. Storage: Parquet (zstd) per period,
and Postgres `loan_tape` (`NUMERIC(20,8)`, `TEXT[]`), primary key `(deal, period, assetNumber)`.

## Why
- **Traceability**: a reviewer can look any column up in Schedule AL by name. No mapping layer to get wrong.
- **No invention**: the brief forbids made-up field names; generating from the XSD enforces it.
- **Exact money**: floats can't represent cents exactly; sums over 79k loans must reconcile to the cent against the servicer report. Decimal sums in Python over 80k values take milliseconds.
- **M6 gets a crisp target**: the column-mapping agent maps messy headers onto the official names.

## Trade-offs
camelCase SQL columns need quoting in hand-written SQL (`"assetNumber"`). Acceptable: the app
uses parameterised SQLAlchemy/psycopg, and the LLM never writes SQL.
