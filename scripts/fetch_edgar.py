"""Download a trust's ABS-EE (EX-102/EX-103), 10-D (EX-99) and prospectus from SEC EDGAR.

Examples
--------
Latest 3 consecutive months that have both an ABS-EE and a 10-D, plus the prospectus:

    uv run python scripts/fetch_edgar.py --cik 0002063979 --latest-paired 3

An explicit reporting-period range:

    uv run python scripts/fetch_edgar.py --cik 0002063979 --start 2026-08-01 --end 2026-10-31

Everything is cached under data/raw/<cik>/<accession>/; re-running only fetches what's missing.
"""

from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from taperecon.config import Settings
from taperecon.ingest.edgar import (
    EdgarClient,
    RawCache,
    fetch_filing,
    fetch_submissions,
    latest_paired_periods,
    select_filings,
)

PROSPECTUS_FORMS = ("424B5", "424B2", "424B3")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    p.add_argument("--cik", required=True, help="trust (issuing entity) CIK")
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--latest-paired", type=int, metavar="N")
    g.add_argument("--start", type=date.fromisoformat)
    p.add_argument("--end", type=date.fromisoformat)
    p.add_argument("--no-prospectus", action="store_true")
    p.add_argument("--refresh-submissions", action="store_true")
    p.add_argument("--dry-run", action="store_true", help="list what would be fetched")
    args = p.parse_args(argv)

    settings = Settings()
    client = EdgarClient(settings.sec_user_agent, max_rps=settings.sec_max_rps)
    cache = RawCache(settings.raw_dir)
    cik = args.cik.zfill(10)

    subs = fetch_submissions(client, settings.raw_dir, cik, refresh=args.refresh_submissions)
    cols = subs["_merged_filings"]
    print(f"{subs['name']} (CIK {cik})")

    if args.latest_paired:
        both = select_filings(cik, cols, ["ABS-EE", "10-D"])
        periods = latest_paired_periods(both, args.latest_paired)
        start, end = periods[0], periods[-1]
    else:
        start, end = args.start, args.end or date.today()
    print(f"reporting periods {start} .. {end}")

    filings = select_filings(cik, cols, ["ABS-EE", "10-D"], start, end)
    if not args.no_prospectus:
        pros = select_filings(cik, cols, PROSPECTUS_FORMS)
        if not pros:
            print("WARNING: no 424B prospectus in this registrant's filings", file=sys.stderr)
        filings = pros + filings

    for f in filings:
        print(f"{f.form:7s} {f.accession} filed {f.filing_date} period {f.report_date}")
        if not args.dry_run:
            fetch_filing(client, cache, f)

    print(f"done; {client.request_count} HTTP requests this run")
    client.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
