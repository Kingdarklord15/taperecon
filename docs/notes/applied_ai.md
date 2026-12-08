# Applied-AI notes: making the agent trustworthy

These features answer the questions an applied-AI interviewer asks about any agent:
*what exactly did it do, how do you stop it making things up, when does it hand off to a person,
and how do you know a change didn't make it worse?* Decisions are in ADR 0011.

## 1. A real model, for free: local provider + constrained decoding
`make_client("local", "<model>")` sends requests to an OpenAI-compatible server on your own
machine (Ollama or llama.cpp). The output schema goes to the server, which compiles it into a
**grammar**: at every token, the sampler may only pick tokens that keep the output valid JSON of
that shape. That is *constrained decoding*. It differs from "please answer in JSON" in the prompt:
the model physically cannot emit a missing brace or an unknown tool name.

Two details made this work with a small model:
- **`grammar_friendly()`**: Pydantic schemas use `$defs`/`$ref` and `maxLength`. Simple
  schema-to-grammar converters can't follow refs, and a length limit of 500 unrolls into a
  500-level nested rule. We send a flattened copy and still validate with the full Pydantic model.
- **Tagged union for the action** (prompt v2). v1 had four optional fields (`tool`, `args`,
  `hypothesis`, `check`) plus a validator saying "exactly one of tool or hypothesis". The grammar
  allowed outputs with neither; the 3B model produced them, the validator rejected them, and the
  retries ran out. In v2, `action` is `CallTool | Conclude` with a `type` discriminator, so invalid
  shapes can't be expressed. **Make invalid states unrepresentable instead of validating them away.**

Memory lesson: llama-cpp-python's server defaults to `logits_all=True`, which keeps a
`n_ctx × vocab` float32 matrix (4096 × 151,936 × 4 bytes ≈ 2.5 GB) and was killed by the
sandbox's memory limit. `--logits_all false` fixed it.

## 2. Guardrails, in order
1. Model proposes one step (constrained JSON).
2. Pydantic validates; on failure the error is fed back, max 2 retries. If all 3 attempts fail,
   the break closes as *open* with a `guardrail` trace step. The run continues.
3. Tools are read-only, typed and parameterised (no SQL from the model), with a budget of 12 calls.
4. A proposed cause names a deterministic **check**; code recomputes the figure for every month.
5. **Grounding check** (`ungrounded_numbers`): every number in the statement with a decimal point
   or 3+ digits must appear in what the agent was shown. Otherwise the cause is rejected even if
   the check passed, because the *explanation* would contain an invented fact.
6. A person approves, overrides (comment required) or sends back.

## 3. Traces
Each `Investigation` has a `trace`: ordered steps with actor (agent / tool / verifier), kind,
thought, tool, arguments, a truncated result, tokens, latency and retry count. The Agent traces
page shows them and compares the LLM agent with the playbook on the same breaks. This is the
observability an operator needs to debug an agent, and the evidence a reviewer needs to trust it.

## 4. Calibration and deferral (`scripts/calibration.py`)
- **ECE** (expected calibration error): bin predictions by confidence; ECE = Σ (bin share) ×
  |accuracy − mean confidence|. The raw mapper score had ECE 0.178: it is a similarity score, not a
  probability.
- **Deferral policy**: auto-accept a mapping only if the validation gate passes and confidence ≥ t.
  t is chosen on *dev* seeds (0-49) as the lowest value reaching 99% accuracy, then reported once
  on *test* seeds (100-129). Choosing and scoring on the same seeds would overstate the result.
- **Isotonic calibration**: learn a non-decreasing map score → P(correct) on dev with the
  pool-adjacent-violators algorithm. ECE fell to 0.025 on test. The coverage/accuracy trade-off
  did not change, and that is expected: a monotone map keeps the *ranking*, so the same columns
  sit above any threshold. Calibration buys meaning (a threshold of 0.97 now means "97% likely
  right"), so it can be set from a risk policy and survives a change of model.

## 5. Eval regression gate (`scripts/eval_gate.py`)
CI runs the evaluation suite on the committed sample (seeds 0-9) and compares each (task, agent)
score with `results/eval_baseline.json`. A drop larger than 0.005 fails the build; improvements
are printed and accepted with `--update`. Episodes are deterministic given the seed, so the
tolerance only absorbs float noise. This treats evals as tests.

## Your exercise
`pool_adjacent_violators` in `taperecon/ingest/calibrate.py` is marked `TODO(keshav)`. Delete the
body, re-implement it until `tests/unit/test_calibrate.py` passes, then compare with
`docs/solutions/AI_pool_adjacent_violators.py`. Hint: a stack of blocks (mean, weight, size); merge
backwards while the last two blocks are out of order.

## Interview questions
1. **Why not just ask the model for JSON in the prompt?**
   A prompt is a request. Constrained decoding makes invalid output impossible at the token level,
   and Pydantic validation still catches semantic errors (an unknown variant, an ungrounded number).
   You want both: syntax guaranteed by the grammar, meaning checked by code.
2. **Your agent says it explained a break. Why should I believe it?**
   It doesn't decide that. It must name a deterministic check; code recomputes the figure in every
   month, and the statement must contain only numbers it actually observed. The trace shows each
   step, and a person signs off.
3. **What is ECE and why did calibration not increase automation?**
   ECE is the bin-weighted gap between confidence and accuracy. Isotonic calibration is monotone,
   so it keeps the ranking, and the coverage at any accuracy target is unchanged. It makes the
   threshold interpretable and portable rather than raising coverage. To raise coverage you need
   a better *ranker* (more signal), not a calibrator.
4. **How did you choose the auto-accept threshold without fooling yourself?**
   Chose it on dev seeds, reported once on held-out test seeds. The test result (99.3% accuracy at
   54.2% coverage) is what the policy would do on unseen tapes.
5. **How do you stop a prompt or code change from silently making the agent worse?**
   The eval gate in CI fails the build if any agent's score drops below the committed baseline.
   Because episodes are seeded and LLM calls cached, results are reproducible, so a drop is a real
   regression and not noise.
6. **The 3B model is weak. What's the point of running it?**
   It tests the harness. Every bad step it took was caught by a guardrail and recorded in the
   trace, and the comparison with the playbook is measured, not claimed. Swapping in a stronger
   model is one setting.
