"""Is the column mapper's confidence trustworthy, and where should it hand off to a human?

    uv run python scripts/calibration.py [--target 0.99] [--dev 0-49] [--test 100-129]

For every messy column on every seed we record the mapper's confidence, whether the code
validation gate passed, and whether the mapping was right. Then:

1. Reliability: bin by confidence and compare mean confidence with observed accuracy (ECE).
2. Deferral policy: auto-accept a mapping only if the gate passes and confidence >= t. The
   threshold t is chosen on the DEV seeds as the lowest value whose auto-accept accuracy reaches
   ``--target``; it is then evaluated once on the held-out TEST seeds. Choosing and reporting on
   different seeds keeps the reported number honest.
3. Calibration: fit isotonic regression (taperecon/ingest/calibrate.py) on the DEV seeds, apply
   it to TEST, and repeat 1-2 with calibrated probabilities. Thresholds then read as
   "probability the mapping is right".

Writes results/calibration.{md,json}.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from concurrent.futures import ProcessPoolExecutor
from datetime import date
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from taperecon.config import Settings
from taperecon.console import use_utf8_output
from taperecon.ingest.calibrate import IsotonicCalibrator
from taperecon.ingest.column_mapper import baseline_map, build_profiles, validate_mapping
from taperecon.ingest.store import load_processed_tapes
from taperecon.synth.messify import FIELDS, messify

ROOT = Path(__file__).resolve().parents[1]
PROFILE_PERIOD = date(2026, 9, 30)  # value ranges are learned from this month
MESSY_PERIOD = date(2026, 10, 31)  # messy tapes are generated from this month
THRESHOLDS = [round(i / 200, 3) for i in range(201)]  # 0.000, 0.005, ..., 1.000
_CTX: tuple[Any, ...] | None = None


def _init(ctx: tuple[Any, ...]) -> None:
    global _CTX
    _CTX = ctx


def _records(seed: int) -> list[dict[str, Any]]:
    """One record per messy column: confidence, gate result, correctness."""
    assert _CTX is not None
    source, profiles, rows = _CTX
    m = messify(source, seed=seed, n_rows=rows)
    out = []
    for x in baseline_map(m.df, profiles, "combined"):
        v = validate_mapping(x, m.df, profiles, min_conf=0.0)  # confidence handled by the policy
        out.append(
            {
                "seed": seed,
                "confidence": x.confidence,
                "gate": not v.needs_review,
                "correct": m.truth[x.source].canonical == x.canonical,
            }
        )
    return out


def reliability(recs: list[dict[str, Any]], bins: int = 10) -> tuple[list[dict[str, Any]], float]:
    """Equal-width confidence bins; ECE = Σ (n_b / N) |accuracy_b - confidence_b|."""
    out, ece = [], 0.0
    for b in range(bins):
        lo, hi = b / bins, (b + 1) / bins
        sel = [
            r
            for r in recs
            if lo <= r["confidence"] < hi or (b == bins - 1 and r["confidence"] == 1)
        ]
        if not sel:
            continue
        conf = sum(r["confidence"] for r in sel) / len(sel)
        acc = sum(r["correct"] for r in sel) / len(sel)
        ece += len(sel) / len(recs) * abs(acc - conf)
        out.append({"lo": lo, "hi": hi, "n": len(sel), "confidence": conf, "accuracy": acc})
    return out, ece


def policy_curve(recs: list[dict[str, Any]], gate: bool = True) -> list[dict[str, Any]]:
    """For each threshold t: share of columns auto-accepted (coverage) and their accuracy."""
    out = []
    for t in THRESHOLDS:
        auto = [r for r in recs if r["confidence"] >= t and (r["gate"] or not gate)]
        acc = sum(r["correct"] for r in auto) / len(auto) if auto else None
        out.append({"threshold": t, "coverage": len(auto) / len(recs), "accuracy": acc})
    return out


def pick_threshold(curve: list[dict[str, Any]], target: float) -> float | None:
    """Lowest threshold whose auto-accept accuracy reaches the target (max coverage)."""
    for p in curve:
        if p["accuracy"] is not None and p["accuracy"] >= target:
            return float(p["threshold"])
    return None


def _fa(v: float | None) -> str:
    return "–" if v is None else f"{v:.1%}"


def _seeds(spec: str) -> list[int]:
    lo, hi = (int(x) for x in spec.split("-"))
    return list(range(lo, hi + 1))


def main() -> int:
    use_utf8_output()
    ap = argparse.ArgumentParser()
    ap.add_argument("--deal", default="carmax-2025-2")
    ap.add_argument("--dev", default="0-49")
    ap.add_argument("--test", default="100-129")
    ap.add_argument("--rows", type=int, default=500)
    ap.add_argument("--target", type=float, default=0.99)
    ap.add_argument("--sample", action="store_true")
    a = ap.parse_args()
    s = Settings()
    tapes = load_processed_tapes(
        s.processed_dir,
        a.deal + ("-sample" if a.sample else ""),
        columns=list(FIELDS),
        periods=[PROFILE_PERIOD, MESSY_PERIOD],
    )
    active = {
        k: v[v["reportingPeriodActualEndBalanceAmount"].astype(float) > 0] for k, v in tapes.items()
    }
    ctx = (active[MESSY_PERIOD], build_profiles(active[PROFILE_PERIOD]), a.rows)
    dev_s, test_s = _seeds(a.dev), _seeds(a.test)
    with ProcessPoolExecutor(
        max_workers=os.cpu_count() or 1, initializer=_init, initargs=(ctx,)
    ) as ex:
        dev = [r for rs in ex.map(_records, dev_s) for r in rs]
        test = [r for rs in ex.map(_records, test_s) for r in rs]

    bins, ece = reliability(test)
    dev_curve, test_curve = policy_curve(dev), policy_curve(test)
    t = pick_threshold(dev_curve, a.target)
    chosen = next((p for p in test_curve if p["threshold"] == t), None)
    no_gate = policy_curve(test, gate=False)

    cal = IsotonicCalibrator.fit([r["confidence"] for r in dev], [r["correct"] for r in dev])
    cdev = [{**r, "confidence": cal.predict(r["confidence"])} for r in dev]
    ctest = [{**r, "confidence": cal.predict(r["confidence"])} for r in test]
    cbins, cece = reliability(ctest)
    ct = pick_threshold(policy_curve(cdev), a.target)
    ccurve = policy_curve(ctest)
    cchosen = next((p for p in ccurve if p["threshold"] == ct), None)
    result = {
        "target_accuracy": a.target,
        "dev_seeds": a.dev,
        "test_seeds": a.test,
        "n_dev_columns": len(dev),
        "n_test_columns": len(test),
        "ece": ece,
        "reliability": bins,
        "chosen_threshold": t,
        "test_at_threshold": chosen,
        "test_curve": test_curve,
        "test_curve_no_gate": no_gate,
        "calibrated": {
            "ece": cece,
            "reliability": cbins,
            "chosen_threshold": ct,
            "test_at_threshold": cchosen,
            "test_curve": ccurve,
            "map": {"xs": cal.xs, "ps": cal.ps},
        },
    }
    md = [
        "# Confidence calibration and human deferral (column mapping)",
        "",
        f"Generated by `scripts/calibration.py`. Mapper: baseline name + fingerprint. Threshold chosen on dev seeds {a.dev} ({len(dev)} columns) for a target auto-accept accuracy of {a.target:.0%}, then evaluated once on held-out test seeds {a.test} ({len(test)} columns).",
        "",
        f"- **Expected calibration error (test): {ece:.3f}** (0 = confidence equals accuracy).",
    ]
    if chosen and t is not None:
        md += [
            f"- **Policy:** auto-accept when the validation gate passes and confidence ≥ {t:.2f}; otherwise send to a person.",
            f"- **On test:** {chosen['coverage']:.1%} of columns auto-accepted at {chosen['accuracy']:.1%} accuracy; {1 - chosen['coverage']:.1%} go to a person.",
        ]
    else:
        md.append(
            f"- No threshold reaches {a.target:.0%} on the dev seeds; everything goes to a person."
        )
    if cchosen and ct is not None:
        md.append(
            f"- **After isotonic calibration** (fitted on dev): ECE {cece:.3f}. Auto-accepting at a calibrated "
            f"probability ≥ {ct:.3f} covers {cchosen['coverage']:.1%} of test columns at {cchosen['accuracy']:.1%} accuracy."
        )
    md += [
        "",
        "## Reliability (test seeds)",
        "",
        "| Confidence bin | Columns | Mean confidence | Accuracy |",
        "|---|---|---|---|",
    ]
    md += [
        f"| {b['lo']:.1f}–{b['hi']:.1f} | {b['n']} | {b['confidence']:.3f} | {b['accuracy']:.3f} |"
        for b in bins
    ]
    md += [
        "",
        "## Coverage vs accuracy (test seeds)",
        "",
        "| Threshold | Auto-accepted (gate on) | Accuracy (gate on) | Auto-accepted (no gate) | Accuracy (no gate) |",
        "|---|---|---|---|---|",
    ]
    for p, q in zip(test_curve, no_gate, strict=True):
        if round(p["threshold"] * 20, 6) % 1:  # table shows every 0.05; the JSON keeps all
            continue
        md.append(
            f"| {p['threshold']:.2f} | {p['coverage']:.1%} | {_fa(p['accuracy'])} | {q['coverage']:.1%} | {_fa(q['accuracy'])} |"
        )
    if not a.sample:
        (ROOT / "results" / "calibration.md").write_text("\n".join(md) + "\n", encoding="utf-8")
        (ROOT / "results" / "calibration.json").write_text(
            json.dumps(result, indent=1), encoding="utf-8"
        )
    print("\n".join(md[:8]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
