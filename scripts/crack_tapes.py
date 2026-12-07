"""Crack every EX-102 tape of a deal: XML -> validated Arrow -> Parquet (+ Postgres) -> DQ report.

    uv run python scripts/crack_tapes.py --deal carmax-2025-2            # full raw tapes
    uv run python scripts/crack_tapes.py --deal carmax-2025-2 --sample   # committed sample
    ... --no-db        skip the Postgres load

Outputs:
    data/processed/<deal>/tape/<period>.parquet
    data/processed/<deal>/dq/dq_report.{md,json}
    docs/reports/dq_<deal>.md          (full-data runs only; committed, since raw is not)
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections import Counter
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from taperecon.config import Settings
from taperecon.deals import get_deal
from taperecon.ingest.dq import render_markdown, report_to_json, run_dq, validate_schema
from taperecon.ingest.store import find_tapes, load_postgres, write_parquet
from taperecon.ingest.xml_cracker import crack_tape

ROOT = Path(__file__).resolve().parents[1]


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--deal", required=True)
    p.add_argument("--sample", action="store_true")
    p.add_argument("--no-db", action="store_true")
    args = p.parse_args(argv)

    s = Settings()
    deal = get_deal(args.deal)
    tapes = find_tapes(
        s.data_dir, deal.slug, deal.cik, use_sample=args.sample, exclude=deal.excluded_accessions
    )
    if not tapes:
        raise SystemExit("no tapes found; run fetch_edgar.py (or use --sample)")
    out_root = s.processed_dir / (deal.slug + ("-sample" if args.sample else ""))

    frames = {}
    issues: dict[date, int] = {}
    unknown: Counter[str] = Counter()
    for t in tapes:
        t0 = time.time()
        res = crack_tape(t.path, t.source)
        df = res.to_pandas()
        validate_schema(df)  # raises with every violation listed
        write_parquet(res.table, out_root / "tape" / f"{t.period.isoformat()}.parquet")
        if not args.no_db:
            load_postgres(res.table, s.database_url, deal.slug + ("-sample" if args.sample else ""))
        frames[t.period] = df
        issues[t.period] = len(res.issues)
        unknown.update(res.unknown_elements)
        print(
            f"{t.period}: {res.n_rows:,} rows, {len(res.issues)} parse issues, schema OK "
            f"({time.time() - t0:.1f}s)"
        )

    report = run_dq(deal.name, frames, issues, unknown)
    note = (
        "**Sample run** (deterministic ~0.25% hash sample of loans; see data/sample/SAMPLE.json)."
        if args.sample
        else f"Full tapes for {deal.name} (CIK {deal.cik})."
    )
    md = render_markdown(report, note)
    (out_root / "dq").mkdir(parents=True, exist_ok=True)
    (out_root / "dq" / "dq_report.md").write_text(md)
    (out_root / "dq" / "dq_report.json").write_text(json.dumps(report_to_json(report), indent=1))
    if not args.sample:
        dest = ROOT / "docs" / "reports" / f"dq_{deal.slug}.md"
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(md)
        print(f"wrote {dest.relative_to(ROOT)}")
    print(f"wrote {out_root / 'dq' / 'dq_report.md'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
