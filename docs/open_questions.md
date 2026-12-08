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
**Status: answered in M1** - yes. See `docs/data_dictionary.md` F1: all cutoff loans are reported
every month; 35,089 of 79,102 October records are zero-balance.

## OQ-3 - Reinstated charge-offs and the servicer's loss figures
Four loans charged off before August were reinstated in September (`docs/data_dictionary.md` F3),
total principal restored $68,809.58. Question for M3/M5: how does the servicer's certificate
treat these - as negative charge-offs, as recoveries, or not at all? A candidate break-investigator
case study.

## OQ-4 - A charged-off loan appears in the September tape (partly answered in M4)
`KGjvUXE2wYkCjderDl02zg==` is in the September and October tapes but not August's. It is a zero-balance
record (charged off 05/2025, `zeroBalanceCode` 4), originated 11/2020, with
`repossessedProceedsAmount` $2,200.00 in September. Why was it absent in August? Possibly records
are only reported when there is activity, but every other zero-balance loan is reported every month.
**M4 update:** the loan *is* in the 03/2025 cutoff tape of the pool sold to the trust (F8), so it belongs
to the pool and was missing from the August file only. Why August omitted it is still unknown.

## OQ-5 - Is `repossessedProceedsAmount` per period or cumulative?
Summed over all records it is $4.70M / $5.13M / $5.57M for Aug / Sep / Oct 2026 - larger than the
month's charge-offs ($1.63M-$1.67M) and growing every month. Item 3(k)(1) says "total amount of
proceeds received on disposition"; it may be lifetime-to-date per loan rather than this period's.
Check in M3 against the certificate's Liquidation Proceeds lines (17b + 18b) and by tracking single
loans across months.

## OQ-6 - Delinquency count/balance gap: which loans, and why? (investigated 2026-12-08, not verified)
Each month the tape's 31-60 DPD bucket is higher than the certificate's by one or two loans, and an
exact loan subset explains the balance gap:
- Aug: `qIgJrKSVuz/XztWP1Z1NEQ==` + `qHUcByolGgzQGTF8S7SueQ==` = $24,519.39
- Sep: `khVKNR0yDpJTji1MrFPnMw==` + `Csvzt/YClfP9ouIu+NeGtw==` = $50,002.68
- Oct: `3iADJ2r3c/r2k2LxDshOBQ==` = $24,976.70

Tested and **rejected**: "the servicer ignores loans whose paid-through date is within N days".
Observed but **not sufficient**: every Aug/Sep gap loan has `paymentExtendedNumber`=2 and
`modificationTypeCode` [4] in the *next* month's tape (an extension granted after the cut-off, so
the servicer may have treated it as current). But "late now and extended next month" selects 61
(Aug) and 54 (Sep) loans, not just the gap loans, so it is not a rule. It is not in the playbook.

## OQ-7 - Principal vs defaults: an ~$8k reclassification each month, and a carried pool-balance gap
- `principal_collected` (tape − cert 18a) is +$7,556.60 / −$7,308.19 / +$8,171.04 and the charge-off
  side (tape chargedoff + otherPrincipalAdjustment − cert line 4) is −$8,141.60 / +$7,653.06 /
  −$8,327.20. They almost cancel, so the servicer books roughly $8k a month in the other bucket.
  Principal collected on charged-off loans ($145.95 / $38.35 / $2,116.15) does not explain it.
- Both sides' balance walks are exact (tape: begin − principal − charge-off − adjustment = end;
  certificate: line 1 − 2 − 3 − 4 = line 5). The small residual (−$585.00 / +$344.87 / −$156.16)
  accumulates: each month's ending-balance gap is the next month's beginning-balance gap
  (−$645.21 → −$990.08 → −$833.92). The difference started before August 2026 (the Aug begin gap is
  −$1,230.21); explaining it needs earlier tapes.
- Interest: tape interest is $42k–$67k *below* certificate 17a; adding `actualOtherCollectedAmount`
  overshoots by $11k–$28k. Neither definition matches.

## OQ-8 - Extended-receivables balance: one loan in September
Using **end** balance of loans with `paymentExtendedNumber` > 0 matches the certificate exactly in
Aug and Oct ($0.00). In September the tape is $1,381.14 lower. Exactly one tape loan has an end
balance of $1,381.14: `+rVpaE83IwADHU3DPxNdlA==`, which is already in the extended set
(`paymentExtendedNumber` 2). So the certificate seems to count it twice, or counts another loan with
the same balance. Unresolved. The playbook marks the hypothesis as PARTLY EXPLAINED (≥98.8%).
