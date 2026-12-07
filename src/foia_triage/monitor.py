"""C7 Clock + Escalation Monitor.

Computes elapsed time and attention indicators. It raises alerts and supervisor-queue entries
and NEVER changes case status (R10). Thresholds are internal office targets, not statutory deadlines.
"""
from __future__ import annotations

from . import queues as q
from .audit import AuditLog
from .clock import Clock, parse
from .config import Settings
from .db import Database
from .statuses import OPEN
from .store import CaseStore


class ClockMonitor:
    def __init__(self, db: Database, store: CaseStore, queues: q.QueueService, audit: AuditLog,
                 clock: Clock, settings: Settings):
        self.db, self.store, self.queues, self.audit = db, store, queues, audit
        self.clock, self.settings = clock, settings

    def elapsed_hours(self, received_at: str, end: str | None = None) -> float:
        end_dt = parse(end) if end else self.clock.now()
        return max(0.0, (end_dt - parse(received_at)).total_seconds() / 3600)

    def level(self, elapsed_hours: float, status: str) -> str:
        """Pure function used for display: ok | attention | overdue."""
        if status == "Released":
            return "ok"
        if elapsed_hours >= self.settings.overdue_hours:
            return "overdue"
        if elapsed_hours >= self.settings.attention_hours:
            return "attention"
        return "ok"

    def run(self) -> int:
        """Scan open cases and raise any new alerts. Returns the number of alerts created."""
        created = 0
        with self.db.transaction():
            for case in self.store.list_cases(OPEN):
                hours = self.elapsed_hours(case["received_at"])
                lvl = self.level(hours, case["status"])
                if lvl == "ok":
                    continue
                levels = ["attention"] + (["overdue"] if lvl == "overdue" else [])
                for each in levels:
                    cur = self.db.execute(
                        "INSERT OR IGNORE INTO alerts(request_id,level,created_at) VALUES (?,?,?)",
                        (case["request_id"], each, self.clock.now_iso()))
                    if cur.rowcount:
                        created += 1
                        self.queues.add(q.SUPERVISOR, case["request_id"],
                                        f"{each.capitalize()}: open {hours:.0f} hours")
                        self.audit.append(case["request_id"], "system", None, f"{each}_alert",
                                          detail={"elapsed_hours": round(hours, 1), "status": case["status"]})
        return created

    def alerts(self) -> list[dict]:
        return [dict(r) for r in self.db.all("SELECT * FROM alerts ORDER BY alert_id")]
