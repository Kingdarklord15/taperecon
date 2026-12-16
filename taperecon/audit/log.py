"""Append-only, hash-chained audit log.

Every agent step, tool call, LLM call, rule version and reviewer action is one ``AuditEvent``.
Each event stores ``prev_hash`` (the previous event's hash in the same run) and its own
``hash`` = sha256(prev_hash + canonical JSON of the event). Changing or deleting any past event
breaks the chain, which ``verify_chain`` detects. In Postgres the table additionally has a
trigger that rejects UPDATE and DELETE (migration 0002).

Two backends with the same interface: ``JsonlAuditLog`` (files; tests, offline runs) and
``PostgresAuditLog``.
"""

from __future__ import annotations

import hashlib
import json
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal, Protocol

from pydantic import BaseModel, Field

Actor = Literal["system", "agent", "tool", "llm", "human"]
GENESIS = "0" * 64


def sha(obj: Any) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, default=str).encode()).hexdigest()


class AuditEvent(BaseModel):
    run_id: str
    seq: int
    ts: str = Field(default_factory=lambda: datetime.now(UTC).isoformat(timespec="microseconds"))
    actor: Actor
    step: str  # e.g. "reconcile", "investigate", "tool:query_loans", "review"
    event: str  # short description
    model: str | None = None
    prompt_hash: str | None = None
    input_hash: str | None = None
    output_hash: str | None = None
    rule_version: str | None = None
    payload: dict[str, Any] = Field(default_factory=dict)
    prev_hash: str = GENESIS
    hash: str = ""

    def compute_hash(self) -> str:
        body = self.model_dump(mode="json", exclude={"hash"})
        return sha([self.prev_hash, body])


class AuditLog(Protocol):
    def append(self, run_id: str, actor: Actor, step: str, event: str, **kw: Any) -> AuditEvent: ...

    def events(self, run_id: str) -> list[AuditEvent]: ...


def verify_chain(events: list[AuditEvent]) -> list[str]:
    """Problems with a run's chain (empty = intact)."""
    problems = []
    prev = GENESIS
    for i, e in enumerate(sorted(events, key=lambda e: e.seq)):
        if e.seq != i:
            problems.append(f"seq gap at {i} (found {e.seq})")
        if e.prev_hash != prev:
            problems.append(f"seq {e.seq}: prev_hash does not match previous event")
        if e.compute_hash() != e.hash:
            problems.append(f"seq {e.seq}: hash mismatch (event was modified)")
        prev = e.hash
    return problems


class JsonlAuditLog:
    """One JSON line per event in ``<root>/<run_id>.jsonl``; opened in append mode only."""

    def __init__(self, root: Path) -> None:
        self.root = root
        root.mkdir(parents=True, exist_ok=True)
        # run_id -> (file size, next seq, last hash) after our latest append. It saves re-reading
        # the whole log for every new event. If the size on disk differs, another process has
        # written to the file, so the log is read again.
        self._tail: dict[str, tuple[int, int, str]] = {}
        self._lock = threading.Lock()

    def _path(self, run_id: str) -> Path:
        return self.root / f"{run_id}.jsonl"

    def events(self, run_id: str) -> list[AuditEvent]:
        p = self._path(run_id)
        if not p.exists():
            return []
        return [
            AuditEvent.model_validate_json(line)
            for line in p.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]

    def append(self, run_id: str, actor: Actor, step: str, event: str, **kw: Any) -> AuditEvent:
        with self._lock:  # two threads must never extend the chain from the same event
            seq, prev_hash = self._next(run_id)
            e = AuditEvent(
                run_id=run_id,
                seq=seq,
                actor=actor,
                step=step,
                event=event,
                prev_hash=prev_hash,
                **kw,
            )
            e.hash = e.compute_hash()
            path = self._path(run_id)
            with path.open("a", encoding="utf-8") as fh:
                fh.write(e.model_dump_json() + "\n")
            self._tail[run_id] = (path.stat().st_size, seq + 1, e.hash)
        return e

    def _next(self, run_id: str) -> tuple[int, str]:
        """(seq, prev_hash) for the next event of a run."""
        path = self._path(run_id)
        size = path.stat().st_size if path.exists() else 0
        known = self._tail.get(run_id)
        if known is not None and known[0] == size:
            return known[1], known[2]
        prior = self.events(run_id)
        return len(prior), prior[-1].hash if prior else GENESIS


class PostgresAuditLog:
    def __init__(self, database_url: str) -> None:
        self.url = database_url.replace("postgresql+psycopg://", "postgresql://")

    def events(self, run_id: str) -> list[AuditEvent]:
        import psycopg

        with psycopg.connect(self.url, connect_timeout=5) as c:
            rows = c.execute(
                "SELECT event FROM audit_log WHERE run_id = %s ORDER BY seq", (run_id,)
            ).fetchall()
        return [AuditEvent.model_validate(r[0]) for r in rows]

    def append(self, run_id: str, actor: Actor, step: str, event: str, **kw: Any) -> AuditEvent:
        import psycopg
        from psycopg.types.json import Jsonb

        with psycopg.connect(self.url, connect_timeout=5) as c:
            c.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (run_id,))
            row = c.execute(
                "SELECT seq, hash FROM audit_log WHERE run_id = %s ORDER BY seq DESC LIMIT 1",
                (run_id,),
            ).fetchone()
            e = AuditEvent(
                run_id=run_id,
                seq=0 if row is None else row[0] + 1,
                actor=actor,
                step=step,
                event=event,
                prev_hash=GENESIS if row is None else row[1],
                **kw,
            )
            e.hash = e.compute_hash()
            c.execute(
                "INSERT INTO audit_log (run_id, seq, ts, actor, step, event_name, model, prompt_hash, input_hash, output_hash, rule_version, prev_hash, hash, event) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                (
                    e.run_id,
                    e.seq,
                    e.ts,
                    e.actor,
                    e.step,
                    e.event,
                    e.model,
                    e.prompt_hash,
                    e.input_hash,
                    e.output_hash,
                    e.rule_version,
                    e.prev_hash,
                    e.hash,
                    Jsonb(e.model_dump(mode="json")),
                ),
            )
            c.commit()
        return e
