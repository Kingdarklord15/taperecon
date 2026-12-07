# Resume bullets and cold email (numbers verified against files in this repo)

## Resume bullets
- Built **TapeRecon**, an agentic loan-tape reconciliation system on real SEC Reg AB II data (CarMax
  Auto Owner Trust 2025-2): streams 240 MB XML tapes into a schema generated from the SEC XSD,
  with 0 parse issues across 316,407 loan-month records (`docs/reports/dq_carmax-2025-2.md`).
- Reconciled pool metrics against servicer certificates with cited, precision-aware tolerances.
  Built a LangGraph break investigator whose hypotheses are verified by deterministic checks: it
  fully explained the weighted-average-term break and ≥97.7% of the charge-off break
  (`docs/reports/investigations_carmax-2025-2.md`).
- Extracted prospectus rules with hybrid BM25 + LSA + RRF retrieval and quote/page verification.
  The engine's Delinquency Trigger test matched the servicer's reported status in 3/3 months
  (`docs/reports/rules_carmax-2025-2.md`).
- Built a gym-style evaluation environment (corruptor, deterministic verifiers, reward with
  hallucination penalties). Baselines: 0.934 error-detection F1 and 0.914 column-mapping accuracy
  over 20 seeds (`results/leaderboard.md`). Human-in-the-loop review uses LangGraph interrupts and
  a hash-chained audit log.

## Cold email (5 lines)
Subject: Built a loan-tape reconciliation agent on real ABS data

Hi <first name>, I'm Keshav, a 3rd-year B.Tech student at IIT Roorkee. I built TapeRecon, an open-source agent that cracks
Reg AB II loan tapes, reconciles them against the servicer's certificate with every figure cited, and
investigates breaks with hypotheses verified by code (it explained CarMax 2025-2's weighted-average-term break exactly).
LLMs only read; tested code computes, and a human approves via a LangGraph interrupt with a hash-chained audit trail.
Demo: <live link> · Code: https://github.com/Kingdarklord15/taperecon. Could I show you in 15 minutes?
