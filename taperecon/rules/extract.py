"""Rule extraction from retrieved prospectus passages.

* ``llm_extract`` - the LLM reads retrieved chunks and returns a ``RuleSet`` (structured rules
  plus unstructured ones it couldn't express). Validated by Pydantic (fields must be real
  Schedule AL fields or pool quantities) and by quote verification against the full document;
  invalid output is retried with the errors (max 2).
* ``baseline_extract`` - a deterministic, *generic* pattern baseline: it knows common
  covenant phrasings ("not less than", "greater than or equal to", "N% or less", "means N%")
  and a keyword -> field map for auto ABS, nothing specific to this prospectus. It sets the bar
  an LLM extractor must beat.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from decimal import Decimal
from typing import Any

from taperecon.llm.client import LLMClient, Prompt, Usage, structured_call
from taperecon.rules.document import Chunk
from taperecon.rules.dsl import POOL_QUANTITIES, Citation, Rule, RuleSet, verify_ruleset
from taperecon.schema.loan import load_fields

# ------------------------------------------------------------------------------------------
# Deterministic baseline
# ------------------------------------------------------------------------------------------

# keyword in the clause -> canonical field (first match wins; order matters)
FIELD_KEYWORDS: list[tuple[str, str]] = [
    ("fico", "obligorCreditScore"),
    ("credit score", "obligorCreditScore"),
    ("days past due", "currentDelinquencyStatus"),
    ("remaining term", "remainingTermToMaturityNumber"),
    ("original term", "originalLoanTerm"),
    ("contract rate", "originalInterestRatePercentage"),
    ("annual percentage rate", "originalInterestRatePercentage"),
    ("principal balance", "reportingPeriodActualEndBalanceAmount"),
]

_NUM = r"\$?([\d,]+(?:\.\d+)?)\s*(%)?"
COMPARATORS: list[tuple[str, str]] = [
    (rf"greater than or equal to\s+{_NUM}", ">="),
    (rf"not less than\s+{_NUM}", ">="),
    (rf"at least\s+{_NUM}", ">="),
    (rf"less than or equal to\s+{_NUM}", "<="),
    (rf"not more than\s+{_NUM}", "<="),
    (rf"more than\s+{_NUM}", "<="),  # "did not have ... more than N days past due" (negated)
]
_TRIGGER_MEANS = re.compile(r"“([A-Z][A-Za-z ]+Trigger)” means\s+([\d.]+)%")
_CLEANUP = re.compile(
    r"pool balance is\s+([\d.]+)% or less of the pool balance as of the cutoff date", re.I
)


def _to_number(raw: str, pct: str | None) -> float:
    """Exact conversion: '4.10' with '%' -> 0.041 (Decimal division, then float)."""
    v = Decimal(raw.replace(",", ""))
    return float(v / 100 if pct else v)


def baseline_extract(chunks: Sequence[Chunk], source_file: str) -> RuleSet:
    rules: list[Rule] = []
    seen: set[tuple[str, str, Any]] = set()
    n = 0
    for ch in chunks:
        # split bullet lists / sentences into clauses
        for clause in re.split(r"•|;\s|\.\s", ch.text):
            low = clause.lower()
            field = next((f for kw, f in FIELD_KEYWORDS if kw in low), None)
            if field is None:
                continue
            for pat, op in COMPARATORS:
                m = re.search(pat, clause, re.I)
                if not m:
                    continue
                key = (field, op, _to_number(m.group(1), m.group(2)))
                if key in seen:
                    break
                seen.add(key)
                n += 1
                rules.append(
                    Rule(
                        rule_id=f"B{n:02d}",
                        kind="eligibility",
                        description=clause.strip()[:160],
                        field=field,
                        operator=op,  # type: ignore[arg-type]
                        threshold=key[2],
                        basis="per_loan",
                        as_of="cutoff" if "cutoff" in low else "every_period",
                        citation=Citation(
                            file=source_file, page=ch.page, section=ch.section, quote=clause.strip()
                        ),
                        confidence=0.5,
                    )
                )
                break
        for m in _TRIGGER_MEANS.finditer(ch.text):
            if "Delinquency" in m.group(1):
                key = ("dpd_61_plus_balance_pct_of_pool", ">=", _to_number(m.group(2), "%"))
                if key not in seen:
                    seen.add(key)
                    n += 1
                    rules.append(
                        Rule(
                            rule_id=f"B{n:02d}",
                            kind="trigger",
                            description=m.group(0),
                            field=key[0],
                            operator=">=",
                            threshold=key[2],
                            basis="pool_ratio",
                            citation=Citation(
                                file=source_file, page=ch.page, section=ch.section, quote=m.group(0)
                            ),
                            confidence=0.5,
                        )
                    )
        for m in _CLEANUP.finditer(ch.text):
            key = ("pool_balance_pct_of_cutoff", "<=", _to_number(m.group(1), "%"))
            if key not in seen:
                seen.add(key)
                n += 1
                rules.append(
                    Rule(
                        rule_id=f"B{n:02d}",
                        kind="trigger",
                        description=m.group(0),
                        field=key[0],
                        operator="<=",
                        threshold=key[2],
                        basis="pool_ratio",
                        citation=Citation(
                            file=source_file, page=ch.page, section=ch.section, quote=m.group(0)
                        ),
                        confidence=0.5,
                    )
                )
    return RuleSet(rules=rules)


# ------------------------------------------------------------------------------------------
# LLM extractor
# ------------------------------------------------------------------------------------------


def _field_catalog() -> str:
    lines = [
        f"- {f.name} ({f.kind}{', codes ' + str(f.codes) if f.codes else ''}): {f.description[:140]}"
        for f in load_fields()
    ]
    lines += [f"- {k} (pool quantity): {v}" for k, v in POOL_QUANTITIES.items()]
    return "\n".join(lines)


def llm_extract(
    client: LLMClient, chunks: Sequence[Chunk], document_text: str, source_file: str
) -> tuple[RuleSet, Usage]:
    prompt = Prompt.load("extract_rules", 1)
    passages = "\n\n".join(
        f"[{c.chunk_id} | page {c.page} | section: {c.section}]\n{c.text}" for c in chunks
    )

    def check(rs: RuleSet) -> None:
        problems = verify_ruleset(rs, document_text)
        if problems:
            raise ValueError("; ".join(problems[:10]))

    return structured_call(
        client,
        prompt,
        RuleSet,
        extra_validator=check,
        passages=passages,
        fields=_field_catalog(),
        source_file=source_file,
    )
