"""Break Investigator: propose hypotheses for each break, then *verify them deterministically*.

A hypothesis is never "true" because a model said so. It names a ``Check`` - a deterministic
test run by code with the read-only tools - and is ``verified`` only if that check passes in
every period where the break occurs. Unverified hypotheses are kept and labelled as such.

Two agents share the checks:

* ``PlaybookInvestigator`` - deterministic baseline: tries a fixed list of candidate checks per
  break family.
* ``LLMInvestigator`` - a capped tool-calling loop: the model may call read-only tools, then
  must conclude with a hypothesis bound to one of the available checks (validated schema).
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import date
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, Field

from taperecon.llm.client import LLMClient, Prompt, structured_call
from taperecon.recon.reconcile import ReconRow, reporting_precision
from taperecon.recon.tools import METRIC_VARIANTS, InvestigationTools, LoanQuery, ToolBudgetExceeded

ZERO = Decimal(0)


class Check(BaseModel):
    kind: Literal["variant_matches_reported", "variant_reduces_break"]
    variant: str  # key of METRIC_VARIANTS


class CheckResult(BaseModel):
    period: date
    ours_variant: Decimal
    reported: Decimal
    residual: Decimal
    tolerance: Decimal
    explained_fraction: Decimal  # 1 - |residual| / |original diff|
    passed: bool


class Hypothesis(BaseModel):
    metric: str
    statement: str
    check: Check
    verified: bool = False
    results: list[CheckResult] = Field(default_factory=list)
    proposed_by: str = "playbook"


class Investigation(BaseModel):
    metric: str
    periods: list[date]
    hypotheses: list[Hypothesis]
    tool_calls: int
    conclusion: str


def run_check(
    check: Check, rows: Sequence[ReconRow], tools: InvestigationTools
) -> list[CheckResult]:
    """Evaluate a check in every period of the break.

    variant_matches_reported: the variant equals the reported figure within the reported
    precision (the same tolerance the reconciler uses). variant_reduces_break: the variant
    removes >= 90% of the original difference in every period (a *partial* explanation).
    """
    out = []
    for r in rows:
        v = Decimal(tools.compute_variant(r.period, check.variant)["value"])
        residual = v - r.reported
        expl = Decimal(1) - (abs(residual) / abs(r.diff) if r.diff != ZERO else Decimal(0))
        tol = r.tolerance
        if r.unit == "ratio" and check.kind == "variant_matches_reported":
            tol = max(tol, reporting_precision(r.reported, Decimal(1)))
        passed = (
            abs(residual) <= tol
            if check.kind == "variant_matches_reported"
            else expl >= Decimal("0.9")
        )
        out.append(
            CheckResult(
                period=r.period,
                ours_variant=v,
                reported=r.reported,
                residual=residual,
                tolerance=tol,
                explained_fraction=expl.quantize(Decimal("1e-4")),
                passed=passed,
            )
        )
    return out


PLAYBOOK: dict[str, list[tuple[str, Check]]] = {
    "wa_original_term": [
        (
            "The certificate counts scheduled payments (term - grace period + 1), not calendar months from origination to maturity (EX-103 Item 3(c)(4)).",
            Check(kind="variant_matches_reported", variant="wa_original_term_payments"),
        )
    ],
    "wa_remaining_term": [
        (
            "The certificate's remaining term is half a month shorter (mid-period convention).",
            Check(kind="variant_matches_reported", variant="wa_remaining_term_minus_half"),
        ),
        (
            "The certificate weights remaining term by beginning-of-period balance.",
            Check(kind="variant_matches_reported", variant="wa_remaining_term_begin_weighted"),
        ),
        (
            "The certificate counts remaining scheduled payments (remaining term - grace period + 1), the same convention as WA original term.",
            Check(kind="variant_reduces_break", variant="wa_remaining_term_payments"),
        ),
    ],
    "extended_balance": [
        (
            "The certificate reports the END-of-period balance of extended receivables; our metric uses the beginning balance.",
            Check(kind="variant_reduces_break", variant="extended_balance_end"),
        )
    ],
    "charged_off_principal": [
        (
            "Reported defaults are net of reinstated principal (negative otherPrincipalAdjustment, EX-103 Item 3(f)(15)).",
            Check(kind="variant_reduces_break", variant="charge_offs_net_of_reinstatements"),
        )
    ],
    "pool_balance_end": [
        (
            "The servicer excludes credit balances from the pool balance.",
            Check(kind="variant_matches_reported", variant="pool_balance_excl_credit"),
        )
    ],
    "interest_collected": [
        (
            "Line 17a includes other (non-interest) collections.",
            Check(kind="variant_matches_reported", variant="interest_plus_other"),
        )
    ],
}


def _conclude(metric: str, hyps: list[Hypothesis]) -> str:
    full = [h for h in hyps if h.verified and h.check.kind == "variant_matches_reported"]
    part = [h for h in hyps if h.verified and h.check.kind == "variant_reduces_break"]
    if full:
        return f"EXPLAINED: {full[0].statement}"
    if part:
        worst = min(r.explained_fraction for r in part[0].results)
        return f"PARTLY EXPLAINED (>= {worst:.1%} of the difference in every period): {part[0].statement}"
    return f"UNEXPLAINED: no hypothesis for {metric} verified ({len(hyps)} tested)."


class PlaybookInvestigator:
    name = "playbook"

    def investigate(
        self, metric: str, rows: Sequence[ReconRow], tools: InvestigationTools
    ) -> Investigation:
        hyps = []
        for statement, check in PLAYBOOK.get(metric, []):
            try:
                results = run_check(check, rows, tools)
            except ToolBudgetExceeded:
                break
            hyps.append(
                Hypothesis(
                    metric=metric,
                    statement=statement,
                    check=check,
                    verified=all(r.passed for r in results),
                    results=results,
                )
            )
        return Investigation(
            metric=metric,
            periods=[r.period for r in rows],
            hypotheses=hyps,
            tool_calls=tools.calls,
            conclusion=_conclude(metric, hyps),
        )


# ------------------------------------------------------------------------------------------
# LLM agent
# ------------------------------------------------------------------------------------------


class AgentStep(BaseModel):
    """Either call a tool (``tool`` + ``args``) or conclude (``hypothesis`` + ``check``)."""

    thought: str = Field(max_length=500)
    tool: (
        Literal[
            "query_loans", "compare_periods", "get_report_cell", "loan_history", "compute_variant"
        ]
        | None
    ) = None
    args: dict[str, Any] = Field(default_factory=dict)
    hypothesis: str | None = None
    check: Check | None = None


class LLMInvestigator:
    def __init__(self, client: LLMClient, max_steps: int = 6) -> None:
        self.client = client
        self.max_steps = max_steps
        self.name = f"llm:{client.model}"

    def _call_tool(self, step: AgentStep, tools: InvestigationTools) -> Any:
        a = step.args
        if step.tool == "query_loans":
            return tools.query_loans(LoanQuery.model_validate(a))
        if step.tool == "compare_periods":
            return tools.compare_periods(str(a["metric"]))
        if step.tool == "get_report_cell":
            return tools.get_report_cell(date.fromisoformat(a["period"]), str(a["line_id"]))
        if step.tool == "loan_history":
            return tools.loan_history(str(a["asset_number"]))
        if step.tool == "compute_variant":
            return tools.compute_variant(date.fromisoformat(a["period"]), str(a["variant"]))
        raise ValueError(f"unknown tool {step.tool}")

    def investigate(
        self, metric: str, rows: Sequence[ReconRow], tools: InvestigationTools
    ) -> Investigation:
        prompt = Prompt.load("investigate_break", 1)
        brk = [
            {
                "period": r.period.isoformat(),
                "ours": str(r.ours),
                "reported": str(r.reported),
                "diff": str(r.diff),
                "citation": r.evidence.location,
                "formula": r.evidence.formula,
            }
            for r in rows
        ]
        variants = {k: (m, (fn.__doc__ or "").strip()) for k, (m, fn) in METRIC_VARIANTS.items()}
        history: list[dict[str, Any]] = []
        hyps: list[Hypothesis] = []

        def valid(s: AgentStep) -> None:
            if (s.tool is None) == (s.hypothesis is None):
                raise ValueError("give exactly one of: tool, or hypothesis+check")
            if s.hypothesis is not None and (
                s.check is None or s.check.variant not in METRIC_VARIANTS
            ):
                raise ValueError(f"check.variant must be one of {sorted(METRIC_VARIANTS)}")

        for _ in range(self.max_steps):
            step, usage = structured_call(
                self.client,
                prompt,
                AgentStep,
                extra_validator=valid,
                metric=metric,
                breaks=json.dumps(brk),
                variants=json.dumps(variants),
                history=json.dumps(history)[-6000:],
            )
            if tools.audit:
                tools.audit.append(
                    tools.run_id,
                    "llm",
                    "investigate",
                    f"agent step for {metric}",
                    model=usage.model,
                    prompt_hash=usage.prompt_hash,
                    output_hash=None,
                    payload={
                        "step": step.model_dump(mode="json"),
                        "tokens": [usage.input_tokens, usage.output_tokens],
                    },
                )
            if step.hypothesis is not None and step.check is not None:
                results = run_check(step.check, rows, tools)
                hyps.append(
                    Hypothesis(
                        metric=metric,
                        statement=step.hypothesis,
                        check=step.check,
                        verified=all(r.passed for r in results),
                        results=results,
                        proposed_by=self.name,
                    )
                )
                break
            try:
                obs = self._call_tool(step, tools)
            except ToolBudgetExceeded:
                break
            except (ValueError, KeyError) as e:
                obs = {"error": str(e)}
            history.append({"tool": step.tool, "args": step.args, "observation": obs})
        return Investigation(
            metric=metric,
            periods=[r.period for r in rows],
            hypotheses=hyps,
            tool_calls=tools.calls,
            conclusion=_conclude(metric, hyps),
        )


def group_breaks(rows: Sequence[ReconRow]) -> dict[str, list[ReconRow]]:
    """Break rows grouped by metric (a metric is investigated across all periods at once)."""
    out: dict[str, list[ReconRow]] = {}
    for r in rows:
        if r.status == "break":
            out.setdefault(r.metric, []).append(r)
    return out
