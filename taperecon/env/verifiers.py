"""Deterministic task verifiers. Each returns (score in [0, 1], detail dict)."""

from __future__ import annotations

from typing import Any

from taperecon.env.corrupt import ERROR_TYPES, ErrorLabel
from taperecon.rules.dsl import RuleSet, verify_ruleset
from taperecon.rules.evaluate import score_extraction

HALLUCINATION_PENALTY = 0.1  # per finding / loan id that does not exist in the data (capped)

__all__ = [
    "ERROR_TYPES",
    "score_column_mapping",
    "score_error_detection",
    "score_root_cause",
    "score_rules",
]


def _f1(tp: int, n_pred: int, n_true: int) -> tuple[float, float, float]:
    p = tp / n_pred if n_pred else 0.0
    r = tp / n_true if n_true else 0.0
    return p, r, (2 * p * r / (p + r) if p + r else 0.0)


def score_error_detection(
    findings: list[dict[str, Any]], truth: list[ErrorLabel], valid_ids: set[str]
) -> tuple[float, dict[str, Any]]:
    """A finding is a true positive if (loan_id, type) matches an unused label. F1 over
    findings, minus 0.1 per hallucinated loan id (not in the tape), floored at 0."""
    remaining = {(lab.loan_ids[0], lab.type): lab.error_id for lab in truth}
    tp = 0
    hallucinated = 0
    seen = set()
    for f in findings:
        key = (str(f.get("loan_id")), str(f.get("type")))
        if key in seen:
            continue
        seen.add(key)
        if key[0] not in valid_ids:
            hallucinated += 1
        if key in remaining:
            tp += 1
            del remaining[key]
    p, r, f1 = _f1(tp, len(seen), len(truth))
    score = max(0.0, f1 - HALLUCINATION_PENALTY * min(hallucinated, 5))
    return score, {
        "precision": p,
        "recall": r,
        "f1": f1,
        "hallucinated_ids": hallucinated,
        "missed": sorted(remaining.values()),
    }


def score_column_mapping(
    mappings: list[dict[str, Any]], truth: dict[str, Any]
) -> tuple[float, dict[str, Any]]:
    """Exact-match accuracy per source column (junk must map to None). Unknown source columns
    count as hallucinations and are penalised."""
    pred = {str(m.get("source")): m.get("canonical") for m in mappings}
    correct = sum(1 for c, t in truth.items() if pred.get(c, "__missing__") == t.canonical)
    hallucinated = sum(1 for c in pred if c not in truth)
    acc = correct / len(truth) if truth else 0.0
    return max(0.0, acc - HALLUCINATION_PENALTY * min(hallucinated, 5)), {
        "accuracy": acc,
        "hallucinated_columns": hallucinated,
    }


def score_rules(
    ruleset: RuleSet | dict[str, Any] | None, gold: RuleSet, document_text: str
) -> tuple[float, dict[str, Any]]:
    """F1 on field+operator+threshold vs gold, minus 0.1 per rule whose quote is not in the
    document (an uncited / hallucinated claim)."""
    if ruleset is None:
        return 0.0, {"f1": 0.0}
    rs = ruleset if isinstance(ruleset, RuleSet) else RuleSet.model_validate(ruleset)
    sc = score_extraction(rs, gold)
    bad_quotes = len(verify_ruleset(rs, document_text))
    return max(0.0, sc.f1 - HALLUCINATION_PENALTY * min(bad_quotes, 5)), {
        "precision": sc.precision,
        "recall": sc.recall,
        "f1": sc.f1,
        "uncited": bad_quotes,
    }


def score_root_cause(
    loan_ids: list[str], truth: ErrorLabel, valid_ids: set[str]
) -> tuple[float, dict[str, Any]]:
    """Jaccard similarity between submitted and true loan sets; hallucinated ids penalised."""
    pred = {str(x) for x in loan_ids}
    true = set(truth.loan_ids)
    jac = len(pred & true) / len(pred | true) if pred | true else 0.0
    hallucinated = len(pred - valid_ids)
    return max(0.0, jac - HALLUCINATION_PENALTY * min(hallucinated, 5)), {
        "jaccard": jac,
        "exact": pred == true,
        "hallucinated_ids": hallucinated,
    }
