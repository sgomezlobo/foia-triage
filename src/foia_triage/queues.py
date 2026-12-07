"""C5 Task + Queue Service. Holds queue entries and simulated liaison notifications (I5)."""
from __future__ import annotations

from .clock import Clock
from .db import Database

TRIAGE = "triage"
LEGAL = "legal"
SUPERVISOR = "supervisor"


def liaison_queue(dept_id: str) -> str:
    return f"liaison:{dept_id}"


class QueueService:
    def __init__(self, db: Database, clock: Clock):
        self.db = db
        self.clock = clock

    def add(self, queue: str, request_id: str, reason: str) -> None:
        self.db.execute(
            "INSERT INTO queue_entries(queue,request_id,reason,created_at) VALUES (?,?,?,?)",
            (queue, request_id, reason, self.clock.now_iso()),
        )

    def close(self, request_id: str, queue_prefix: str) -> None:
        self.db.execute(
            "UPDATE queue_entries SET closed_at=? WHERE request_id=? AND closed_at IS NULL AND queue LIKE ?",
            (self.clock.now_iso(), request_id, queue_prefix + "%"),
        )

    def open_entries(self, queue_prefix: str) -> list[dict]:
        return [dict(r) for r in self.db.all(
            "SELECT * FROM queue_entries WHERE closed_at IS NULL AND queue LIKE ? ORDER BY entry_id",
            (queue_prefix + "%",))]

    def ever_in_queue(self, request_id: str, queue_prefix: str) -> bool:
        return self.db.one(
            "SELECT 1 FROM queue_entries WHERE request_id=? AND queue LIKE ?",
            (request_id, queue_prefix + "%")) is not None

    def notify_liaison(self, request_id: str, department_id: str, scoped_text: str) -> None:
        """Simulated I5. Called only after an OfficerDecision exists (G3)."""
        self.db.execute(
            "INSERT INTO notifications(request_id,department_id,scoped_text,created_at) VALUES (?,?,?,?)",
            (request_id, department_id, scoped_text, self.clock.now_iso()),
        )

    def notifications_for(self, request_id: str) -> list[dict]:
        return [dict(r) for r in self.db.all(
            "SELECT * FROM notifications WHERE request_id=? ORDER BY notification_id", (request_id,))]

    def departments_notified(self, request_id: str) -> set[str]:
        return {r["department_id"] for r in self.notifications_for(request_id)}
