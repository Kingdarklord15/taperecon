"""Eval regression gate: evals as tests. Fails (exit 1) if any agent's score drops.

    uv run python scripts/eval_gate.py            # check against results/eval_baseline.json
    uv run python scripts/eval_gate.py --update   # accept the current scores as the new baseline

Runs the evaluation suite on the committed sample (CI-sized, a few seconds), then compares each
(task, agent) score with the committed baseline. A drop of more than ``--tolerance`` fails the
build, so a change that makes an agent worse can't be merged silently. Improvements are reported;
commit them with ``--update``. Every episode is determined by (task, seed), so the scores are
exactly reproducible and the tolerance only absorbs floating-point noise.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASELINE = ROOT / "results" / "eval_baseline.json"
SEEDS = "0-9"


def run_suite() -> dict[str, float]:
    py = [sys.executable]
    for cmd in (
        ["scripts/crack_tapes.py", "--deal", "carmax-2025-2", "--sample", "--no-db"],
        ["scripts/run_eval.py", "--sample", "--seeds", SEEDS],
    ):
        r = subprocess.run([*py, *cmd], cwd=ROOT, capture_output=True, encoding="utf-8")
        if r.returncode:
            sys.stderr.write(r.stdout + r.stderr)
            raise SystemExit(f"eval gate: {' '.join(cmd)} failed")
    rows = json.loads((ROOT / "results" / "leaderboard_sample.json").read_text(encoding="utf-8"))
    return {f"{r['task']} / {r['agent']}": round(float(r["score"]), 6) for r in rows}


def compare(
    base: dict[str, float], now: dict[str, float], tol: float
) -> tuple[list[str], list[str]]:
    """(regressions, improvements) as readable lines. A missing agent counts as a regression."""
    bad, good = [], []
    for k, b in sorted(base.items()):
        if k not in now:
            bad.append(f"{k}: missing (baseline {b:.3f})")
        elif now[k] < b - tol:
            bad.append(f"{k}: {b:.3f} -> {now[k]:.3f}")
        elif now[k] > b + tol:
            good.append(f"{k}: {b:.3f} -> {now[k]:.3f}")
    good += [f"{k}: new agent, {v:.3f}" for k, v in sorted(now.items()) if k not in base]
    return bad, good


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--update", action="store_true")
    ap.add_argument("--tolerance", type=float, default=0.005)
    a = ap.parse_args()
    now = run_suite()
    if a.update or not BASELINE.exists():
        BASELINE.write_text(
            json.dumps({"seeds": SEEDS, "scores": now}, indent=1) + "\n", encoding="utf-8"
        )
        print(f"baseline written: {len(now)} scores")
        return 0
    base = json.loads(BASELINE.read_text(encoding="utf-8"))["scores"]
    bad, good = compare(base, now, a.tolerance)
    for line in good:
        print(f"improved  {line}")
    for line in bad:
        print(f"REGRESSED {line}")
    print(f"eval gate: {len(base) - len(bad)}/{len(base)} scores held, {len(bad)} regressions")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
