"""Reference solution - name_similarity (M6). Copied verbatim from taperecon/ingest/column_mapper.py.

Exercise: make tests/unit/test_mapping.py::test_name_similarity_uses_abbreviations pass, then diff against this file.
"""

from __future__ import annotations

from difflib import SequenceMatcher

from taperecon.ingest.column_mapper import _tokens


def name_similarity(messy: str, canonical: str) -> float:
    """TODO(keshav): exercise (docs/notes/M6.md); solution in docs/solutions/M6_name_similarity.py.

    Similarity in [0, 1] between a messy header and a canonical field name: the max of
    token-set Jaccard (after abbreviation expansion) and character-sequence ratio."""
    a, b = set(_tokens(messy)), set(_tokens(canonical))
    jac = len(a & b) / len(a | b) if a | b else 0.0
    seq = SequenceMatcher(None, " ".join(sorted(a)), " ".join(sorted(b))).ratio()
    return max(jac, 0.8 * seq)
