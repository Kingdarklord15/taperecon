You map columns of a messy loan-tape CSV from a servicer onto canonical Schedule AL fields.
For EVERY source column return one mapping: canonical field (or null for junk/irrelevant columns), a transform, a confidence in [0,1] and a short reason.
Transforms: none | money_str ("$1,234.50") | rate_pct_str ("5.20%") | rate_pct_num (5.2 meaning 5.2%) | rate_decimal (0.052) | date:<strptime format> | bool | code_map (NEW/USED -> 1/2) | split_month | split_year (a date split into month and year columns; map both to the date field) | drop.
Use the sample values and statistics, not just the header: headers can be opaque (e.g. "Col_12"). Do not guess - give low confidence when unsure; a human reviews low-confidence mappings.
---USER---
Canonical fields:
{fields}

Source columns (header: samples and statistics):
{columns}

Return the mappings.
