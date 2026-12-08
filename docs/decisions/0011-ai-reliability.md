# ADR 0011: AI reliability features (local model, traces, guardrails, calibration, eval gate)

**Status:** accepted (2026-12-08)

## Context
Until now every LLM path ran only against `FakeLLM`: no API key was available and the build must
spend no money (ADR 0006). So the project had an agentic design but no evidence of how a real model
behaves inside it. Applied-AI teams judge a system by exactly that evidence: what the agent did
step by step, how it is stopped from making things up, whether its confidence can be trusted, and
whether quality is protected from regressions.

## Decisions
1. **A free, local provider.** `make_client("local", model)` talks to any OpenAI-compatible
   server (Ollama, or llama.cpp's server) at `LOCAL_LLM_URL`. No new Python dependency, no key,
   no cost. The JSON schema is passed to the server, which turns it into a decoding grammar
   (constrained decoding). `grammar_friendly()` inlines `$ref`s and drops length limits so simple
   schema-to-grammar converters accept it; Pydantic still validates the full schema afterwards.
   The build ran Qwen2.5-3B-Instruct (Q4_K_M GGUF, Apache-2.0) with llama-cpp-python on 2 CPU
   cores. Model files and the server venv live in the git-ignored `.local/`.
2. **Agent action as a tagged union** (prompt v2). `AgentStep.action` is
   `CallTool | Conclude` with a `type` discriminator, replacing four optional fields. The
   "exactly one action" rule is now part of the schema, so constrained decoding can't produce a
   step that is both or neither. `Check.variant` carries an `enum` of real variant names for the
   same reason.
3. **Graceful failure.** If the model never produces a valid step (3 attempts), the break is
   closed as open and a `guardrail` step records the last invalid output. One bad break no longer
   aborts the run.
4. **Grounding check.** A proposed cause is rejected if its statement contains a number (with a
   decimal point, or 3+ digits) that never appeared in anything the agent was shown. The
   verifier's check must pass *and* the statement must be grounded.
5. **Traces.** Every investigation stores an ordered `trace` (agent / tool / verifier steps,
   with tokens, latency and retry counts). The UI's Agent traces page renders it, and compares the
   LLM agent with the playbook baseline on the same breaks.
6. **Calibration and deferral.** `scripts/calibration.py` measures the column mapper's
   reliability (ECE), chooses an auto-accept threshold on dev seeds for a 99% accuracy target,
   reports it once on held-out test seeds, and fits isotonic calibration
   (`taperecon/ingest/calibrate.py`, pool-adjacent-violators, no new dependency).
7. **Eval regression gate.** `scripts/eval_gate.py` runs the evaluation suite on the committed
   sample in CI and fails the build if any (task, agent) score drops below
   `results/eval_baseline.json`.

## Alternatives considered
- **Paid API for the LLM rows.** Better models, but it breaks the no-cost rule; the local provider
  keeps the same interface, so a key can be added later without code changes.
- **sklearn for isotonic regression.** Adds a heavy dependency for a 20-line algorithm that
  doubles as a learning exercise.
- **Rejecting ungrounded numbers in the prompt only.** Prompts are requests, not guarantees; the
  check is code.

## Consequences
- The local run is slow (about a minute per model call on 2 CPU cores) and a 3B model is far
  weaker than frontier models. Its results are reported as they are; they measure the harness as
  much as the model.
- The investigator prompt is now v2; v1 stays in the repo for the record.
