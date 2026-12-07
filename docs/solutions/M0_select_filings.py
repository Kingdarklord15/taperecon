"""Reference solution — select_filings (M0). Copied verbatim from taperecon/ingest/edgar.py.

Exercise: delete the body in the package, make
tests/unit/test_edgar.py::TestSelectFilings pass, then diff against this file.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from datetime import date
from typing import Any

from taperecon.ingest.edgar import FilingRef, _parse_date


def select_filings(
    cik: str,
    columns: Mapping[str, Sequence[Any]],
    forms: Iterable[str],
    start: date | None = None,
    end: date | None = None,
) -> list[FilingRef]:
    """Select filings of the given form types from EDGAR's column-oriented submissions data.

    TODO(keshav): exercise — see docs/notes/M0.md. A reference implementation is in place
    so the pipeline runs; delete the body and re-implement it against
    tests/unit/test_edgar.py::TestSelectFilings without looking.

    ``columns`` is the ``filings.recent`` block of ``CIK##########.json`` (or one of the
    older paginated ``files`` pages, which have the same shape): a dict of parallel lists
    keyed by ``accessionNumber``, ``form``, ``filingDate``, ``reportDate``,
    ``primaryDocument``.

    Date filtering uses ``reportDate`` (the reporting period), because a servicer report for
    the October period is filed in November. Filings with no ``reportDate`` are kept only
    when no date bound is given. Form matching is exact (``"10-D"`` does not match
    ``"10-D/A"``). Result is sorted by (report_date, filing_date, accession) and has no
    duplicate accessions.
    """
    wanted = set(forms)
    n = len(columns["accessionNumber"])
    for key in ("form", "filingDate", "reportDate", "primaryDocument"):
        if len(columns[key]) != n:
            raise ValueError(f"submissions column {key!r} has length {len(columns[key])}, not {n}")

    seen: set[str] = set()
    out: list[FilingRef] = []
    for i in range(n):
        form = columns["form"][i]
        if form not in wanted:
            continue
        acc = columns["accessionNumber"][i]
        if acc in seen:
            continue
        report = _parse_date(columns["reportDate"][i])
        if start is not None or end is not None:
            if report is None:
                continue
            if start is not None and report < start:
                continue
            if end is not None and report > end:
                continue
        seen.add(acc)
        filed = _parse_date(columns["filingDate"][i])
        assert filed is not None, f"filing {acc} has no filingDate"
        out.append(
            FilingRef(
                cik=cik.zfill(10),
                accession=acc,
                form=form,
                filing_date=filed,
                report_date=report,
                primary_document=columns["primaryDocument"][i],
            )
        )
    out.sort(key=lambda f: (f.report_date or date.min, f.filing_date, f.accession))
    return out
