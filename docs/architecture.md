# Architecture

```mermaid
flowchart TD
    subgraph EDGAR["SEC EDGAR (public)"]
        EX102["ABS-EE EX-102<br/>loan tape XML"]
        EX103["ABS-EE EX-103<br/>servicer notes"]
        EX99["10-D EX-99.1<br/>servicer certificate"]
        P424["424B5<br/>prospectus"]
    end
    FETCH["scripts/fetch_edgar.py<br/>index-driven, rate-limited, cached"]
    EDGAR --> FETCH
    FETCH --> CRACK["Tape Cracker<br/>lxml.iterparse → Arrow decimal128<br/>Pandera schema (SEC XSD)"]
    MESSY["Messy servicer CSV<br/>(synth/messify)"] --> MAP["Column Mapping Agent<br/>fingerprints + Hungarian<br/>validation gate · LLM optional"]
    MAP --> CRACK
    CRACK --> STORE[("Parquet + Postgres<br/>loan_tape")]
    CRACK --> DQ["Data-quality report<br/>identity · roll-forward · retention"]
    STORE --> ANALYTICS["Pool Analytics<br/>exact Decimal metrics"]
    EX99 --> PARSE["Report parser<br/>deterministic, cited lines"]
    PARSE --> LABEL["Line → metric labels<br/>curated map | LLM (validated)"]
    P424 --> RAG["Prospectus RAG<br/>BM25 + LSA + RRF"]
    RAG --> EXTRACT["Rule extraction<br/>pattern baseline | LLM<br/>quote + page verified"]
    EXTRACT --> APPROVE["Human approves<br/>versioned rule set"]
    ANALYTICS --> RECON["Reconciler<br/>precision-aware tolerance"]
    LABEL --> RECON
    APPROVE --> ENGINE["Rule engine<br/>per-loan reasons · triggers"]
    STORE --> ENGINE
    RECON --> INV["Break Investigator<br/>read-only tools · budget<br/>hypotheses verified by code"]
    ENGINE --> REVIEW
    INV --> REVIEW{{"Human review<br/>LangGraph interrupt<br/>approve · override · send back"}}
    REVIEW -->|send back| INV
    REVIEW --> PACK["Reconciliation pack<br/>Excel + PDF"]
    AUDIT[("Audit log<br/>append-only, hash-chained")]
    CRACK -.-> AUDIT
    RECON -.-> AUDIT
    INV -.-> AUDIT
    REVIEW -.-> AUDIT
    ENV["TapeReconEnv<br/>corruptor · tasks · verifiers"] --> LB["results/leaderboard.md"]
    API["FastAPI + UI"] --> PACK
```

## Principles
1. **LLMs read and interpret; code computes.** Every number comes from tested Python. LLM
   outputs are Pydantic-validated, cited (quotes verified against the source, labels anchored to
   report text), retried at most twice, and cached.
2. **Every number traces to a source.** Tape rows carry `source_file` and `source_row`. Reported figures
   carry table/row/line plus the raw text. Rules carry a verified quote and page.
3. **Human in the loop by construction.** The graph can't reach export without a review decision.
4. **Honest evaluation.** Deterministic baselines, held-out seeds, ablations, and no invented LLM results.

## Code map
| Package | Responsibility |
|---|---|
| `ingest/` | EDGAR fetch, XML cracker, DQ, storage, column mapper |
| `schema/` | Canonical schema generated from the SEC XSD |
| `analytics/` | Pool metrics |
| `reports/` | Servicer certificate parsing, labels, pack export |
| `rules/` | DSL, document/chunks, retrieval, extraction, engine, registry |
| `recon/` | Reconciler, investigation tools, investigator |
| `agents/` | LangGraph pipeline |
| `llm/` | Provider interface, FakeLLM, cache, versioned prompts |
| `audit/` | Hash-chained audit log |
| `env/` | RL environment, corruptor, verifiers, agents |
| `api/` | FastAPI app and static UI |

Decisions: `docs/decisions/0001`–`0009`. Learning notes: `docs/notes/M0`–`M8`.
