# Things only Keshav can do

## 1. Link GitHub so Claude can push (blocking for the push only)
`add_repo` for `Kingdarklord15/taperecon` failed with *"link your GitHub account to let Claude
access repositories."* Connect GitHub in claude.ai (Settings → Connectors → GitHub) and grant
access to the repo. Until then all work is committed locally in the session workspace and will
be pushed with full history once access works.

Fallback if linking isn't possible: Claude sends a `git bundle`; you run
```bash
git clone taperecon.bundle taperecon && cd taperecon
git remote set-url origin https://github.com/Kingdarklord15/taperecon.git
git push -u origin main
```

## 2. Your `.env`
`cp .env.example .env` and set `SEC_USER_AGENT="Keshav keshav_dv@mt.iitr.ac.in"`.
