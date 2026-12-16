"""Deterministic rule engine: apply approved rules to a tape.

* Eligibility (``per_loan``): every loan in scope gets pass/fail per rule, with the actual
  value in the reason. Scope: rules ``as_of="cutoff"`` run on the cutoff tape only; rules
  ``as_of="every_period"`` run on loans active at period end. A missing or unparseable value is
  a separate outcome ("unknown"), never silently a pass or a fail.
* Triggers (``pool_ratio``): pool quantities are computed here with ``Decimal`` and the
  condition is evaluated; TRUE means the trigger is MET.
"""

from __future__ import annotations

from collections import Counter
from decimal import Decimal, InvalidOperation
from typing import Any, Literal

import pandas as pd
from pydantic import BaseModel

from taperecon.analytics.metrics import ZERO, dec, pool_balance_end, ratio
from taperecon.rules.dsl import Rule

Outcome = Literal["pass", "fail", "unknown"]


def _missing(v: Any) -> bool:
    return v is None or v is pd.NA or (isinstance(v, float) and v != v)


def _coerce(v: Any) -> Decimal | str:
    if isinstance(v, bool):
        return str(v).lower()
    if isinstance(v, Decimal):
        return v
    if isinstance(v, int | float):
        return Decimal(str(v))
    s = str(v).strip()
    try:
        return Decimal(s)
    except InvalidOperation:
        return s.lower()


def evaluate_condition(value: Any, operator: str, threshold: Any) -> bool | None:
    """Evaluate ``value <operator> threshold``. Returns None when the comparison is impossible
    (missing value, or a non-numeric value with an ordering operator).

    TODO(keshav): exercise (docs/notes/M4.md). Delete the body, re-implement until
    tests/unit/test_rules.py::TestEvaluateCondition passes, then compare with
    docs/solutions/M4_evaluate_condition.py.

    Numbers compare as Decimal (so 650 == Decimal("650.0")); strings and booleans compare as
    lower-case strings ("false" == False). ``in``/``not_in`` take a list; ``between`` takes
    [low, high], inclusive.
    """
    if _missing(value):
        return None
    v = _coerce(value)
    if operator in ("in", "not_in"):
        opts = {_coerce(t) for t in threshold}
        return (v in opts) if operator == "in" else (v not in opts)
    if operator == "between":
        lo, hi = (_coerce(t) for t in threshold)
        if not all(isinstance(x, Decimal) for x in (v, lo, hi)):
            return None
        return bool(lo <= v <= hi)  # type: ignore[operator]
    t = _coerce(threshold)
    if operator == "==":
        return v == t
    if not (isinstance(v, Decimal) and isinstance(t, Decimal)):
        return None
    return {"<=": v <= t, ">=": v >= t, "<": v < t, ">": v > t}[operator]


class LoanFailure(BaseModel):
    asset_number: str
    rule_id: str
    value: str
    reason: str


class RuleResult(BaseModel):
    rule_id: str
    description: str
    kind: str
    period: str
    in_scope: int
    passed: int
    failed: int
    unknown: int
    examples: list[LoanFailure]
    # triggers
    quantity: Decimal | None = None
    met: bool | None = None


def apply_loan_rule(
    rule: Rule, df: pd.DataFrame, period: str, max_examples: int = 10
) -> tuple[RuleResult, list[LoanFailure]]:
    end = dec(df["reportingPeriodActualEndBalanceAmount"])
    scope = [True] * len(df) if rule.as_of == "cutoff" else [b > ZERO for b in end]
    counts: Counter[Outcome] = Counter()
    failures: list[LoanFailure] = []
    for in_scope, asset, value in zip(scope, df["assetNumber"], df[rule.field], strict=True):
        if not in_scope:
            continue
        ok = evaluate_condition(value, rule.operator, rule.threshold)
        outcome: Outcome = "unknown" if ok is None else ("pass" if ok else "fail")
        counts[outcome] += 1
        if outcome != "pass":
            failures.append(
                LoanFailure(
                    asset_number=str(asset),
                    rule_id=rule.rule_id,
                    value="(missing)" if _missing(value) else str(value),
                    reason=f"{rule.field}={value!s} {'is not' if outcome == 'fail' else 'cannot be checked:'} {rule.operator} {rule.threshold}",
                )
            )
    res = RuleResult(
        rule_id=rule.rule_id,
        description=rule.description,
        kind=rule.kind,
        period=period,
        in_scope=sum(scope),
        passed=counts["pass"],
        failed=counts["fail"],
        unknown=counts["unknown"],
        examples=failures[:max_examples],
    )
    return res, failures


def pool_quantity(
    name: str, df: pd.DataFrame, cutoff_pool_balance: Decimal | None
) -> Decimal | None:
    end = dec(df["reportingPeriodActualEndBalanceAmount"])
    pool = pool_balance_end(df)
    if name == "dpd_61_plus_balance_pct_of_pool":
        dpd = df["currentDelinquencyStatus"]
        bal = sum(
            (
                b
                for b, d in zip(end, dpd, strict=True)
                if b > ZERO and not _missing(d) and int(d) >= 61
            ),
            ZERO,
        )
        return ratio(bal, pool)
    if name == "pool_balance_pct_of_cutoff":
        return None if not cutoff_pool_balance else ratio(pool, cutoff_pool_balance)
    raise KeyError(name)


def apply_trigger(
    rule: Rule, df: pd.DataFrame, period: str, cutoff_pool_balance: Decimal | None
) -> RuleResult:
    q = pool_quantity(rule.field, df, cutoff_pool_balance)
    met = None if q is None else evaluate_condition(q, rule.operator, rule.threshold)
    return RuleResult(
        rule_id=rule.rule_id,
        description=rule.description,
        kind=rule.kind,
        period=period,
        in_scope=1,
        passed=0,
        failed=0,
        unknown=0 if q is not None else 1,
        examples=[],
        quantity=q,
        met=met,
    )


def rule_columns(rules: list[Rule]) -> list[str]:
    """Tape columns needed to apply ``rules``, so callers can load just these."""
    always = {"assetNumber", "reportingPeriodActualEndBalanceAmount", "currentDelinquencyStatus"}
    return sorted(always | {r.field for r in rules if r.basis == "per_loan"})


def apply_rules(
    rules: list[Rule],
    df: pd.DataFrame,
    period: str,
    is_cutoff: bool,
    cutoff_pool_balance: Decimal | None,
) -> tuple[list[RuleResult], list[LoanFailure]]:
    results: list[RuleResult] = []
    failures: list[LoanFailure] = []
    for r in rules:
        if r.basis == "per_loan":
            if (r.as_of == "cutoff") != is_cutoff:
                continue
            res, f = apply_loan_rule(r, df, period)
            results.append(res)
            failures += f
        elif r.basis == "pool_ratio" and not is_cutoff:
            results.append(apply_trigger(r, df, period, cutoff_pool_balance))
    return results, failures
