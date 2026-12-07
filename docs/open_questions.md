# Open questions

Real-world observations we haven't explained yet. Each is a candidate case study for the
Break Investigator (M5). Nothing here is an explanation — only what the filings show.

## OQ-1 — Delinquency gap between CarMax 2024-2 and 2024-3
Source: October 2026 Monthly Servicer's Certificates (10-D EX-99.1), line 74.

| Trust | Pool factor | 31–60 dpd ($) | Delinquent % of pool (line 74f) |
|---|---|---|---|
| CarMax 2024-2 (CIK 0002016948) | 29.2% | 21,681,131.86 | 7.4655% |
| CarMax 2024-3 (CIK 0002029255) | 33.6% | 7,537,178.29 | 2.5662% |

Both certificates use the same buckets (31–60, 61–90, 91–120 …), so it isn't a labelling
difference. The 2023-x and 2024-1 deals are also at 7.8–9.5%; 2024-3 onward are at 1.5–2.6%.
Unknown cause. Things to check later: pool composition at cutoff (credit score, term, LTV
strata in each prospectus), whether the definition of "Delinquent Loans" in line 74e changed,
and loan-level `paymentStatus`/days-delinquent distributions in each EX-102.

## OQ-2 — Do paid-off loans stay in the CarMax EX-102?
The CarMax 2025-2 tape is ~241 MB at a 49% pool factor and shrinks <1 MB/month. Hypothesis to
test in M1: loans stay in the file after payoff/charge-off with a zero balance and a
zero-balance/termination code. Affects the "loans that disappear between months" check.
Status: see `docs/data_dictionary.md` once M1 is done.
