# ADR 0003 — `TODO(keshav)` exercises under autonomous development

Status: accepted (2026-12-07)

## Context
The brief asks for 1–2 small functions per milestone for Keshav to implement himself. Keshav
also asked for autonomous M0→M8 delivery with the pipeline never broken and CI always green.
Empty stubs would break both.

## Options
1. Leave stubs raising `NotImplementedError` and skip their tests → pipeline broken.
2. Keep a working implementation in the package, mark it `TODO(keshav)`, and keep an
   identical reference copy in `docs/solutions/` with the exercise instructions.
3. Import the implementation dynamically from `docs/solutions/` → fragile, non-standard.

## Decision
Option 2. Each exercise function has a `TODO(keshav)` marker in its docstring. To do an
exercise: delete the body, run its named tests until green, then diff against
`docs/solutions/MX_<name>.py`. `grep -rn "TODO(keshav)" taperecon` lists them all.
