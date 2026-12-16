"""Offline tests for taperecon.ingest.edgar. Fixtures are real EDGAR responses (trimmed)."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import httpx
import pytest

from taperecon.ingest.edgar import (
    EdgarClient,
    FilingRef,
    RateLimiter,
    RawCache,
    fetch_filing,
    latest_paired_periods,
    merge_submission_pages,
    parse_filing_index,
    select_filings,
    wanted_documents,
)

FIX = Path(__file__).parents[1] / "fixtures" / "edgar"
CIK = "0002063979"  # CarMax Auto Owner Trust 2025-2


@pytest.fixture
def cols() -> dict[str, list[str]]:
    data = json.loads((FIX / "submissions_CIK0002063979_trimmed.json").read_text(encoding="utf-8"))
    recent: dict[str, list[str]] = data["filings"]["recent"]
    return recent


def toy_cols(rows: list[tuple[str, str, str, str]]) -> dict[str, list[str]]:
    """rows of (accession, form, filingDate, reportDate)."""
    return {
        "accessionNumber": [r[0] for r in rows],
        "form": [r[1] for r in rows],
        "filingDate": [r[2] for r in rows],
        "reportDate": [r[3] for r in rows],
        "primaryDocument": [f"{r[0]}.htm" for r in rows],
    }


class TestSelectFilings:
    def test_real_data_oct_2026_window(self, cols: dict[str, list[str]]) -> None:
        got = select_filings(CIK, cols, ["ABS-EE", "10-D"], date(2026, 8, 1), date(2026, 10, 31))
        assert [(f.form, f.report_date) for f in got] == [
            # same filing day; ties broken by accession (ABS-EE is filed first)
            ("ABS-EE", date(2026, 8, 31)),
            ("10-D", date(2026, 8, 31)),
            ("ABS-EE", date(2026, 9, 30)),
            ("10-D", date(2026, 9, 30)),
            ("ABS-EE", date(2026, 10, 31)),
            ("10-D", date(2026, 10, 31)),
        ]
        assert all(f.cik == CIK for f in got)

    def test_prospectus_has_no_report_date_and_is_kept_without_bounds(
        self, cols: dict[str, list[str]]
    ) -> None:
        got = select_filings(CIK, cols, ["424B5"])
        assert len(got) == 1
        assert got[0].report_date is None
        assert got[0].filing_date == date(2025, 4, 28)

    def test_undated_filings_dropped_when_bounds_given(self) -> None:
        c = toy_cols([("a", "424B5", "2025-01-01", "")])
        assert select_filings("1", c, ["424B5"], start=date(2020, 1, 1)) == []

    def test_exact_form_match_excludes_amendments(self) -> None:
        c = toy_cols(
            [("a", "10-D", "2026-01-15", "2025-12-31"), ("b", "10-D/A", "2026-01-20", "2025-12-31")]
        )
        assert [f.accession for f in select_filings("1", c, ["10-D"])] == ["a"]

    def test_bounds_are_inclusive(self) -> None:
        c = toy_cols(
            [
                ("a", "10-D", "2026-02-15", "2026-01-31"),
                ("b", "10-D", "2026-03-15", "2026-02-28"),
                ("c", "10-D", "2026-04-15", "2026-03-31"),
            ]
        )
        got = select_filings("1", c, ["10-D"], date(2026, 1, 31), date(2026, 2, 28))
        assert [f.accession for f in got] == ["a", "b"]

    def test_duplicates_removed_and_sorted(self) -> None:
        c = toy_cols(
            [
                ("b", "10-D", "2026-03-15", "2026-02-28"),
                ("a", "10-D", "2026-02-15", "2026-01-31"),
                ("b", "10-D", "2026-03-15", "2026-02-28"),
            ]
        )
        assert [f.accession for f in select_filings("1", c, ["10-D"])] == ["a", "b"]

    def test_cik_is_zero_padded(self) -> None:
        c = toy_cols([("a", "10-D", "2026-02-15", "2026-01-31")])
        assert select_filings("2063979", c, ["10-D"])[0].cik == "0002063979"

    def test_ragged_columns_rejected(self) -> None:
        c = toy_cols([("a", "10-D", "2026-02-15", "2026-01-31")])
        c["form"].append("10-D")
        with pytest.raises(ValueError):
            select_filings("1", c, ["10-D"])


def test_merge_submission_pages() -> None:
    a = toy_cols([("a", "10-D", "2026-02-15", "2026-01-31")])
    b = toy_cols([("b", "10-D", "2020-02-15", "2020-01-31")])
    m = merge_submission_pages([a, b])
    assert m["accessionNumber"] == ["a", "b"]


class TestLatestPairedPeriods:
    def test_real_data(self, cols: dict[str, list[str]]) -> None:
        filings = select_filings(CIK, cols, ["ABS-EE", "10-D"])
        assert latest_paired_periods(filings, 3) == [
            date(2026, 8, 31),
            date(2026, 9, 30),
            date(2026, 10, 31),
        ]

    def test_skips_unpaired_latest_month_and_gaps(self) -> None:
        c = toy_cols(
            [
                # Nov: ABS-EE only (10-D not out yet) -> unusable
                ("n1", "ABS-EE", "2026-12-15", "2026-11-30"),
                # Oct paired, Sep missing 10-D -> breaks the run
                ("o1", "ABS-EE", "2026-11-15", "2026-10-31"),
                ("o2", "10-D", "2026-11-15", "2026-10-31"),
                ("s1", "ABS-EE", "2026-10-15", "2026-09-30"),
                # Aug, Jul, Jun paired
                *[
                    (f"{m}{k}", form, "2026-01-01", d)
                    for m, d in [("a", "2026-08-31"), ("j", "2026-07-31"), ("u", "2026-06-30")]
                    for k, form in [("1", "ABS-EE"), ("2", "10-D")]
                ],
            ]
        )
        got = latest_paired_periods(select_filings("1", c, ["ABS-EE", "10-D"]), 3)
        assert got == [date(2026, 6, 30), date(2026, 7, 31), date(2026, 8, 31)]

    def test_raises_when_impossible(self) -> None:
        c = toy_cols([("a", "10-D", "2026-02-15", "2026-01-31")])
        with pytest.raises(ValueError):
            latest_paired_periods(select_filings("1", c, ["10-D"]), 1)


class TestParseFilingIndex:
    def test_carmax_absee(self) -> None:
        docs = parse_filing_index((FIX / "index_carmax_2025-2_absee_oct2026.htm").read_bytes())
        types = {d.doc_type: d for d in docs}
        assert {"ABS-EE", "EX-102", "EX-103"} <= set(types)
        ex102 = types["EX-102"]
        assert ex102.filename == "cart20252.xml"
        assert ex102.size == 239_891_346 or (ex102.size or 0) > 200_000_000
        assert ex102.url.startswith("https://www.sec.gov/Archives/edgar/data/")
        kept = wanted_documents("ABS-EE", docs)
        assert {d.doc_type for d in kept} == {"ABS-EE", "EX-102", "EX-103"}

    def test_ally_documents_live_under_a_different_cik_folder(self) -> None:
        docs = parse_filing_index((FIX / "index_ally_2025-1_10d_oct2026.htm").read_bytes())
        kept = wanted_documents("10-D", docs)
        assert {d.doc_type for d in kept} >= {"10-D", "EX-99"}
        # The trust is CIK 2087070, but documents sit under the filer folder.
        assert all("/data/2087070/" not in d.url for d in kept)


class TestRateLimiter:
    def make(self, rps: float) -> tuple[RateLimiter, list[float]]:
        t = [100.0]
        slept: list[float] = []

        def sleep(s: float) -> None:
            slept.append(s)
            t[0] += s

        return RateLimiter(rps, clock=lambda: t[0], sleep=sleep), slept

    def test_first_call_does_not_sleep(self) -> None:
        rl, slept = self.make(2)
        rl.wait()
        assert slept == []

    def test_back_to_back_calls_are_spaced(self) -> None:
        rl, slept = self.make(2)
        rl.wait()
        rl.wait()
        rl.wait()
        assert slept == pytest.approx([0.5, 0.5])

    def test_no_sleep_if_enough_time_already_passed(self) -> None:
        t = [0.0]
        slept: list[float] = []
        rl = RateLimiter(1, clock=lambda: t[0], sleep=slept.append)
        rl.wait()
        t[0] = 5.0
        rl.wait()
        assert slept == []

    def test_partial_wait(self) -> None:
        t = [0.0]
        slept: list[float] = []

        def sleep(s: float) -> None:
            slept.append(s)
            t[0] += s

        rl = RateLimiter(1, clock=lambda: t[0], sleep=sleep)
        rl.wait()
        t[0] = 0.3
        rl.wait()
        assert slept == pytest.approx([0.7])

    def test_rejects_nonpositive_rate(self) -> None:
        with pytest.raises(ValueError):
            RateLimiter(0)


def _client(handler: httpx.MockTransport) -> EdgarClient:
    return EdgarClient(
        "Test test@example.com", max_rps=1000, transport=handler, sleep=lambda s: None
    )


def test_client_requires_email_user_agent() -> None:
    with pytest.raises(ValueError):
        EdgarClient("no email here")


def test_client_sends_user_agent_and_retries_429() -> None:
    calls: list[httpx.Request] = []

    def handle(req: httpx.Request) -> httpx.Response:
        calls.append(req)
        if len(calls) == 1:
            return httpx.Response(429, headers={"Retry-After": "1"})
        return httpx.Response(200, json={"ok": True})

    c = _client(httpx.MockTransport(handle))
    assert c.get_json("https://data.sec.gov/x.json") == {"ok": True}
    assert len(calls) == 2
    assert calls[0].headers["User-Agent"] == "Test test@example.com"


def test_fetch_filing_caches_and_never_refetches(tmp_path: Path) -> None:
    index = (FIX / "index_carmax_2025-2_absee_oct2026.htm").read_bytes()
    docs = wanted_documents("ABS-EE", parse_filing_index(index))
    sizes = {d.url: d.size for d in docs}
    hits: list[str] = []

    def handle(req: httpx.Request) -> httpx.Response:
        url = str(req.url)
        hits.append(url)
        if url.endswith("-index.htm"):
            return httpx.Response(200, content=index)
        # Serve a body of exactly the size the index advertises, except for the 240 MB
        # tape, where we shrink the advertised size check by patching below.
        return httpx.Response(200, content=b"x" * min(sizes[url] or 10, 1000))

    # Pretend the index sizes are small so the size check passes with our fake bodies.
    import taperecon.ingest.edgar as e

    orig = e.parse_filing_index

    def small_index(page: str | bytes) -> list[e.IndexDocument]:
        return [
            e.IndexDocument(
                d.seq, d.description, d.filename, d.doc_type, min(d.size or 10, 1000), d.url
            )
            for d in orig(page)
        ]

    e.parse_filing_index = small_index
    try:
        f = FilingRef(
            CIK, "0002063979-26-000054", "ABS-EE", date(2026, 11, 16), date(2026, 10, 31), "x"
        )
        cache = RawCache(tmp_path)
        p1 = fetch_filing(_client(httpx.MockTransport(handle)), cache, f, log=lambda s: None)
        n_first = len(hits)
        cache2 = RawCache(tmp_path)  # reload manifest from disk
        p2 = fetch_filing(_client(httpx.MockTransport(handle)), cache2, f, log=lambda s: None)
    finally:
        e.parse_filing_index = orig

    assert p1 == p2
    assert n_first == 1 + len(docs)
    assert len(hits) == n_first  # second run made zero requests
    assert all(p.exists() for p in p1)
    assert len(cache2.entries()) == 1 + len(docs)
