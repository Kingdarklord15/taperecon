"""Score an extracted RuleSet against the hand-labelled gold set.

A predicted structured rule matches a gold rule when field, operator and threshold agree
(numbers within 1e-9; lists compared as sets; strings case-insensitively). Each gold rule can
be matched at most once. Precision = matched / predicted, recall = matched / gold.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel

from taperecon.rules.dsl import Rule, RuleSet


def _norm_threshold(t: Any) -> Any:
    if isinstance(t, list):
        return frozenset(_norm_threshold(x) for x in t)
    if isinstance(t, bool):
        return str(t).lower()
    if isinstance(t, int | float):
        return round(float(t), 9)
    s = str(t).strip().lower()
    try:
        return round(float(s), 9)
    except ValueError:
        return s


def rule_key(r: Rule) -> tuple[str, str, Any]:
    return (r.field, r.operator, _norm_threshold(r.threshold))


class ExtractionScore(BaseModel):
    predicted: int
    gold: int
    matched: int
    precision: float
    recall: float
    f1: float
    matched_ids: list[tuple[str, str]]  # (predicted id, gold id)
    false_positives: list[str]
    missed: list[str]
    unstructured_predicted: int


def score_extraction(pred: RuleSet, gold: RuleSet) -> ExtractionScore:
    remaining = {g.rule_id: rule_key(g) for g in gold.rules}
    matched: list[tuple[str, str]] = []
    fps: list[str] = []
    for p in pred.rules:
        k = rule_key(p)
        hit = next((gid for gid, gk in remaining.items() if gk == k), None)
        if hit is None:
            fps.append(p.rule_id)
        else:
            matched.append((p.rule_id, hit))
            del remaining[hit]
    n_pred, n_gold, m = len(pred.rules), len(gold.rules), len(matched)
    prec = m / n_pred if n_pred else 0.0
    rec = m / n_gold if n_gold else 0.0
    f1 = 2 * prec * rec / (prec + rec) if prec + rec else 0.0
    return ExtractionScore(
        predicted=n_pred,
        gold=n_gold,
        matched=m,
        precision=prec,
        recall=rec,
        f1=f1,
        matched_ids=matched,
        false_positives=fps,
        missed=sorted(remaining),
        unstructured_predicted=len(pred.unstructured),
    )
