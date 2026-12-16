# Review and improvements (2026-12-16)

A review of the whole project. Same tech stack, no new dependency, and **no result changed**.

## What was wrong, and the fix

| # | Problem | Fix | Where |
|---|---|---|---|
| 1 | **The project failed on Windows.** Files were opened without an encoding. Windows then uses cp1252, which can't read the curly quotes in the gold rules or write `Σ` and `✅`. `run_all.py` crashed and the *Deal rules* page returned a 500. CI runs on Linux, so it never showed. | `encoding="utf-8"` on every text file call, a test that fails if one is missing, and a Windows job in CI. | `tests/unit/test_encoding.py` |
| 1b | **Rules came out differently on Windows.** The prospectus writes curly quotes as `&#147;`. The HTML parser in lxml's Windows package is older and returned control characters, so the delinquency trigger's quote wasn't found. | Text is cleaned the same way everywhere. | `taperecon/htmltext.py` |
| 1c | **A missing database blocked for over 4 minutes on Windows** (the driver waits 130 s per address). | A 5-second limit. | `ingest/store.py`, `audit/log.py` |
| 2 | **`run_eval.py` ran out of memory.** Every process loaded all four months and all 75 columns, about 1.2 GB each, with one process per CPU core. | Load two months; at most 4 processes. | `load_processed_tapes(columns, periods)` |
| 3 | **The LLM agent could crash the run** on broken JSON, a wrong argument type, a busy server, or a tool budget that ended mid-check. | Each case is now retried or recorded in the trace. | `llm/client.py`, `investigator.py` |
| 4 | **A hole in the grounding check.** Numbers the model put in its own tool call counted as "observed", so it could cite a loan ID it made up. | Only what tools and the verifier returned counts. | `observed` in `investigator.py` |
| 5 | **`get_report_cell` never worked** in `scripts/investigate.py`: it was given no report lines. | The lines are now loaded. | `scripts/investigate.py` |
| 6 | **The API returned 500** for an unknown deal or month. A double click could resume a run twice, and a sign-off could be anonymous. | 404 and 422 with a reason, a lock, and a required name. | `api/app.py` |
| 7 | **Web app:** Back left the site, a slow page could replace the one opened after it, and a failed load stayed failed. | Navigation uses the URL, late pages are dropped, failures are retried. | `static/app.js` |
| 8 | **`--db` did nothing when the tapes were cached.** | It always loads now, and Postgres is opt-in. | `scripts/crack_tapes.py` |

Fix 4 makes the agent's check stricter. Replaying the stored traces gives the same verdict for every
proposal, so the published LLM results stand. Fix 5 only affects future LLM runs.

## Speed

| Step | Before | After |
|---|---|---|
| Data quality, tapes already loaded | 7.4 s | 2.7 s |
| Pool figures | 6.4 s | 3.9 s |
| Tie-out | 6.2 s | 3.6 s |
| Deal rules | 7.0 s | 3.9 s |
| Rule extraction eval | 5.0 s | 2.4 s |
| Column mapping eval | 12.3 s | 6.3 s |
| Leaderboard | 19.5 s, 2.4 GB | 8.4 s, 1.6 GB |
| Calibration | 10.1 s | 5.7 s |
| Every step (11 in all) | 99 s | 58 s |
| First page load | 227 kB | 44 kB |

**How it was measured:** old and new code one after the other on the same 2-core machine, on a tape
the size of the real one (79,170 loans, 4 months) made by repeating the committed sample. It is
**not** the real SEC tape, so use it to compare the two columns. Every output file was then compared:
metrics, reconciliation, rules, investigations, data quality and evaluation scores were identical.
The only differences were a timestamp and the recorded run times.

**Where the time went:**
- *Loading columns nobody used.* A Parquet file stores each column separately, so reading 17 of 75 is cheap.
- *Doing the same work again.* The audit log re-read its file for each event (800 events: 1.0 s, now 0.03 s),
  and the prospectus was cleaned up once per rule.
- *One value at a time.* Arrow subtracts whole decimal columns in C++, and the result is still exact.

**Left alone on purpose:** the XML cracker. Parsing alone is 2 s of its 5 s per file, so a rewrite
would save about a second, once per file, and be harder to read.

## Interview questions
1. **Your evaluation ran out of memory on a 4 GB machine. How did you find out why?**
   It looked like a deadlock: no output and an idle parent process. But the jobs finished in seconds
   when run one by one, and the stack traces showed every worker still loading data. One process
   needed 1.2 GB, and there was one per core. The fix was to load less, not to change the parallelism.
2. **Why did CI stay green while the project was broken on Windows?**
   CI only ran Linux, where the default encoding is UTF-8. The lesson is to test on the system your
   users have, and to write defaults that matter into the code.
3. **How do you know the faster code gives the same numbers?**
   Old and new ran on the same input and the output files were compared. A test also runs the data
   checks on Arrow and plain Python columns and requires the same report. Money stays decimal
   throughout; floats are only used for range checks and scores.
4. **The audit log now remembers its last hash. What if another process writes to the file?**
   It also remembers the file size. If the size on disk differs, it reads the file again.
   `test_audit_log_stays_intact_with_two_writers` alternates two writers and checks the chain. Two
   processes writing at the very same moment could still clash; the Postgres log uses a lock for that.
5. **Why must numbers in the model's own tool calls not count as evidence?**
   The model chooses them. If they counted, it could invent a loan ID, look it up, get nothing back,
   and then cite it as a fact.
