"""Agents that act in TapeReconEnv. Deterministic baselines (with ablations) and LLM agents for
the tasks where an LLM component exists. Every agent only uses the observation and ``step``."""

from __future__ import annotations

from decimal import Decimal
from typing import Any, Protocol

import pandas as pd

from taperecon.analytics.metrics import ZERO, dec
from taperecon.env.environment import TapeReconEnv
from taperecon.ingest.column_mapper import baseline_map, llm_map
from taperecon.ingest.dq import balance_identity_residual
from taperecon.llm.client import LLMClient
from taperecon.rules.extract import baseline_extract, llm_extract
from taperecon.rules.retrieval import RULE_QUERIES, HybridRetriever

END = "reportingPeriodActualEndBalanceAmount"
BEGIN = "reportingPeriodBeginningLoanBalanceAmount"


class Agent(Protocol):
    name: str

    def run(self, env: TapeReconEnv, task: str, seed: int) -> tuple[float, dict[str, Any]]: ...


def _int(v: Any) -> int | None:
    return None if v is None or v is pd.NA or (isinstance(v, float) and v != v) else int(v)


class DQAgent:
    """Error detection with the M1 data-quality checks. ``cross_month=False`` is the ablation
    that ignores the previous month (cannot see missing loans or status flips)."""

    def __init__(self, cross_month: bool = True) -> None:
        self.cross_month = cross_month
        self.name = "dq-checks" + ("" if cross_month else " (no prev month)")

    def findings(self, tape: pd.DataFrame, prev: pd.DataFrame) -> list[dict[str, str]]:
        out: list[dict[str, str]] = []
        ids = tape["assetNumber"].astype(str)
        for a in sorted(set(ids[ids.duplicated()])):
            out.append({"loan_id": a, "type": "duplicate_row"})
        resid = balance_identity_residual(tape)
        for a, r, co, b, e in zip(
            ids,
            resid,
            dec(tape["chargedoffPrincipalAmount"]),
            dec(tape[BEGIN]),
            dec(tape[END]),
            strict=True,
        ):
            if abs(r) > Decimal("0.01"):
                kind = "chargeoff_not_removed" if co > ZERO and e == b else "balance_typo"
                out.append({"loan_id": a, "type": kind})
        for a, rate in zip(ids, tape["reportingPeriodInterestRatePercentage"], strict=True):
            if rate is not None and not pd.isna(rate) and Decimal(rate) > 1:
                out.append({"loan_id": a, "type": "rate_as_percent"})
        if self.cross_month:
            p_end = dict(zip(prev["assetNumber"].astype(str), dec(prev[END]), strict=True))
            for a in sorted(set(p_end) - set(ids)):
                if p_end[a] > ZERO:
                    out.append({"loan_id": a, "type": "missing_loan"})
            p_dpd = {
                str(k): _int(v)
                for k, v in zip(prev["assetNumber"], prev["currentDelinquencyStatus"], strict=True)
            }
            for a, d, paid, sched in zip(
                ids,
                tape["currentDelinquencyStatus"],
                dec(tape["totalActualAmountPaid"]),
                dec(tape["reportingPeriodScheduledPaymentAmount"]),
                strict=True,
            ):
                pd_ = p_dpd.get(a)
                # cured from 31+ dpd to current without paying more than one scheduled payment
                if _int(d) == 0 and pd_ is not None and pd_ >= 31 and paid <= sched:
                    out.append({"loan_id": a, "type": "status_flip"})
        return out

    def run(self, env: TapeReconEnv, task: str, seed: int) -> tuple[float, dict[str, Any]]:
        obs = env.reset(task, seed)
        _, reward, _, info = env.step(
            {"type": "submit", "answer": {"findings": self.findings(obs["tape"], obs["prev_tape"])}}
        )
        return reward, info


class MappingAgent:
    def __init__(self, mode: str = "combined", llm: LLMClient | None = None) -> None:
        self.mode, self.llm = mode, llm
        self.name = f"llm-mapper:{llm.model}" if llm else f"mapper ({mode})"

    def run(self, env: TapeReconEnv, task: str, seed: int) -> tuple[float, dict[str, Any]]:
        obs = env.reset(task, seed)
        tokens = 0
        if self.llm is not None:
            maps, usage = llm_map(self.llm, obs["messy"], obs["profiles"])
            tokens = usage.input_tokens + usage.output_tokens
        else:
            maps = baseline_map(obs["messy"], obs["profiles"], self.mode)  # type: ignore[arg-type]
        _, reward, _, info = env.step(
            {
                "type": "submit",
                "tokens": tokens,
                "answer": {"mappings": [m.model_dump() for m in maps]},
            }
        )
        return reward, info


class RuleAgent:
    def __init__(self, mode: str = "hybrid", k: int = 8, llm: LLMClient | None = None) -> None:
        self.mode, self.k, self.llm = mode, k, llm
        self.name = (
            f"llm-extractor:{llm.model} ({mode}@{k})" if llm else f"pattern extractor ({mode}@{k})"
        )
        self._retr: HybridRetriever | None = None

    def run(self, env: TapeReconEnv, task: str, seed: int) -> tuple[float, dict[str, Any]]:
        obs = env.reset(task, seed)
        if self._retr is None:
            self._retr = HybridRetriever(obs["chunks"])
        hits = {
            h.chunk.chunk_id: h.chunk
            for q in RULE_QUERIES.values()
            for h in self._retr.search(q, k=self.k, mode=self.mode)
        }
        tokens = 0
        if self.llm is not None:
            rs, usage = llm_extract(
                self.llm, list(hits.values()), obs["document_text"], "prospectus"
            )
            tokens = usage.input_tokens + usage.output_tokens
        else:
            rs = baseline_extract(list(hits.values()), "prospectus")
        _, reward, _, info = env.step(
            {"type": "submit", "tokens": tokens, "answer": {"ruleset": rs}}
        )
        return reward, info


class SubsetSumAgent:
    """Root cause: find 1-3 active loans whose end balances sum exactly to the break.
    Ablation ``greedy``: take the largest loans until the sum reaches the break."""

    def __init__(self, exact: bool = True) -> None:
        self.exact = exact
        self.name = "subset-sum search" if exact else "greedy largest loans (ablation)"

    def run(self, env: TapeReconEnv, task: str, seed: int) -> tuple[float, dict[str, Any]]:
        obs = env.reset(task, seed)
        diff: Decimal = obs["diff"]
        bal = [
            (str(a), b)
            for a, b in zip(obs["tape"]["assetNumber"], dec(obs["tape"][END]), strict=True)
            if b > ZERO
        ]
        answer: list[str] = []
        if self.exact:
            by_val: dict[Decimal, list[str]] = {}
            for a, b in bal:
                by_val.setdefault(b, []).append(a)
            answer = next(([a] for a, b in bal if b == diff), [])
            if not answer:
                for a, b in bal:
                    rest = diff - b
                    hit = [x for x in by_val.get(rest, []) if x != a]
                    if hit:
                        answer = [a, hit[0]]
                        break
            if not answer:
                for i, (a, b) in enumerate(bal):
                    for c, d in bal[i + 1 :]:
                        hit = [x for x in by_val.get(diff - b - d, []) if x not in (a, c)]
                        if hit:
                            answer = [a, c, hit[0]]
                            break
                    if answer:
                        break
        else:
            total = ZERO
            for a, b in sorted(bal, key=lambda t: -t[1]):
                if total >= diff:
                    break
                answer.append(a)
                total += b
        _, reward, _, info = env.step({"type": "submit", "answer": {"loan_ids": answer}})
        return reward, info
