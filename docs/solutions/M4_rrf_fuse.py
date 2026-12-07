"""Reference solution - rrf_fuse (M4). Copied verbatim from taperecon/rules/retrieval.py.

Exercise: make tests/unit/test_rules.py::TestRRF pass, then diff against this file.
"""

from __future__ import annotations

from collections.abc import Sequence


def rrf_fuse(rankings: Sequence[Sequence[str]], k: int = 60) -> list[tuple[str, float]]:
    """Reciprocal Rank Fusion: score(d) = Σ_r 1 / (k + rank_r(d)), ranks starting at 1.

    TODO(keshav): exercise (docs/notes/M4.md). Delete the body, re-implement until
    tests/unit/test_rules.py::TestRRF passes, then compare with docs/solutions/M4_rrf_fuse.py.

    Documents missing from a ranking contribute nothing for it. Output sorted by score
    descending, ties broken by id ascending (deterministic).
    """
    scores: dict[str, float] = {}
    for ranking in rankings:
        for rank, doc_id in enumerate(ranking, start=1):
            scores[doc_id] = scores.get(doc_id, 0.0) + 1.0 / (k + rank)
    return sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))
