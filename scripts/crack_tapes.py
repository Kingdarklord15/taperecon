"""Crack every EX-102 tape of a deal: XML -> validated Arrow -> Parquet (+ Postgres) -> DQ report.

    uv run python scripts/crack_tapes.py --deal carmax-2025-2            # full raw tapes
    uv run python scripts/crack_tapes.py --deal carmax-2025-2 --sample   # committed sample
    ... --db           also load the tapes into Postgres (docker compose up -d db)

Outputs:
    data/processed/<deal>/tape/<period>.parquet
    data/processed/<deal>/dq/dq_report.{md,json}
    docs/reports/dq_<deal>.md          (full-data runs only; committed, since raw is not)
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pandas as pd

from taperecon.config import Settings
from taperecon.console import use_utf8_output
from taperecon.deals import get_deal
from taperecon.ingest.dq import render_markdown, report_to_json, run_dq, validate_schema
from taperecon.ingest.store import find_tapes, load_postgres, read_parquet, write_parquet
from taperecon.ingest.xml_cracker import crack_tape

ROOT = Path(__file__).resolve().parents[1]


CODE_FILES = [
    ROOT / "taperecon" / "ingest" / "xml_cracker.py",
    ROOT / "taperecon" / "schema" / "autoloan_fields.json",
    ROOT / "taperecon" / "schema" / "loan.py",
]


def _fingerprint(path: Path) -> str:
    """Identity of a cracked output: source file size + mtime, and the cracker/schema code."""
    st = path.stat()
    h = hashlib.sha256(f"{path.name}:{st.st_size}:{st.st_mtime_ns}".encode())
    for f in CODE_FILES:
        h.update(f.read_bytes())
    return h.hexdigest()


def _crack_one(job: tuple[Path, str, Path, bool]) -> tuple[int, int, dict[str, int], bool, float]:
    """Crack + validate + write one tape (runs in a worker process). Skips the work when a
    parquet with a matching fingerprint already exists. Returns (rows, issues, unknown, cached, secs)."""
    src_path, source, out, force = job
    meta = out.with_suffix(".meta.json")
    fp = _fingerprint(src_path)
    if not force and out.exists() and meta.exists():
        m = json.loads(meta.read_text(encoding="utf-8"))
        if m.get("fingerprint") == fp:
            return m["rows"], m["issues"], m["unknown"], True, 0.0
    t0 = time.time()
    res = crack_tape(src_path, source)
    validate_schema(res.to_pandas())  # raises with every violation listed
    write_parquet(res.table, out)
    meta.write_text(
        json.dumps(
            {
                "fingerprint": fp,
                "rows": res.n_rows,
                "issues": len(res.issues),
                "unknown": dict(res.unknown_elements),
            }
        ),
        encoding="utf-8",
    )
    return res.n_rows, len(res.issues), dict(res.unknown_elements), False, time.time() - t0


def main(argv: list[str] | None = None) -> int:
    use_utf8_output()
    p = argparse.ArgumentParser()
    p.add_argument("--deal", required=True)
    p.add_argument("--sample", action="store_true")
    p.add_argument("--db", action="store_true", help="also load the tapes into Postgres")
    p.add_argument("--no-db", action="store_true", help=argparse.SUPPRESS)  # old name; now default
    p.add_argument("--force", action="store_true", help="re-crack even if cached output is current")
    p.add_argument("--workers", type=int, default=0, help="parallel processes (default: CPU count)")
    args = p.parse_args(argv)

    s = Settings()
    deal = get_deal(args.deal)
    tapes = find_tapes(
        s.data_dir, deal.slug, deal.cik, use_sample=args.sample, exclude=deal.excluded_accessions
    )
    if not tapes:
        raise SystemExit("no tapes found; run fetch_edgar.py (or use --sample)")
    out_root = s.processed_dir / (deal.slug + ("-sample" if args.sample else ""))

    work = [
        (t.path, t.source, out_root / "tape" / f"{t.period.isoformat()}.parquet", args.force)
        for t in tapes
    ]
    workers = max(1, min(args.workers or os.cpu_count() or 1, len(work)))
    with ProcessPoolExecutor(max_workers=workers) as ex:
        done = list(ex.map(_crack_one, work))

    frames = {}
    issues: dict[date, int] = {}
    unknown: Counter[str] = Counter()
    db_key = deal.slug + ("-sample" if args.sample else "")
    for t, (n_rows, n_issues, unk, cached, secs) in zip(tapes, done, strict=True):
        table = read_parquet(out_root / "tape" / f"{t.period.isoformat()}.parquet")
        if args.db and not args.no_db:
            load_postgres(table, s.database_url, db_key)
        frames[t.period] = table.to_pandas(types_mapper=pd.ArrowDtype)
        issues[t.period] = n_issues
        unknown.update(unk)
        how = (
            "cached (unchanged source + code)" if cached else f"cracked + schema OK in {secs:.1f}s"
        )
        print(f"{t.period}: {n_rows:,} rows, {n_issues} parse issues, {how}")

    report = run_dq(deal.name, frames, issues, unknown)
    note = (
        "**Sample run** (deterministic ~0.25% hash sample of loans; see data/sample/SAMPLE.json)."
        if args.sample
        else f"Full tapes for {deal.name} (CIK {deal.cik})."
    )
    md = render_markdown(report, note)
    (out_root / "dq").mkdir(parents=True, exist_ok=True)
    (out_root / "dq" / "dq_report.md").write_text(md, encoding="utf-8")
    (out_root / "dq" / "dq_report.json").write_text(
        json.dumps(report_to_json(report), indent=1), encoding="utf-8"
    )
    if not args.sample:
        dest = ROOT / "docs" / "reports" / f"dq_{deal.slug}.md"
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(md, encoding="utf-8")
        print(f"wrote {dest.relative_to(ROOT)}")
    print(f"wrote {out_root / 'dq' / 'dq_report.md'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
