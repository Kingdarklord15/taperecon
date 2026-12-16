"""Typed rule DSL with mandatory, verified citations.

A ``Rule`` is something the deterministic engine can apply. Text that is a real deal rule but
can't be expressed in the DSL (e.g. "obligor not in bankruptcy" - no such tape field) is kept
as an ``UnstructuredRule`` and flagged for a human, never forced into a wrong structure.

Every rule quotes its source span; ``verify_quote`` checks the quote actually exists in the
document (whitespace- and quote-character-insensitive). This is the anti-hallucination gate.
"""

from __future__ import annotations

import re
from functools import lru_cache
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from taperecon.schema.loan import fields_by_name

Operator = Literal["<=", ">=", "<", ">", "==", "in", "not_in", "between"]
Kind = Literal["eligibility", "concentration", "trigger"]
Basis = Literal["per_loan", "pool_pct_balance", "pool_pct_count", "pool_ratio"]

# Pool-level quantities a trigger rule may refer to (computed by the engine, see engine.py).
POOL_QUANTITIES = {
    "dpd_61_plus_balance_pct_of_pool": "Σ end balance of active loans >= 61 days past due / pool balance (end)",
    "pool_balance_pct_of_cutoff": "pool balance (end) / pool balance as of the cutoff date",
}


class Citation(BaseModel):
    file: str
    page: int | None = None
    section: str = ""
    quote: str = Field(min_length=10)


class Rule(BaseModel):
    rule_id: str
    kind: Kind
    description: str
    field: str  # canonical tape field (per_loan) or POOL_QUANTITIES key (pool_ratio)
    operator: Operator
    threshold: float | str | list[float] | list[str]
    basis: Basis
    as_of: Literal["cutoff", "every_period"] = "every_period"
    citation: Citation
    confidence: float = Field(default=1.0, ge=0, le=1)

    @field_validator("field")
    @classmethod
    def _known_field(cls, v: str) -> str:
        if v not in fields_by_name() and v not in POOL_QUANTITIES:
            raise ValueError(f"unknown field {v!r}: must be a Schedule AL field or a pool quantity")
        return v

    @model_validator(mode="after")
    def _shape(self) -> Rule:
        if self.operator in ("in", "not_in") and not isinstance(self.threshold, list):
            raise ValueError(f"operator {self.operator} needs a list threshold")
        if self.operator == "between" and not (
            isinstance(self.threshold, list) and len(self.threshold) == 2
        ):
            raise ValueError("operator between needs [low, high]")
        if self.basis == "pool_ratio" and self.field not in POOL_QUANTITIES:
            raise ValueError("pool_ratio rules must use a pool quantity field")
        return self


class UnstructuredRule(BaseModel):
    rule_id: str
    kind: Kind
    description: str
    reason_not_structured: str
    citation: Citation


class RuleSet(BaseModel):
    rules: list[Rule] = Field(default_factory=list)
    unstructured: list[UnstructuredRule] = Field(default_factory=list)


_WS = re.compile(r"\s+")
_QUOTES = str.maketrans(
    {"’": "'", "‘": "'", "“": '"', "”": '"', " ": " ", "–": "-", "—": "-", "®": ""}
)


def normalize(text: str) -> str:
    return _WS.sub(" ", text.translate(_QUOTES)).strip().lower()


def verify_quote(quote: str, document_text: str) -> bool:
    """True iff ``quote`` occurs in the document after normalizing whitespace, curly quotes,
    dashes, the ® sign and case."""
    q = normalize(quote)
    return bool(q) and q in normalize(document_text)


def quote_offsets(quote: str, document_text: str) -> list[int]:
    """Offsets in the *original* text of every occurrence of ``quote`` (same normalization as
    ``verify_quote``), so a citation's page can be checked."""
    q = normalize(quote)
    if not q:
        return []
    norm, origin = _normalized_with_origin(document_text)
    out, start = [], 0
    while (k := norm.find(q, start)) >= 0:
        out.append(origin[k])
        start = k + 1
    return out


@lru_cache(maxsize=1)  # many quotes are looked up in the same document
def _normalized_with_origin(document_text: str) -> tuple[str, list[int]]:
    """Normalized text, plus the original offset of each of its characters."""
    norm_chars: list[str] = []
    origin: list[int] = []
    prev_space = True
    for i, ch in enumerate(document_text.translate(_QUOTES).lower()):
        if ch.isspace():
            if not prev_space:
                norm_chars.append(" ")
                origin.append(i)
            prev_space = True
        else:
            norm_chars.append(ch)
            origin.append(i)
            prev_space = False
    return "".join(norm_chars), origin


def verify_ruleset(rs: RuleSet, document_text: str) -> list[str]:
    """Problems with a rule set (empty = OK): unverifiable quotes and duplicate ids."""
    problems = []
    ids = [r.rule_id for r in rs.rules] + [u.rule_id for u in rs.unstructured]
    for dup in {i for i in ids if ids.count(i) > 1}:
        problems.append(f"duplicate rule_id {dup}")
    items: list[Rule | UnstructuredRule] = [*rs.rules, *rs.unstructured]
    document = normalize(document_text)  # once, not once per rule: the prospectus is long
    for r in items:
        quote = normalize(r.citation.quote)
        if not quote or quote not in document:
            problems.append(f"{r.rule_id}: quote not found in document: {r.citation.quote[:80]!r}")
    return problems
