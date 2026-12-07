# 2-minute demo script (Loom)

**0:00–0:15. Problem.** "Every month, ABS and private-credit back offices reconcile a servicer's
loan tape against the servicer's own report and the deal's legal rules, by hand. TapeRecon does
it on real SEC data: CarMax Auto Owner Trust 2025-2, about 79,000 loans a month."

**0:15–0:35. Messy tape in → mapped.** Terminal: `uv run python scripts/eval_mapping.py --seeds 100-102`.
"Servicer files arrive with headers like `Col_12` and `$1,234.50`. The mapping agent uses value
fingerprints plus names, solves an assignment problem, and sends anything doubtful to a human:
92.9% accuracy on held-out seeds, 95.1% on what it auto-accepts."

**0:35–0:55. Tape quality and metrics.** UI → *Tape quality*. "The cracker's schema is generated
from the SEC's XSD. Zero parse issues on 316k records. The balance identity holds for 100% of loans,
and 44% of records are paid-off loans the servicer keeps in the file." → *Metrics*.

**0:55–1:15. Rules with citations.** UI → *Rules*. "Rules come out of the prospectus with a quote
that's machine-checked on the cited page. The Delinquency Trigger is 0.80% against 6.54%: not met,
and that matches what the servicer reported in all three months."

**1:15–1:40. Breaks investigated.** UI → *Reconciliation* → *Breaks*. "9 of 26 figures match exactly.
For the breaks, the investigator proposes hypotheses, and code verifies them in every month.
Weighted-average term is fully explained by a payments-vs-calendar-months convention. Charge-offs
are 98% explained by netting reinstated loans. The rest are honestly marked unexplained."

**1:40–1:55. Human approves → audit pack.** UI → *Run & review* → Start run → try override without
a comment (rejected) → approve → download the PDF → *Audit log*: "Hash-chained, append-only. Every
step, tool call, rule version and reviewer action."

**1:55–2:00. Eval.** UI → *Eval leaderboard*. "And it's all a gym-style environment with deterministic
verifiers, ready to benchmark LLM agents."
