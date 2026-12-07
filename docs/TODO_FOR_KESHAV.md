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
