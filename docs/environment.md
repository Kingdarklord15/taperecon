# TapeReconEnv — an environment for loan-tape agents

`taperecon/env/` is a gym-style environment built on real CarMax 2025-2 tapes (2026-10, with
2026-09 as context) and the real prospectus. Episodes are fully determined by `(task, seed)`,
so it can be used for offline evaluation (`scripts/run_eval.py`) or plugged into an RL loop.

## API
```python
from scripts.run_eval import load_env  # or build EnvData yourself

env = load_env(sample=False)
obs = env.reset(task, seed)  # dict observation
obs, reward, done, info = env.step(action)  # action: {"type": "tool", "tool": ..., "args": ...}
#      or {"type": "submit", "answer": ..., "tokens": n}
```
Tools (read-only): `loan {asset_number}` (current record), `prev_loan {asset_number}` (previous month).
Each tool call costs 0.01 reward; episodes stop at `max_steps` (25) with reward 0.

## Tasks
| Task | Observation | Submit | Score (deterministic verifier) |
|---|---|---|---|
| `error_detection` | `tape`: 400 loans with ~6 injected errors (shuffled rows); `prev_tape`: same loans last month; `error_types` | `{"findings": [{"loan_id", "type"}]}` | F1 on (loan_id, type) |
| `column_mapping` | `messy`: messified CSV (strings); `profiles`: expected ranges per field | `{"mappings": [{"source", "canonical"}]}` | exact-match accuracy per column (junk → None) |
| `rule_extraction` | `chunks` of the prospectus, `document_text` | `{"ruleset": RuleSet}` | F1 on field+operator+threshold vs gold |
| `reconciliation_root_cause` | `tape`, `ours`, `reported`, `diff` (reported pool balance overstated by 1–3 loans) | `{"loan_ids": [...]}` | Jaccard with the true loan set |

Error types injected by `env/corrupt.py` (each with a label `{error_id, type, loan_ids, field, original, corrupted}`):
`status_flip` (31+ dpd → 0), `balance_typo` (adjacent digits transposed), `duplicate_row`,
`missing_loan`, `chargeoff_not_removed`, `rate_as_percent`.

## Reward
```
reward = score − 0.01 × tool_calls − 1e-6 × tokens − 0.1 × min(hallucinations, 5)   (floored at 0 for the score part)
```
Hallucinations: loan ids not in the tape, source columns that don't exist, rules whose quote
isn't in the document. Agents report their token usage in the submit action.

## Using it for RL
- **Episode = one task instance**; seeds 0–N give a fixed curriculum, any int a new instance.
- **Dense shaping** is available from `info` (precision/recall/accuracy/jaccard) if you prefer it to the scalar reward.
- **Verifiers are pure functions** (`env/verifiers.py`), so they can be used as reward models in GRPO/PPO-style training on LLM policies.
- **Observations are pandas objects**; an LLM policy needs a serializer (e.g. summary stats + tool access). The baseline agents show the intended interaction.

## Known limitations
- Error types are synthetic (realistic, but injected by the same author who wrote the baseline checks), so the
  DQ baseline is strong on everything except `status_flip`, which it confuses with genuine cures.
- `reconciliation_root_cause` is constructed so that an exact subset of 1–3 loans explains the break; an exact
  search agent solves it perfectly. Real breaks (M3/M5) are messier — that's the harder, unsolved version.
- `rule_extraction` uses one prospectus and a draft gold set (pending Keshav's verification).
