"""SEC EDGAR access: listing a registrant's filings, parsing filing indexes, and a
polite, cached downloader.

Design rules (see docs/decisions/0002-edgar-fetching.md):

* Document URLs are taken from each filing's ``-index.htm`` page, never built from the
  trust's CIK. Some issuers (e.g. Ally) file documents under a depositor/filer-agent CIK
  folder, so building ``/Archives/edgar/data/<trust_cik>/...`` paths would be wrong.
* Every request carries a User-Agent with a contact email and is rate-limited well below
  the SEC's 10 requests/second.
* Everything downloaded is cached under ``data/raw/<cik>/<accession>/`` with a manifest
  (url, sha256, bytes, fetched_at). A file already in the manifest is never re-downloaded.
"""

from __future__ import annotations

import hashlib
import json
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import httpx
from lxml import html

SEC_BASE = "https://www.sec.gov"
SUBMISSIONS_BASE = "https://data.sec.gov/submissions"

# Which documents to keep, per form type. Matched on the "Type" column of the filing index.
# "Complete submission text file" duplicates everything (240 MB for an ABS-EE), so we skip it.
WANTED_DOC_TYPES: dict[str, tuple[str, ...]] = {
    "ABS-EE": ("ABS-EE", "EX-102", "EX-103"),
    "10-D": ("10-D", "EX-99"),  # prefix match: EX-99, EX-99.1, EX-99.2 ...
    "424B5": ("424B5",),
    "424B2": ("424B2",),
    "424B3": ("424B3",),
}


# --------------------------------------------------------------------------------------
# Data classes
# --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class FilingRef:
    """One filing as listed in a registrant's submissions JSON."""

    cik: str  # 10-digit, zero-padded registrant CIK
    accession: str  # e.g. "0002063979-26-000054"
    form: str
    filing_date: date
    report_date: date | None  # period of report; None for forms that have none (424B5)
    primary_document: str

    @property
    def accession_nodash(self) -> str:
        return self.accession.replace("-", "")

    @property
    def index_url(self) -> str:
        # Any CIK associated with the filing resolves this path; the document links
        # inside the page are what we trust for the actual files.
        return (
            f"{SEC_BASE}/Archives/edgar/data/{int(self.cik)}/"
            f"{self.accession_nodash}/{self.accession}-index.htm"
        )


@dataclass(frozen=True)
class IndexDocument:
    """One row of a filing index's document table."""

    seq: str
    description: str
    filename: str
    doc_type: str
    size: int | None
    url: str


# --------------------------------------------------------------------------------------
# Pure functions (unit-tested offline)
# --------------------------------------------------------------------------------------


def _parse_date(s: str) -> date | None:
    return date.fromisoformat(s) if s else None


