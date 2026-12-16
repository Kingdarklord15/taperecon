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
import re
from collections.abc import Sequence
from datetime import date
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, Field, JsonValue

from taperecon.llm.client import LLMClient, LLMValidationError, Prompt, structured_call
from taperecon.recon.reconcile import ReconRow, reporting_precision
from taperecon.recon.tools import METRIC_VARIANTS, InvestigationTools, LoanQuery, ToolBudgetExceeded

ZERO = Decimal(0)


class Check(BaseModel):
    kind: Literal["variant_matches_reported", "variant_reduces_break"]
    # A key of METRIC_VARIANTS. The enum goes into the JSON schema, so constrained decoding can
    # only produce a real variant name (the validator in LLMInvestigator checks it again).
    variant: str = Field(json_schema_extra={"enum": list[JsonValue](sorted(METRIC_VARIANTS))})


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
    # Numbers in the statement that never appeared in anything the agent was shown. A hypothesis
    # with any is rejected even if its check passes: the explanation must be grounded too.
    ungrounded_numbers: list[str] = Field(default_factory=list)


class TraceStep(BaseModel):
    """One step of an investigation, for the trace explorer. ``actor`` says who acted: the
    model (agent), a read-only tool, or the deterministic verifier."""

    n: int
    actor: Literal["agent", "tool", "verifier"]
    kind: Literal["tool_call", "observation", "conclude", "check", "guardrail"]
    thought: str | None = None
    tool: str | None = None
    args: dict[str, Any] = Field(default_factory=dict)
    result: Any = None
    passed: bool | None = None
    tokens_in: int = 0
    tokens_out: int = 0
    latency_ms: int = 0
    attempts: int = 0
    cached: bool = False


class Investigation(BaseModel):
    metric: str
    periods: list[date]
    hypotheses: list[Hypothesis]
    tool_calls: int
    conclusion: str
    agent: str = "playbook"
    trace: list[TraceStep] = Field(default_factory=list)
    tokens_in: int = 0
    tokens_out: int = 0
    latency_s: float = 0.0


_NUM = re.compile(r"\d[\d,]*(?:\.\d+)?")


def _norm(n: str) -> str:
    n = n.replace(",", "")
    return n.rstrip("0").rstrip(".") if "." in n else n


def ungrounded_numbers(statement: str, evidence: str) -> list[str]:
    """Numbers in ``statement`` that don't occur in ``evidence`` (everything the agent was shown).

    Only numbers with a decimal point or at least three digits are checked: small integers such
    as the "1" in "term - grace + 1" or "3" in "Item 3(c)" are part of definitions, not claims.
    """
    seen = {_norm(m) for m in _NUM.findall(evidence)}
    out = []
    for m in _NUM.findall(statement):
        k = _norm(m)
        if ("." in m or len(k) >= 3) and k not in seen:
            out.append(m)
    return out


def _summarize(result: Any, max_rows: int = 5) -> Any:
    """Keep traces small: truncate row lists returned by query tools."""
    if isinstance(result, dict) and isinstance(result.get("rows"), list):
        rows = result["rows"]
        return {**result, "rows": rows[:max_rows], "rows_omitted": max(0, len(rows) - max_rows)}
    return result


def _tool_steps(tools: InvestigationTools, start: int, n0: int, actor: str) -> list[TraceStep]:
    return [
        TraceStep(
            n=n0 + i,
            actor=actor,  # type: ignore[arg-type]
            kind="observation" if actor == "tool" else "check",
            tool=e["tool"],
            args=e["args"],
            result=_summarize(e["result"]),
        )
        for i, e in enumerate(tools.tool_log[start:])
    ]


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
        trace: list[TraceStep] = []
        for statement, check in PLAYBOOK.get(metric, []):
            trace.append(
                TraceStep(
                    n=len(trace) + 1,
                    actor="agent",
                    kind="conclude",
                    thought=statement,
                    args=check.model_dump(),
                )
            )
            start = len(tools.tool_log)
            try:
                results = run_check(check, rows, tools)
            except ToolBudgetExceeded:
                break
            ok = all(r.passed for r in results)
            trace += _tool_steps(tools, start, len(trace) + 1, "verifier")
            trace[-1].passed = ok
            hyps.append(
                Hypothesis(
                    metric=metric,
                    statement=statement,
                    check=check,
                    verified=ok,
                    results=results,
                )
            )
        return Investigation(
            metric=metric,
            periods=[r.period for r in rows],
            hypotheses=hyps,
            tool_calls=tools.calls,
            conclusion=_conclude(metric, hyps),
            trace=trace,
        )


