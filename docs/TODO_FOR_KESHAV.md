# Things only Keshav can do

## 1. Link GitHub so Claude can push (blocking for the push only)
The repo is attached to the session, but `git push` returns 403: *"Claude doesn't have GitHub
access to Kingdarklord15/taperecon."* Fix (either):
- install the Claude GitHub App on the repo: https://github.com/apps/claude/installations/select_target
- or re-link GitHub: https://claude.ai/customize/connectors?auth_start=github&auth_start_force=1
 Until then all work is committed locally in the session workspace and will
be pushed with full history once access works.

Fallback if linking isn't possible: Claude sends a `git bundle`; you run
```bash
git clone taperecon.bundle taperecon && cd taperecon
git remote set-url origin https://github.com/Kingdarklord15/taperecon.git
git push -u origin main
```

## 2. Your `.env`
`cp .env.example .env` and set `SEC_USER_AGENT="Keshav keshav_dv@mt.iitr.ac.in"`.

## 3. LLM API key (unlocks the LLM paths; everything else runs without it)
No key was available while building. Add one or both to `.env`:
```
ANTHROPIC_API_KEY=...
OPENAI_API_KEY=...
```
Then, e.g. (responses are cached in `data/llm_cache/`, so each call is paid once):
```bash
uv run python scripts/reconcile.py --deal carmax-2025-2 --labeler llm --provider anthropic --model <model-id>
```
Pick model ids from your provider's current model list - none are hard-coded.

**Free alternative (no key): a local open-weights model with Ollama.** Install Ollama from
ollama.com, then in PowerShell:
```powershell
ollama pull qwen2.5:3b          # ~2 GB; qwen2.5:7b is better if you have 16 GB RAM
uv run python scripts/investigate.py --deal carmax-2025-2 --agent llm --provider local --model qwen2.5:3b --max-steps 4
uv run python scripts/build_demo_bundle.py
```
`LOCAL_LLM_URL` defaults to Ollama's `http://localhost:11434`. The results appear on the
Agent traces page next to the playbook. (The build itself used llama.cpp's server; see ADR 0011.)

## 4. Verify the rule gold set (M4)
`docs/gold/rules_carmax-2025-2.json` was drafted by Claude. Every quote is machine-checked to exist on
the cited page, but you must check each field/operator/threshold against the prospectus (pages 55-56,
140, 10), then set `"verified_by": "Keshav"` and re-approve:
```bash
uv run python scripts/rules.py approve-gold --deal carmax-2025-2 --reviewer Keshav
uv run python scripts/rules.py eval --deal carmax-2025-2
```

## 5. Deploy the live demo (≈10 minutes, free)
1. Sign in at https://render.com with GitHub → **New → Blueprint** → pick `Kingdarklord15/taperecon`.
   Render reads `render.yaml` (Docker web service, free plan, health check `/api/health`).
2. Wait for the build, open the URL, click **Run & review → Start run**.
3. Put the URL in the README ("Live demo") and in `docs/outreach.md`.
Alternative: any VM → `git clone … && docker compose up --build` → port 8000.
(The free plan sleeps when idle; the first request takes ~1 minute.)

## 6. Record the demo video
Script: `docs/demo_script.md` (2 minutes).