def select_filings(
    cik: str,
    columns: Mapping[str, Sequence[Any]],
    forms: Iterable[str],
    start: date | None = None,
    end: date | None = None,
) -> list[FilingRef]:
    """Select filings of the given form types from EDGAR's column-oriented submissions data.

    TODO(keshav): exercise (docs/notes/M0.md). Delete the body, re-implement until
    tests/unit/test_edgar.py::TestSelectFilings passes, then compare with
    docs/solutions/M0_select_filings.py.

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


def merge_submission_pages(pages: Sequence[Mapping[str, Sequence[Any]]]) -> dict[str, list[Any]]:
    """Concatenate the ``recent`` block with older paginated pages (same column layout)."""
    keys = ("accessionNumber", "form", "filingDate", "reportDate", "primaryDocument")
    merged: dict[str, list[Any]] = {k: [] for k in keys}
    for page in pages:
        for k in keys:
            merged[k].extend(page[k])
    return merged


def _month_index(d: date) -> int:
    return d.year * 12 + d.month


def latest_paired_periods(filings: Sequence[FilingRef], n: int) -> list[date]:
    """Latest ``n`` *consecutive* monthly reporting periods that have both an ABS-EE and a
    10-D with that report date. Raises ValueError if no such run exists."""
    ee = {f.report_date for f in filings if f.form == "ABS-EE" and f.report_date}
    tend = {f.report_date for f in filings if f.form == "10-D" and f.report_date}
    both = sorted(ee & tend, reverse=True)
    for i in range(len(both) - n + 1):
        run = both[i : i + n]
        if all(_month_index(run[j]) - _month_index(run[j + 1]) == 1 for j in range(n - 1)):
            return sorted(run)
    raise ValueError(f"no run of {n} consecutive months with both ABS-EE and 10-D")


def _text(el: Any) -> str:
    """Whitespace-trimmed text content of an lxml element (all descendants)."""
    return "".join(el.itertext()).strip()


def parse_filing_index(page_html: str | bytes) -> list[IndexDocument]:
    """Parse the document table(s) of an EDGAR ``-index.htm`` page.

    Columns are: Seq, Description, Document (link), Type, Size. Links to inline-XBRL
    documents are wrapped as ``/ix?doc=/Archives/...``; we unwrap them to the raw file.
    """
    doc = html.fromstring(page_html)
    out: list[IndexDocument] = []
    for table in doc.iter("table"):
        if "tableFile" not in (table.get("class") or ""):
            continue
        for tr in table.iter("tr"):
            cells = [c for c in tr if c.tag == "td"]
            if len(cells) < 4:
                continue
            links = [a.get("href") for a in cells[2].iter("a") if a.get("href")]
            if not links:
                continue
            href = str(links[0])
            if href.startswith("/ix?doc="):
                href = href[len("/ix?doc=") :]
            size_txt = _text(cells[4]) if len(cells) > 4 else ""
            out.append(
                IndexDocument(
                    seq=_text(cells[0]),
                    description=_text(cells[1]),
                    filename=href.rsplit("/", 1)[-1],
                    doc_type=_text(cells[3]),
                    size=int(size_txt) if size_txt.isdigit() else None,
                    url=href if href.startswith("http") else SEC_BASE + href,
                )
            )
    return out


def wanted_documents(form: str, docs: Sequence[IndexDocument]) -> list[IndexDocument]:
    """Filter index documents down to the ones we keep for this form type."""
    prefixes = WANTED_DOC_TYPES.get(form)
    if prefixes is None:
        raise KeyError(f"no document policy for form {form!r}; add it to WANTED_DOC_TYPES")
    return [d for d in docs if d.doc_type and d.doc_type.startswith(prefixes)]


# --------------------------------------------------------------------------------------
# Rate limiting
# --------------------------------------------------------------------------------------


class RateLimiter:
    """Enforce a minimum spacing between consecutive calls.

    TODO(keshav): exercise (docs/notes/M0.md). Delete the body of ``wait``, re-implement
    until tests/unit/test_edgar.py::TestRateLimiter passes, then compare with
    docs/solutions/M0_rate_limiter.py.

    ``wait()`` blocks (via the injected ``sleep``) until at least ``1 / max_rps`` seconds
    have passed since the previous ``wait()`` returned. The first call never sleeps.
    ``clock`` and ``sleep`` are injectable so tests run instantly with a fake clock.
    """

    def __init__(
        self,
        max_rps: float,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if max_rps <= 0:
            raise ValueError("max_rps must be positive")
        self.min_interval = 1.0 / max_rps
        self._clock = clock
        self._sleep = sleep
        self._last: float | None = None

    def wait(self) -> None:
        now = self._clock()
        if self._last is not None:
            remaining = self.min_interval - (now - self._last)
            if remaining > 0:
                self._sleep(remaining)
                now = self._clock()
        self._last = now


# --------------------------------------------------------------------------------------
# HTTP client + cache
# --------------------------------------------------------------------------------------


class EdgarClient:
    """Rate-limited HTTP client for EDGAR with retry/backoff on 429 and 5xx."""

    RETRY_STATUSES = frozenset({429, 500, 502, 503, 504})

    def __init__(
        self,
        user_agent: str,
        max_rps: float = 2.0,
        max_retries: int = 4,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if "@" not in user_agent:
            raise ValueError("EDGAR requires a User-Agent with a contact email (SEC_USER_AGENT)")
        self._http = httpx.Client(
            headers={"User-Agent": user_agent, "Accept-Encoding": "gzip, deflate"},
            timeout=httpx.Timeout(60.0, read=300.0),
            follow_redirects=True,
            transport=transport,
        )
        self._limiter = RateLimiter(max_rps, sleep=sleep)
        self._sleep = sleep
        self.max_retries = max_retries
        self.request_count = 0

    def close(self) -> None:
        self._http.close()

    def _request(self, url: str) -> httpx.Response:
        for attempt in range(self.max_retries + 1):
            self._limiter.wait()
            self.request_count += 1
            resp = self._http.get(url)
            if resp.status_code not in self.RETRY_STATUSES:
                resp.raise_for_status()
                return resp
            if attempt == self.max_retries:
                resp.raise_for_status()
            retry_after = resp.headers.get("Retry-After", "")
            delay = float(retry_after) if retry_after.isdigit() else 2.0 * 2**attempt
            self._sleep(min(delay, 60.0))
        raise AssertionError("unreachable")

    def get_bytes(self, url: str) -> bytes:
        return self._request(url).content

    def get_json(self, url: str) -> Any:
        return self._request(url).json()

    def download_to(self, url: str, dest: Path) -> tuple[str, int]:
        """Stream ``url`` to ``dest`` atomically (temp file + rename). Returns (sha256, bytes)."""
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_suffix(dest.suffix + ".part")
        for attempt in range(self.max_retries + 1):
            self._limiter.wait()
            self.request_count += 1
            with self._http.stream("GET", url) as resp:
                if resp.status_code in self.RETRY_STATUSES and attempt < self.max_retries:
                    self._sleep(2.0 * 2**attempt)
                    continue
                resp.raise_for_status()
                h = hashlib.sha256()
                n = 0
                with tmp.open("wb") as fh:
                    for chunk in resp.iter_bytes(chunk_size=1 << 20):
                        fh.write(chunk)
                        h.update(chunk)
                        n += len(chunk)
            tmp.replace(dest)
            return h.hexdigest(), n
        raise AssertionError("unreachable")


class RawCache:
    """Local cache of EDGAR files under ``<root>/<cik>/<accession>/<filename>``.

    ``<root>/manifest.jsonl`` has one JSON line per cached file. A file counts as cached only
    if it is in the manifest *and* exists on disk with the recorded size, so an interrupted
    download (left as ``.part``) is retried.
    """

    def __init__(self, root: Path) -> None:
        self.root = root
        self.manifest_path = root / "manifest.jsonl"
        self._entries: dict[str, dict[str, Any]] = {}
        if self.manifest_path.exists():
            for line in self.manifest_path.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    e = json.loads(line)
                    self._entries[e["path"]] = e

    def path_for(self, cik: str, accession: str, filename: str) -> Path:
        return self.root / cik.zfill(10) / accession / filename

    def is_cached(self, path: Path) -> bool:
        e = self._entries.get(path.relative_to(self.root).as_posix())
        return e is not None and path.exists() and path.stat().st_size == e["bytes"]

    def record(self, path: Path, url: str, sha256: str, nbytes: int, **meta: Any) -> None:
        rel = path.relative_to(self.root).as_posix()
        entry = {
            "path": rel,
            "url": url,
            "sha256": sha256,
            "bytes": nbytes,
            "fetched_at": datetime.now(UTC).isoformat(timespec="seconds"),
            **meta,
        }
        self._entries[rel] = entry
        self.root.mkdir(parents=True, exist_ok=True)
        with self.manifest_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, sort_keys=True) + "\n")

    def entries(self) -> list[dict[str, Any]]:
        return list(self._entries.values())


def fetch_submissions(client: EdgarClient, cache_root: Path, cik: str, refresh: bool) -> Any:
    """Return a registrant's submissions JSON, cached at ``<root>/<cik>/submissions.json``.

    The submissions list grows every month, so it is the one thing we re-fetch on request
    (``refresh=True``); filings themselves are immutable once accepted.
    """
    cik10 = cik.zfill(10)
    path = cache_root / cik10 / "submissions.json"
    if path.exists() and not refresh:
        return json.loads(path.read_text(encoding="utf-8"))
    data = client.get_json(f"{SUBMISSIONS_BASE}/CIK{cik10}.json")
    pages = [data["filings"]["recent"]]
    for extra in data["filings"].get("files", []):
        pages.append(client.get_json(f"{SUBMISSIONS_BASE}/{extra['name']}"))
    data["_merged_filings"] = merge_submission_pages(pages)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")
    return data


def fetch_filing(
    client: EdgarClient, cache: RawCache, filing: FilingRef, log: Callable[[str], None] = print
) -> list[Path]:
    """Download the wanted documents of one filing (plus its index page) into the cache."""
    index_path = cache.path_for(filing.cik, filing.accession, "_index.htm")
    if cache.is_cached(index_path):
        page = index_path.read_bytes()
    else:
        sha, n = client.download_to(filing.index_url, index_path)
        cache.record(index_path, filing.index_url, sha, n, form=filing.form, kind="index")
        page = index_path.read_bytes()

    docs = wanted_documents(filing.form, parse_filing_index(page))
    if not docs:
        raise RuntimeError(f"{filing.accession}: no wanted documents found in index")
    paths = []
    for d in docs:
        dest = cache.path_for(filing.cik, filing.accession, d.filename)
        paths.append(dest)
        if cache.is_cached(dest):
            log(f"  cached  {filing.form:7s} {d.doc_type:8s} {d.filename}")
            continue
        size = f"{d.size / 1e6:.1f} MB" if d.size else "?"
        log(f"  fetch   {filing.form:7s} {d.doc_type:8s} {d.filename} ({size})")
        sha, n = client.download_to(d.url, dest)
        if n == 0:
            raise RuntimeError(f"{d.url}: empty response")
        if d.size is not None and n != d.size:
            # Observed on real filings: the index Size column can differ from the served
            # bytes by ~100 bytes for HTML documents. Record both sizes; don't fail.
            log(f"  WARNING size mismatch: index {d.size} vs downloaded {n} bytes")
        cache.record(
            dest,
            d.url,
            sha,
            n,
            index_size=d.size,
            form=filing.form,
            doc_type=d.doc_type,
            report_date=filing.report_date.isoformat() if filing.report_date else None,
            filing_date=filing.filing_date.isoformat(),
        )
    return paths
