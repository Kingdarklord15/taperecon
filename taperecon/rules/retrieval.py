"""Hybrid retrieval over prospectus chunks: BM25 (sparse) + LSA (dense) fused with RRF.

Dense vectors are TF-IDF -> TruncatedSVD (latent semantic analysis), fitted on the document's
own chunks. It's a lightweight, dependency-light stand-in for neural sentence embeddings
(ADR 0007): it captures term co-occurrence ("simple interest" ~ "contract rate") without a
multi-GB model download, and the ``Retriever`` interface lets a sentence-transformers encoder
be swapped in later.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np
from rank_bm25 import BM25Okapi
from sklearn.decomposition import TruncatedSVD
from sklearn.feature_extraction.text import TfidfVectorizer

from taperecon.rules.document import Chunk

_TOKEN = re.compile(r"[a-z0-9%$.]+")


def tokenize(text: str) -> list[str]:
    return [t.strip(".") for t in _TOKEN.findall(text.lower()) if t.strip(".")]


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


@dataclass
class Hit:
    chunk: Chunk
    score: float
    bm25_rank: int | None
    dense_rank: int | None


class HybridRetriever:
    def __init__(self, chunks: Sequence[Chunk], dense_dims: int = 128, seed: int = 0) -> None:
        self.chunks = list(chunks)
        self.ids = [c.chunk_id for c in self.chunks]
        self._bm25 = BM25Okapi([tokenize(c.section + " " + c.text) for c in self.chunks])
        self._tfidf = TfidfVectorizer(
            sublinear_tf=True, ngram_range=(1, 2), min_df=2, stop_words="english"
        )
        x = self._tfidf.fit_transform([c.section + " " + c.text for c in self.chunks])
        dims = min(dense_dims, x.shape[1] - 1, len(self.chunks) - 1)
        self._svd = TruncatedSVD(n_components=dims, random_state=seed)
        z = self._svd.fit_transform(x)
        self._dense = z / np.maximum(np.linalg.norm(z, axis=1, keepdims=True), 1e-12)

    def bm25_ranking(self, query: str, n: int) -> list[str]:
        scores = self._bm25.get_scores(tokenize(query))
        order = np.argsort(-scores, kind="stable")[:n]
        return [self.ids[i] for i in order]

    def dense_ranking(self, query: str, n: int) -> list[str]:
        q = self._svd.transform(self._tfidf.transform([query]))
        q = q / max(float(np.linalg.norm(q)), 1e-12)
        sims = self._dense @ q.ravel()
        order = np.argsort(-sims, kind="stable")[:n]
        return [self.ids[i] for i in order]

    def search(self, query: str, k: int = 8, mode: str = "hybrid", pool: int = 50) -> list[Hit]:
        bm = self.bm25_ranking(query, pool)
        dn = self.dense_ranking(query, pool)
        if mode == "bm25":
            fused = [(d, 1.0 / (60 + i)) for i, d in enumerate(bm, 1)]
        elif mode == "dense":
            fused = [(d, 1.0 / (60 + i)) for i, d in enumerate(dn, 1)]
        else:
            fused = rrf_fuse([bm, dn])
        by_id = {c.chunk_id: c for c in self.chunks}
        bm_rank = {d: i for i, d in enumerate(bm, 1)}
        dn_rank = {d: i for i, d in enumerate(dn, 1)}
        return [Hit(by_id[d], s, bm_rank.get(d), dn_rank.get(d)) for d, s in fused[:k]]


# Queries used to gather rule-bearing passages from an auto ABS prospectus.
RULE_QUERIES: dict[str, str] = {
    "eligibility": "criteria applicable to selection of receivables each receivable eligibility",
    "delinquency_trigger": "delinquency trigger means percentage asset representations review",
    "optional_purchase": "optional purchase clean-up call pool balance 10% or less of cutoff date",
    "concentration": "concentration limit maximum percentage of pool balance obligor state",
}
