"""Run the whole project in one command, fastest path first, with a timing summary.

    uv run python scripts/run_all.py                 # sample data: fast, no downloads, no DB
    uv run python scripts/run_all.py --full          # real EDGAR data (downloads once, cached)
    uv run python scripts/run_all.py --full --no-eval

Steps that are already up to date are cheap: tapes are only re-cracked when the source file or
the cracker code changed (fingerprint), and EDGAR files are never re-downloaded.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PY = [sys.executable]


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument(
        "--full",
        action="store_true",
        help="use the real EDGAR data instead of the committed sample",
    )
    p.add_argument("--no-eval", action="store_true", help="skip the evaluation leaderboards")
    p.add_argument(
        "--db", action="store_true", help="also load Postgres (needs `docker compose up -d db`)"
    )
    a = p.parse_args()
    deal = ["--deal", "carmax-2025-2"]
    sample = [] if a.full else ["--sample"]
    steps: list[tuple[str, list[str]]] = []
    if a.full:
        steps += [
            (
                "fetch EDGAR filings (cached)",
                ["scripts/fetch_edgar.py", "--cik", "0002063979", "--latest-paired", "3"],
            ),
            (
                "fetch cutoff tape (cached)",
                [
                    "scripts/fetch_edgar.py",
                    "--cik",
                    "0002063979",
                    "--start",
                    "2025-03-01",
                    "--end",
                    "2025-03-31",
                    "--no-prospectus",
                ],
            ),
        ]
    steps += [
        (
            "crack tapes + data quality",
            ["scripts/crack_tapes.py", *deal, *sample, *([] if a.db else ["--no-db"])],
        ),
        ("pool metrics", ["scripts/compute_metrics.py", *deal, *sample]),
        ("reconcile vs servicer report", ["scripts/reconcile.py", *deal, *sample]),
    ]
    if a.full:
        steps += [
            ("apply deal rules", ["scripts/rules.py", "apply", *deal]),
            ("investigate breaks", ["scripts/investigate.py", *deal]),
        ]
        if not a.no_eval:
            steps += [
                ("rule extraction eval", ["scripts/rules.py", "eval", *deal]),
                ("column mapping eval", ["scripts/eval_mapping.py"]),
                ("leaderboard", ["scripts/run_eval.py"]),
            ]
        steps.append(("build UI bundle", ["scripts/build_demo_bundle.py"]))
    timings = []
    t_all = time.time()
    for name, cmd in steps:
        t0 = time.time()
        print(f"> {name}", flush=True)
        r = subprocess.run([*PY, *cmd], cwd=ROOT, capture_output=True, encoding="utf-8")
        dt = time.time() - t0
        timings.append((name, dt, r.returncode))
        if r.returncode != 0:
            print(r.stdout[-2000:], r.stderr[-3000:])
            print(f"FAILED: {name} after {dt:.1f}s")
            return r.returncode
        print(f"  done in {dt:.1f}s")
    print("\nTiming summary")
    for name, dt, _ in timings:
        print(f"  {name:32s} {dt:6.1f}s")
    print(f"  {'total':32s} {time.time() - t_all:6.1f}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
