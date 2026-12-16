"""Run the evaluation suite and write results/leaderboard.md (the only source of README metrics).

    uv run python scripts/run_eval.py                      # baselines + ablations, 20 seeds
    uv run python scripts/run_eval.py --seeds 0-4 --sample # fast, committed sample (CI)
    uv run python scripts/run_eval.py --llm anthropic:<model> --llm openai:<model>

Reproducible: every episode is fully determined by (task, seed); LLM responses are cached.
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from datetime import date
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from taperecon.config import Settings
from taperecon.console import use_utf8_output
from taperecon.env.agents import DQAgent, MappingAgent, RuleAgent, SubsetSumAgent
from taperecon.env.environment import EnvData, TapeReconEnv
from taperecon.ingest.store import load_processed_tapes
from taperecon.rules.document import chunk_document, load_document
from taperecon.rules.registry import load_gold

ROOT = Path(__file__).resolve().parents[1]
PREV_PERIOD, PERIOD = date(2026, 9, 30), date(2026, 10, 31)


def load_env(sample: bool) -> TapeReconEnv:
    s = Settings()
    slug = "carmax-2025-2" + ("-sample" if sample else "")
    tapes = load_processed_tapes(s.processed_dir, slug, periods=[PREV_PERIOD, PERIOD])
    doc = load_document(ROOT / "data/sample/carmax-2025-2/prospectus/d30805d424b5.htm")
    data = EnvData(
        prev_tape=tapes[PREV_PERIOD],
        tape=tapes[PERIOD],
        chunks=chunk_document(doc),
        document_text=doc.text,
        gold_rules=load_gold(ROOT / "docs/gold/rules_carmax-2025-2.json"),
        profile_tape=tapes[PREV_PERIOD],
        period=PERIOD,
    )
    return TapeReconEnv(data, n_loans=400 if not sample else 150)


AGENT_SPECS: dict[str, list[tuple[str, tuple[Any, ...]]]] = {
    "error_detection": [("dq", (True,)), ("dq", (False,))],
    "column_mapping": [("map", ("combined",)), ("map", ("name",)), ("map", ("fingerprint",))],
    "rule_extraction": [("rule", ("hybrid", 8)), ("rule", ("bm25", 12)), ("rule", ("dense", 8))],
    "reconciliation_root_cause": [("subset", (True,)), ("subset", (False,))],
}
_ENV: TapeReconEnv | None = None


def _init_worker(sample: bool) -> None:
    global _ENV
    _ENV = load_env(sample)


def _make_agent(kind: str, args: tuple[Any, ...]) -> Any:
    return {"dq": DQAgent, "map": MappingAgent, "rule": RuleAgent, "subset": SubsetSumAgent}[kind](
        *args
    )


def _run_job(job: tuple[str, str, tuple[Any, ...], list[int]]) -> dict[str, Any]:
    """One (task, agent) over all its seeds, in a worker process with its own env."""
    task, kind, args, task_seeds = job
    assert _ENV is not None
    agent = _make_agent(kind, args)
    t0 = time.time()
    rewards, infos = [], []
    for sd in task_seeds:
        r, info = agent.run(_ENV, task, sd)
        rewards.append(r)
        infos.append(info)
    extra = {
        k: statistics.mean(float(i[k]) for i in infos)
        for k in ("precision", "recall", "accuracy", "jaccard", "hallucinated_ids")
        if k in infos[0]
    }
    return {
        "task": task,
        "agent": agent.name,
        "n": len(task_seeds),
        "reward": statistics.mean(rewards),
        "reward_sd": statistics.pstdev(rewards),
        "score": statistics.mean(i["score"] for i in infos),
        **extra,
        "seconds": round(time.time() - t0, 1),
    }


def _run_llm(task: str, agent: Any, task_seeds: list[int]) -> dict[str, Any]:
    assert _ENV is not None
    rewards, infos = [], []
    for sd in task_seeds:
        r, info = agent.run(_ENV, task, sd)
        rewards.append(r)
        infos.append(info)
    return {
        "task": task,
        "agent": agent.name,
        "n": len(task_seeds),
        "reward": statistics.mean(rewards),
        "reward_sd": statistics.pstdev(rewards),
        "score": statistics.mean(i["score"] for i in infos),
        "seconds": 0.0,
    }


def main() -> int:
    use_utf8_output()
    p = argparse.ArgumentParser()
    p.add_argument("--seeds", default="0-19")
    p.add_argument("--sample", action="store_true")
    p.add_argument("--llm", action="append", default=[], help="provider:model, repeatable")
    p.add_argument(
        "--workers", type=int, default=0, help="parallel processes (default: CPU count, at most 4)"
    )
    a = p.parse_args()
    lo, hi = (int(x) for x in a.seeds.split("-"))
    seeds = list(range(lo, hi + 1))
    jobs = [
        (task, kind, args, [0] if task == "rule_extraction" else seeds)
        for task, specs in AGENT_SPECS.items()
        for kind, args in specs
    ]
    # Every worker holds two full tapes (about 750 MB), so more than 4 can fill a laptop's memory.
    workers = max(1, min(a.workers or min(os.cpu_count() or 1, 4), len(jobs)))
    with ProcessPoolExecutor(
        max_workers=workers, initializer=_init_worker, initargs=(a.sample,)
    ) as ex:
        rows = list(ex.map(_run_job, jobs))  # order preserved -> deterministic output
    llm_status = (
        "not run: no API key configured during the build (ADR 0006); pass --llm provider:model"
    )
    if a.llm:
        from taperecon.llm.client import make_client

        _init_worker(a.sample)
        for spec in a.llm:
            prov, model = spec.split(":", 1)
            c = make_client(prov, model)
            for task, agent in (
                ("column_mapping", MappingAgent(llm=c)),
                ("rule_extraction", RuleAgent("hybrid", 8, llm=c)),
            ):
                rows.append(_run_llm(task, agent, [0] if task == "rule_extraction" else seeds))
        llm_status = "run: " + ", ".join(a.llm)
    for r in rows:
        print(f"{r['task']:28s} {r['agent']:40s} reward {r['reward']:.3f} ± {r['reward_sd']:.3f}")
    suites = AGENT_SPECS

    md = [
        "# Leaderboard",
        "",
        f"Generated by `scripts/run_eval.py --seeds {a.seeds}{' --sample' if a.sample else ''}` on CarMax 2025-2 (2026-10 tape; previous month 2026-09). Each episode is fully determined by (task, seed). Reward = task score − 0.01 × tool calls − 1e-6 × tokens; hallucinated loan ids / columns / uncited rules cost 0.1 each. Task definitions: `docs/environment.md`.",
        "",
        f"LLM agents: {llm_status}.",
        "",
    ]
    for task in suites:
        md += [
            f"## {task}",
            "",
            "| Agent | Episodes | Reward (mean ± sd) | Score | Details |",
            "|---|---|---|---|---|",
        ]
        for r in [x for x in rows if x["task"] == task]:
            det = ", ".join(
                f"{k} {r[k]:.3f}"
                for k in ("precision", "recall", "accuracy", "jaccard", "hallucinated_ids")
                if k in r
            )
            md.append(
                f"| {r['agent']} | {r['n']} | {r['reward']:.3f} ± {r['reward_sd']:.3f} | {r['score']:.3f} | {det} |"
            )
        md.append("")
    out_dir = ROOT / "results"
    out_dir.mkdir(exist_ok=True)
    suffix = "_sample" if a.sample else ""
    (out_dir / f"leaderboard{suffix}.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    (out_dir / f"leaderboard{suffix}.json").write_text(json.dumps(rows, indent=1), encoding="utf-8")
    print(f"wrote results/leaderboard{suffix}.md")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