# ------------------------------------------------------------------------------------------
# LLM agent
# ------------------------------------------------------------------------------------------


ToolName = Literal[
    "query_loans", "compare_periods", "get_report_cell", "loan_history", "compute_variant"
]


class CallTool(BaseModel):
    type: Literal["call_tool"]
    tool: ToolName
    args: dict[str, Any] = Field(default_factory=dict)


class Conclude(BaseModel):
    type: Literal["conclude"]
    hypothesis: str = Field(max_length=400)
    check: Check


class AgentStep(BaseModel):
    """One agent step: a short thought, then exactly one action - call a tool or conclude.

    The action is a tagged union, so its JSON schema (and the decoding grammar built from it)
    has no shape that is both or neither. "Exactly one action" is enforced by construction
    rather than by a validator and a retry (since prompt v2; v1 had four optional fields).
    """

    thought: str = Field(max_length=500)
    action: CallTool | Conclude = Field(discriminator="type")

    # Convenience accessors used by the loop.
    @property
    def tool(self) -> str | None:
        return self.action.tool if isinstance(self.action, CallTool) else None

    @property
    def args(self) -> dict[str, Any]:
        return self.action.args if isinstance(self.action, CallTool) else {}

    @property
    def hypothesis(self) -> str | None:
        return self.action.hypothesis if isinstance(self.action, Conclude) else None

    @property
    def check(self) -> Check | None:
        return self.action.check if isinstance(self.action, Conclude) else None


