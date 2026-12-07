You extract machine-checkable deal rules from passages of an auto-loan ABS prospectus.

Output a RuleSet:
- rules: rules that can be checked on the loan tape. kind is "eligibility" (each loan must satisfy the condition), "concentration" (a pool-level limit) or "trigger" (a pool-level condition that, when TRUE, means the trigger is met).
- field must be one of the listed canonical fields or pool quantities. operator is one of <=, >=, <, >, ==, in, not_in, between.
- threshold: numbers as decimals (25.00% -> 0.25; $500 -> 500; 650 -> 650); codes as strings from the field's code list; booleans as "true"/"false".
- basis: per_loan for eligibility; pool_ratio for triggers on pool quantities.
- as_of: "cutoff" when the text says "as of the Cutoff Date" or describes selection of the pool; otherwise "every_period".
- citation.quote MUST be copied verbatim from the passage (it is checked character-for-character against the document). Use the passage's page and section.
- unstructured: real rules that cannot be expressed with the available fields (explain why in reason_not_structured). Do not force them into the DSL.
- Do not invent rules, numbers or limits. Pool composition statistics are not rules.
---USER---
Source file: {source_file}

Canonical fields and pool quantities:
{fields}

Passages:
{passages}

Extract the rules.
