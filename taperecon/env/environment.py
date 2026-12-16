"""TapeReconEnv: a gym-style environment for LLM agents doing loan-tape operations.

    env = TapeReconEnv(data)                       # clean tapes, prospectus, gold rules
    obs = env.reset("error_detection", seed=3)
    obs, reward, done, info = env.step({"type": "tool", "tool": "query_loans", "args": {...}})
    obs, reward, done, info = env.step({"type": "submit", "answer": {...}})

Tasks (see docs/environment.md for observation/action/reward specs):
* ``error_detection``          find injected errors in a corrupted tape (prev month given)
* ``column_mapping``           map a messified tape's columns to canonical fields
* ``rule_extraction``          extract rules from prospectus passages
* ``reconciliation_root_cause`` find the loans that explain a reported-vs-computed break

Rewards are deterministic (``verifiers.py``): task score in [0, 1] minus an efficiency penalty
of 0.01 per tool call and 1e-6 per token reported by the agent. Episodes end on ``submit`` or
when ``max_steps`` is reached (reward 0).
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from functools import cached_property
from typing import Any

import pandas as pd

from taperecon.analytics.metrics import dec
from taperecon.env import verifiers as V
from taperecon.env.corrupt import corrupt, corrupt_report_figure
from taperecon.ingest.column_mapper import FieldProfile, build_profiles
from taperecon.rules.document import Chunk
from taperecon.rules.dsl import RuleSet
from taperecon.synth.messify import messify

TASKS = ("error_detection", "column_mapping", "rule_extraction", "reconciliation_root_cause")
TOOL_COST = 0.01
TOKEN_COST = 1e-6
END = "reportingPeriodActualEndBalanceAmount"


@dataclass
class EnvData:
    prev_tape: pd.DataFrame  # clean previous month (context for error detection)
    tape: pd.DataFrame  # clean current month
    chunks: list[Chunk]  # prospectus passages (for rule extraction)
    document_text: str
    gold_rules: RuleSet
    profile_tape: pd.DataFrame  # clean tape used to learn mapping profiles
    period: date


@dataclass
class Episode:
    task: str
    seed: int
    truth: Any
    observation: dict[str, Any]
    tool_calls: int = 0
    steps: int = 0
    done: bool = False
    context: dict[str, Any] = field(default_factory=dict)


class TapeReconEnv:
    def __init__(self, data: EnvData, max_steps: int = 25, n_loans: int = 400) -> None:
        self.data = data
        self.max_steps = max_steps
        self.n_loans = n_loans
        self.ep: Episode | None = None

    # -- helpers --------------------------------------------------------------------------------
    # The tapes never change, so these are worked out once and reused by every episode.
    @cached_property
    def _shared_ids(self) -> list[str]:
        """Loans in both months, sorted so that a seed always picks the same ones."""
        return sorted(set(self.data.tape["assetNumber"]) & set(self.data.prev_tape["assetNumber"]))

    @cached_property
    def _active_tape(self) -> pd.DataFrame:
        return self.data.tape[self.data.tape[END].astype(float) > 0]

    def _subset(self, seed: int) -> tuple[pd.DataFrame, pd.DataFrame]:
        """Same loans in both months, so the previous month is usable context."""
        rng = random.Random(seed)
        keep = set(rng.sample(self._shared_ids, min(self.n_loans, len(self._shared_ids))))
        cur = self.data.tape[self.data.tape["assetNumber"].isin(keep)].reset_index(drop=True)
        prev = self.data.prev_tape[self.data.prev_tape["assetNumber"].isin(keep)].reset_index(
            drop=True
        )
        return prev, cur

    @cached_property
    def profiles(self) -> dict[str, FieldProfile]:
        tape = self.data.profile_tape
        return build_profiles(tape[tape[END].astype(float) > 0])

    # -- API ------------------------------------------------------------------------------------
    def reset(self, task: str, seed: int) -> dict[str, Any]:
        if task not in TASKS:
            raise ValueError(f"unknown task {task!r}; one of {TASKS}")
        if task == "error_detection":
            prev, cur = self._subset(seed)
            c = corrupt(cur, seed)
            obs: dict[str, Any] = {
                "task": task,
                "instructions": "Find every injected error. Submit {'findings': [{'loan_id': str, 'type': one of ERROR_TYPES}]}.",
                "tape": c.df,
                "prev_tape": prev,
                "error_types": list(V.ERROR_TYPES),
            }
            self.ep = Episode(
                task, seed, c.labels, obs, context={"valid_ids": set(cur["assetNumber"])}
            )
        elif task == "column_mapping":
            act = self._active_tape
            m = messify(act, seed=seed, n_rows=min(self.n_loans, len(act)))
            obs = {
                "task": task,
                "instructions": "Map every column. Submit {'mappings': [{'source': col, 'canonical': field|None}]}.",
                "messy": m.df,
                "profiles": self.profiles,
            }
            self.ep = Episode(task, seed, m.truth, obs)
        elif task == "rule_extraction":
            obs = {
                "task": task,
                "instructions": "Extract machine-checkable rules. Submit {'ruleset': RuleSet}.",
                "chunks": self.data.chunks,
                "document_text": self.data.document_text,
            }
            self.ep = Episode(task, seed, self.data.gold_rules, obs)
        else:  # reconciliation_root_cause
            _, cur = self._subset(seed)
            bal = {
                str(a): Decimal(b)
                for a, b in zip(cur["assetNumber"], dec(cur[END]), strict=True)
                if Decimal(b) > 0
            }
            ours = sum(dec(cur[END]), Decimal(0))
            reported, label = corrupt_report_figure(
                ours, bal, seed, n_loans=random.Random(seed).randint(1, 3)
            )
            obs = {
                "task": task,
                "instructions": "The servicer's reported pool balance exceeds ours. Find the loans that explain the difference. Submit {'loan_ids': [...]}.",
                "tape": cur,
                "ours": ours,
                "reported": reported,
                "diff": reported - ours,
            }
            self.ep = Episode(
                task, seed, label, obs, context={"valid_ids": set(cur["assetNumber"])}
            )
        return self.ep.observation

    def step(self, action: dict[str, Any]) -> tuple[dict[str, Any], float, bool, dict[str, Any]]:
        ep = self.ep
        if ep is None or ep.done:
            raise RuntimeError("call reset() first")
        ep.steps += 1
        if action.get("type") == "tool":
            ep.tool_calls += 1
            result = self._tool(action.get("tool", ""), action.get("args", {}))
            if ep.steps >= self.max_steps:
                ep.done = True
                return {"tool_result": result}, 0.0, True, {"reason": "max_steps"}
            return {"tool_result": result}, 0.0, False, {}
        if action.get("type") != "submit":
            raise ValueError("action type must be 'tool' or 'submit'")
        ep.done = True
        score, detail = self._score(action.get("answer", {}))
        tokens = int(action.get("tokens", 0))
        reward = score - TOOL_COST * ep.tool_calls - TOKEN_COST * tokens
        return (
            {},
            reward,
            True,
            {"score": score, "tool_calls": ep.tool_calls, "tokens": tokens, **detail},
        )

    # -- tools (read-only, available in every task) --------------------------------------------
    def _tool(self, name: str, args: dict[str, Any]) -> Any:
        assert self.ep is not None
        obs = self.ep.observation
        tape = obs.get("tape")
        if name == "loan" and tape is not None:
            row = tape[tape["assetNumber"] == args["asset_number"]]
            return row.astype(str).to_dict("records")
        if name == "prev_loan" and "prev_tape" in obs:
            pt = obs["prev_tape"]
            return pt[pt["assetNumber"] == args["asset_number"]].astype(str).to_dict("records")
        raise ValueError(f"unknown tool {name!r}")

    def _score(self, answer: dict[str, Any]) -> tuple[float, dict[str, Any]]:
        ep = self.ep
        assert ep is not None
        if ep.task == "error_detection":
            return V.score_error_detection(
                answer.get("findings", []), ep.truth, ep.context["valid_ids"]
            )
        if ep.task == "column_mapping":
            return V.score_column_mapping(answer.get("mappings", []), ep.truth)
        if ep.task == "rule_extraction":
            return V.score_rules(answer.get("ruleset"), ep.truth, self.data.document_text)
        return V.score_root_cause(answer.get("loan_ids", []), ep.truth, ep.context["valid_ids"])
