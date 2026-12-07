"""C8 Outcome + Audit Record.

Append-only. Every event stores the hash of the previous event, so any later edit,
deletion or reordering is detectable by `verify_chain()` even if someone bypasses the
database triggers with direct file access (NFR-13).
"""
from __future__ import annotations

import hashlib
import json
import sqlite3

from .clock import Clock
from .db import Database

GENESIS = "0" * 64


def _digest(prev: str, request_id, actor_type, actor_id, event_type, before, after, detail_json, ts) -> str:
    payload = json.dumps(
        [prev, request_id, actor_type, actor_id, event_type, before, after, detail_json, ts],
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode()).hexdigest()


class AuditLog:
    def __init__(self, db: Database, clock: Clock):
        self.db = db
        self.clock = clock
        db.tamper_hook = self._on_tamper_attempt

    def append(
        self,
        request_id: str | None,
        actor_type: str,
        actor_id: int | None,
        event_type: str,
        before: str | None = None,
        after: str | None = None,
        detail: dict | None = None,
    ) -> int:
        detail_json = json.dumps(detail or {}, ensure_ascii=False, sort_keys=True)
        ts = self.clock.now_iso()
        with self.db.transaction():
            last = self.db.one("SELECT hash FROM audit_events ORDER BY event_id DESC LIMIT 1")
            prev = last["hash"] if last else GENESIS
            h = _digest(prev, request_id, actor_type, actor_id, event_type, before, after, detail_json, ts)
            cur = self.db.execute(
                "INSERT INTO audit_events(request_id,actor_type,actor_id,event_type,before_state,after_state,"
                "detail_json,timestamp,prev_hash,hash) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (request_id, actor_type, actor_id, event_type, before, after, detail_json, ts, prev, h),
            )
            return cur.lastrowid

    def _on_tamper_attempt(self, sql: str, message: str) -> None:
        """Called by the database layer when an UPDATE/DELETE on a protected table is blocked."""
        self.append(
            None,
            "system",
            None,
            "tamper_attempt_blocked",
            detail={"statement": sql[:200], "reason": message},
        )

    def events_for(self, request_id: str) -> list[dict]:
        rows = self.db.all("SELECT * FROM audit_events WHERE request_id=? ORDER BY event_id", (request_id,))
        return [dict(r) for r in rows]

    def all_events(self) -> list[dict]:
        return [dict(r) for r in self.db.all("SELECT * FROM audit_events ORDER BY event_id")]

    def verify_chain(self) -> tuple[bool, int | None]:
        """Return (ok, first_bad_event_id)."""
        prev = GENESIS
        for r in self.db.all("SELECT * FROM audit_events ORDER BY event_id"):
            expected = _digest(
                prev, r["request_id"], r["actor_type"], r["actor_id"], r["event_type"],
                r["before_state"], r["after_state"], r["detail_json"], r["timestamp"],
            )
            if r["prev_hash"] != prev or r["hash"] != expected:
                return False, r["event_id"]
            prev = r["hash"]
        return True, None
