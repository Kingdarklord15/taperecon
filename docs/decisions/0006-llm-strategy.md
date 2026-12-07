# ADR 0006 - LLM provider layer, and running without API keys

Status: accepted (2026-12-07)

## Context
The brief requires every LLM call to have a versioned prompt, a Pydantic schema, retry on
validation failure (max 2), a FakeLLM test, and small/cached usage. During autonomous
development **no LLM API key is configured** in the build environment (checked: no
`ANTHROPIC_API_KEY` / `OPENAI_API_KEY` in env or `.env`). Using the build session's own
infrastructure credentials would be inappropriate.

## Decision
- `taperecon/llm/client.py`: a `complete_json` protocol implemented for Anthropic (forced tool
  call) and OpenAI (`json_schema` response format) over `httpx` - no SDK dependency - plus
  `FakeLLM` and a disk `CachedLLM`. `structured_call` validates with Pydantic plus an optional
  semantic validator (e.g. "quoted text must exist in the source") and retries twice with the
  error message fed back.
- Every LLM step has a **deterministic counterpart** so the pipeline runs end-to-end with no key:
  the curated servicer label map (M3), and baseline agents later. The LLM path is selected
  with a flag (e.g. `scripts/reconcile.py --labeler llm --provider anthropic --model ...`).
- **No LLM result is reported anywhere until it has actually been run.** Real-model numbers are
  produced by Keshav with his key (`docs/TODO_FOR_KESHAV.md`), and cached responses can then be
  committed for reproducibility.

## Why
Honesty and reproducibility beat a demo that silently depends on a key. The deterministic
paths are also the right baselines for the M7 leaderboard: an LLM agent has to beat them.