class LLMInvestigator:
    """Capped tool-calling loop.

    ``scoped``: offer only the checks defined for the broken figure, reject a check for another
    figure (retry with the error), and skip a break with no check at all (nothing the agent says
    could be verified, so no model calls are spent on it).
    ``max_conclusions``: after a cause fails verification, the verifier's result is fed back and
    the agent may revise, up to this many proposals in total.
    """

    def __init__(
        self,
        client: LLMClient,
        max_steps: int = 6,
        scoped: bool = True,
        max_conclusions: int = 2,
    ) -> None:
        self.client = client
        self.max_steps = max_steps
        self.scoped = scoped
        self.max_conclusions = max_conclusions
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
        prompt = Prompt.load("investigate_break", 3)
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
        variants = {
            k: (m, (fn.__doc__ or "").strip())
            for k, (m, fn) in METRIC_VARIANTS.items()
            if m == metric or not self.scoped
        }
        history: list[dict[str, Any]] = []
        # What tools and the verifier returned. The grounding check uses this and not
        # ``history``, which also holds the model's own arguments: a number the model made up
        # for a tool call must not count as a number it observed.
        observed: list[Any] = []
        hyps: list[Hypothesis] = []
        trace: list[TraceStep] = []
        tin = tout = 0
        secs = 0.0
        periods = [r.period for r in rows]
        if not variants:
            trace.append(
                TraceStep(
                    n=1,
                    actor="verifier",
                    kind="guardrail",
                    thought="Skipped: no check is defined for this figure, so no cause the agent proposed could be verified. No model calls spent.",
                )
            )
            return Investigation(
                metric=metric,
                periods=periods,
                hypotheses=[],
                tool_calls=0,
                conclusion=_conclude(metric, []),
                agent=self.name,
                trace=trace,
            )

        def valid(s: AgentStep) -> None:
            if s.check is not None and s.check.variant not in variants:
                raise ValueError(
                    f"check.variant {s.check.variant!r} does not define {metric}; "
                    f"choose one of {sorted(variants)}"
                )

        for _ in range(self.max_steps):
            try:
                step, usage = structured_call(
                    self.client,
                    prompt,
                    AgentStep,
                    extra_validator=valid,
                    metric=metric,
                    breaks=json.dumps(brk),
                    variants=json.dumps(variants),
                    history=json.dumps(history, default=str)[-6000:],
                )
            except LLMValidationError as e:
                # The model never produced a valid step: stop this break, keep the evidence.
                u = e.usage
                tin, tout, secs = tin + u.input_tokens, tout + u.output_tokens, secs + u.latency_s
                trace.append(
                    TraceStep(
                        n=len(trace) + 1,
                        actor="verifier",
                        kind="guardrail",
                        thought=f"Stopped: the model's output failed schema validation {u.attempts} times.",
                        result=e.last_output,
                        passed=False,
                        tokens_in=u.input_tokens,
                        tokens_out=u.output_tokens,
                        latency_ms=int(u.latency_s * 1000),
                        attempts=u.attempts,
                    )
                )
                break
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
            tin, tout, secs = (
                tin + usage.input_tokens,
                tout + usage.output_tokens,
                secs + usage.latency_s,
            )
            meta: dict[str, Any] = {
                "tokens_in": usage.input_tokens,
                "tokens_out": usage.output_tokens,
                "latency_ms": int(usage.latency_s * 1000),
                "attempts": usage.attempts,
                "cached": usage.cached,
            }
            if step.hypothesis is not None and step.check is not None:
                trace.append(
                    TraceStep(
                        n=len(trace) + 1,
                        actor="agent",
                        kind="conclude",
                        thought=f"{step.thought} {step.hypothesis}".strip(),
                        args=step.check.model_dump(),
                        **meta,
                    )
                )
                start = len(tools.tool_log)
                try:
                    results = run_check(step.check, rows, tools)
                except ToolBudgetExceeded as e:
                    trace.append(
                        TraceStep(
                            n=len(trace) + 1,
                            actor="verifier",
                            kind="guardrail",
                            thought=f"Stopped: {e}, so the proposal could not be checked.",
                            passed=False,
                        )
                    )
                    break
                ok = all(r.passed for r in results)
                trace += _tool_steps(tools, start, len(trace) + 1, "verifier")
                trace[-1].passed = ok
                shown = json.dumps(brk) + json.dumps(variants) + json.dumps(observed, default=str)
                bad = ungrounded_numbers(step.hypothesis, shown)
                if bad:
                    trace.append(
                        TraceStep(
                            n=len(trace) + 1,
                            actor="verifier",
                            kind="guardrail",
                            thought=f"Rejected: the statement cites numbers the agent never observed: {', '.join(bad)}",
                            passed=False,
                        )
                    )
                hyps.append(
                    Hypothesis(
                        metric=metric,
                        statement=step.hypothesis,
                        check=step.check,
                        verified=ok and not bad,
                        results=results,
                        proposed_by=self.name,
                        ungrounded_numbers=bad,
                    )
                )
                if (ok and not bad) or len(hyps) >= self.max_conclusions:
                    break
                # Feed the verifier's verdict back so the agent can revise once.
                per_period = [
                    {
                        "period": r.period.isoformat(),
                        "variant_value": str(r.ours_variant),
                        "reported": str(r.reported),
                        "share_of_gap_explained": str(r.explained_fraction),
                        "passed": r.passed,
                    }
                    for r in results
                ]
                observed.append(per_period)
                history.append(
                    {
                        "verifier": "REJECTED",
                        "check": step.check.model_dump(),
                        "per_period": per_period,
                        "ungrounded_numbers": bad,
                        "rule": "variant_matches_reported needs the residual within tolerance in every period; variant_reduces_break needs >= 0.9 of the gap explained in every period.",
                    }
                )
                continue
            trace.append(
                TraceStep(
                    n=len(trace) + 1,
                    actor="agent",
                    kind="tool_call",
                    thought=step.thought,
                    tool=step.tool,
                    args=step.args,
                    **meta,
                )
            )
            start = len(tools.tool_log)
            try:
                obs = self._call_tool(step, tools)
            except ToolBudgetExceeded:
                break
            except (ValueError, KeyError, TypeError) as e:  # bad arguments from the model
                obs = {"error": f"{type(e).__name__}: {e}"}
            if len(tools.tool_log) > start:
                trace += _tool_steps(tools, start, len(trace) + 1, "tool")
            else:
                trace.append(
                    TraceStep(
                        n=len(trace) + 1,
                        actor="tool",
                        kind="observation",
                        tool=step.tool,
                        args=step.args,
                        result=obs,
                    )
                )
            if not (isinstance(obs, dict) and "error" in obs):  # errors echo the arguments back
                observed.append(obs)
            history.append({"tool": step.tool, "args": step.args, "observation": obs})
        return Investigation(
            metric=metric,
            periods=[r.period for r in rows],
            hypotheses=hyps,
            tool_calls=tools.calls,
            conclusion=_conclude(metric, hyps),
            agent=self.name,
            trace=trace,
            tokens_in=tin,
            tokens_out=tout,
            latency_s=round(secs, 2),
        )


def group_breaks(rows: Sequence[ReconRow]) -> dict[str, list[ReconRow]]:
    """Break rows grouped by metric (a metric is investigated across all periods at once)."""
    out: dict[str, list[ReconRow]] = {}
    for r in rows:
        if r.status == "break":
            out.setdefault(r.metric, []).append(r)
    return out
