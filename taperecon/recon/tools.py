"""Read-only investigation tools for the Break Investigator.

Tools never accept SQL or code: each takes a small Pydantic-validated argument object and reads
from in-memory tapes, the reconciliation rows, parsed report lines and the approved rule set.
Every call is counted (hard cap) and written to the audit log with input/output hashes.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import date
from decimal import Decimal
from typing import Any, Literal

import pandas as pd
from pydantic import BaseModel, Field

from taperecon.analytics.metrics import ZERO, dec, num, ratio, weighted_average
from taperecon.audit.log import AuditLog, sha
from taperecon.recon.reconcile import ReconRow
from taperecon.reports.servicer import ReportLine
from taperecon.rules.dsl import RuleSet
from taperecon.rules.engine import evaluate_condition
from taperecon.schema.loan import fields_by_name

END = "reportingPeriodActualEndBalanceAmount"


class ToolBudgetExceeded(Exception):
    pass


class Condition(BaseModel):
    field: str
    operator: Literal["<=", ">=", "<", ">", "==", "in", "not_in", "between"]
    value: float | str | list[float] | list[str]


class LoanQuery(BaseModel):
    period: date
    where: list[Condition] = Field(default_factory=list, max_length=5)
    columns: list[str] = Field(default_factory=lambda: ["assetNumber", END], max_length=8)
    limit: int = Field(default=20, ge=1, le=100)


# Alternative metric definitions an investigator may test against a reported figure. Each is a
# named, deterministic function of the tape (no free-form computation).
def _wa_original_term_payments(df: pd.DataFrame) -> Decimal:
    """Σ((originalLoanTerm - gracePeriodNumber + 1) × end) / Σ end: number of scheduled payments
    (prospectus convention) instead of calendar months (EX-103 convention)."""
    t, g = num(df["originalLoanTerm"]), num(df["gracePeriodNumber"])
    return weighted_average(
        [None if a is None or b is None else a - b + 1 for a, b in zip(t, g, strict=True)],
        dec(df[END]),
    )


def _wa_remaining_term_minus_half(df: pd.DataFrame) -> Decimal:
    """Σ((remainingTermToMaturityNumber - 0.5) × end) / Σ end."""
    r = num(df["remainingTermToMaturityNumber"])
    return weighted_average([None if x is None else x - Decimal("0.5") for x in r], dec(df[END]))


def _wa_remaining_term_begin_weighted(df: pd.DataFrame) -> Decimal:
    """Σ(remainingTermToMaturityNumber × begin) / Σ begin."""
    return weighted_average(
        num(df["remainingTermToMaturityNumber"]),
        dec(df["reportingPeriodBeginningLoanBalanceAmount"]),
    )


def _wa_remaining_term_payments(df: pd.DataFrame) -> Decimal:
    """Σ((remainingTermToMaturityNumber - gracePeriodNumber + 1) × end) / Σ end: remaining
    *scheduled payments*, the same payment-count convention that explains WA original term."""
    r, g = num(df["remainingTermToMaturityNumber"]), num(df["gracePeriodNumber"])
    return weighted_average(
        [None if a is None or b is None else a - b + 1 for a, b in zip(r, g, strict=True)],
        dec(df[END]),
    )


def _extended_balance_end(df: pd.DataFrame) -> Decimal:
    """Σ end balance of loans with paymentExtendedNumber > 0 (the metric uses begin balance)."""
    return sum(
        (
            b
            for e, b in zip(df["paymentExtendedNumber"], dec(df[END]), strict=True)
            if pd.notna(e) and int(e) > 0
        ),
        ZERO,
    )


def _charge_offs_net_of_reinstatements(df: pd.DataFrame) -> Decimal:
    """Σ chargedoffPrincipalAmount + Σ otherPrincipalAdjustmentAmount (CarMax reports
    reinstated principal as a negative adjustment, EX-103 Item 3(f)(15))."""
    return sum(dec(df["chargedoffPrincipalAmount"]), ZERO) + sum(
        dec(df["otherPrincipalAdjustmentAmount"]), ZERO
    )


def _pool_balance_excl_credit(df: pd.DataFrame) -> Decimal:
    """Σ max(end balance, 0)."""
    return sum((b for b in dec(df[END]) if b > ZERO), ZERO)


def _interest_plus_other(df: pd.DataFrame) -> Decimal:
    """Σ actualInterestCollectedAmount + Σ actualOtherCollectedAmount."""
    return sum(dec(df["actualInterestCollectedAmount"]), ZERO) + sum(
        dec(df["actualOtherCollectedAmount"]), ZERO
    )


METRIC_VARIANTS: dict[str, tuple[str, Callable[[pd.DataFrame], Decimal]]] = {
    "wa_original_term_payments": ("wa_original_term", _wa_original_term_payments),
    "wa_remaining_term_minus_half": ("wa_remaining_term", _wa_remaining_term_minus_half),
    "wa_remaining_term_begin_weighted": ("wa_remaining_term", _wa_remaining_term_begin_weighted),
    "wa_remaining_term_payments": ("wa_remaining_term", _wa_remaining_term_payments),
    "extended_balance_end": ("extended_balance", _extended_balance_end),
    "charge_offs_net_of_reinstatements": (
        "charged_off_principal",
        _charge_offs_net_of_reinstatements,
    ),
    "pool_balance_excl_credit": ("pool_balance_end", _pool_balance_excl_credit),
    "interest_plus_other": ("interest_collected", _interest_plus_other),
}


class InvestigationTools:
    def __init__(
        self,
        tapes: Mapping[date, pd.DataFrame],
        recon: list[ReconRow],
        report_lines: Mapping[date, list[ReportLine]],
        rules: RuleSet,
        audit: AuditLog | None = None,
        run_id: str = "adhoc",
        max_calls: int = 20,
    ) -> None:
        self.tapes = tapes
        self.recon = recon
        self.report_lines = report_lines
        self.rules = rules
        self.audit = audit
        self.tool_log: list[dict[str, Any]] = []
        self.run_id = run_id
        self.max_calls = max_calls
        self.calls = 0

    def _log(self, tool: str, args: Any, out: Any) -> None:
        # In-memory record of every tool call, in order, for the agent trace (see investigator).
        self.tool_log.append({"tool": tool, "args": args, "result": out})
        if self.audit:
            self.audit.append(
                self.run_id,
                "tool",
                f"tool:{tool}",
                f"{tool} called",
                input_hash=sha(args),
                output_hash=sha(out),
                payload={"args": args},
            )

    def _guard(self) -> None:
        """Every attempted call consumes budget, including ones later rejected as invalid."""
        if self.calls >= self.max_calls:
            raise ToolBudgetExceeded(f"tool budget of {self.max_calls} calls exhausted")
        self.calls += 1

    # --- tools -----------------------------------------------------------------------------
    def query_loans(self, q: LoanQuery) -> dict[str, Any]:
        """Filter one period's loans with validated conditions; returns count, Σ end balance and
        up to ``limit`` rows of the requested columns."""
        self._guard()
        known = set(fields_by_name())
        for name in [c.field for c in q.where] + q.columns:
            if name not in known:
                raise ValueError(f"unknown field {name!r}")
        df = self.tapes[q.period]
        mask = pd.Series(True, index=df.index)
        for c in q.where:
            mask &= df[c.field].map(
                lambda v, c=c: evaluate_condition(v, c.operator, c.value) is True
            )
        hit = df[mask]
        out = {
            "period": q.period.isoformat(),
            "count": len(hit),
            "sum_end_balance": str(sum(dec(hit[END]), ZERO)),
            "rows": hit[q.columns].head(q.limit).astype(str).to_dict("records"),
        }
        self._log("query_loans", q.model_dump(mode="json"), out)
        return out

    def compare_periods(self, metric: str) -> list[dict[str, Any]]:
        """The reconciliation row for ``metric`` in every period (ours, reported, diff)."""
        self._guard()
        out = [
            {
                "period": r.period.isoformat(),
                "ours": str(r.ours),
                "reported": str(r.reported),
                "diff": str(r.diff),
                "status": r.status,
            }
            for r in self.recon
            if r.metric == metric
        ]
        self._log("compare_periods", {"metric": metric}, out)
        return out

    def get_report_cell(self, period: date, line_id: str) -> dict[str, Any]:
        """A parsed servicer-report line with its location and raw text."""
        self._guard()
        line = next((x for x in self.report_lines.get(period, []) if x.line_id == line_id), None)
        out = {"error": f"no line {line_id}"} if line is None else line.model_dump(mode="json")
        self._log("get_report_cell", {"period": period.isoformat(), "line_id": line_id}, out)
        return out

    def get_rule(self, rule_id: str) -> dict[str, Any]:
        self._guard()
        r = next((x for x in self.rules.rules if x.rule_id == rule_id), None)
        out = {"error": f"no rule {rule_id}"} if r is None else r.model_dump(mode="json")
        self._log("get_rule", {"rule_id": rule_id}, out)
        return out

    def loan_history(
        self, asset_number: str, columns: list[str] | None = None
    ) -> list[dict[str, Any]]:
        """One loan across all periods."""
        self._guard()
        cols = columns or [
            END,
            "reportingPeriodBeginningLoanBalanceAmount",
            "currentDelinquencyStatus",
            "zeroBalanceCode",
        ]
        out = []
        for p, df in sorted(self.tapes.items()):
            row = df[df["assetNumber"] == asset_number]
            if len(row):
                out.append({"period": p.isoformat(), **{c: str(row.iloc[0][c]) for c in cols}})
        self._log("loan_history", {"asset_number": asset_number}, out)
        return out

    def compute_variant(self, period: date, variant: str) -> dict[str, Any]:
        """Compute a named alternative definition of a metric (see METRIC_VARIANTS)."""
        self._guard()
        metric, fn = METRIC_VARIANTS[variant]
        value = fn(self.tapes[period])
        out = {
            "variant": variant,
            "metric": metric,
            "period": period.isoformat(),
            "value": str(value),
            "formula": (fn.__doc__ or "").strip(),
        }
        self._log("compute_variant", {"period": period.isoformat(), "variant": variant}, out)
        return out

    def ratio_of(self, a: Decimal, b: Decimal) -> Decimal:
        return ratio(a, b)
