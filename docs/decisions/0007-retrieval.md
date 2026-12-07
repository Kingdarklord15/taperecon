# ADR 0007 - Prospectus retrieval: BM25 + LSA dense + RRF

Status: accepted (2026-12-07)

## Context
The brief asks for hybrid retrieval (dense + BM25 + RRF) over the prospectus. Neural sentence
embeddings (sentence-transformers) pull in PyTorch (GBs) and a model download from Hugging Face,
which is slow in CI and unreliable in the build environment.

## Options
1. sentence-transformers (e.g. MiniLM) + FAISS.
2. LSA: TF-IDF (1-2 grams) -> TruncatedSVD(128), cosine; fitted per document.
3. BM25 only.

## Decision
Option 2 behind a small `HybridRetriever` (BM25 + dense, fused with RRF, k=60); the dense encoder
is swappable. Retrieval quality is *measured* (gold-quote recall @k per mode in
`results/rule_extraction.md`), so a neural encoder can be added later and compared on the same table.

## Result (CarMax 2025-2, 16 gold rule quotes, 4 queries)
bm25 10/13/16 at k=4/8/12; dense 12/15/15; hybrid 9/15/15. Hybrid is not better than its best
component here at small k - reported as-is.
