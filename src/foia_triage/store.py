"""C2 Case Record + State Store.

Keeps candidates (AI suggestions) separate from decisions (human actions). Methods that change
case status or create release/legal records exist here, but the architecture test
(tests/test_architecture.py) verifies that only the orchestrator (C4) ever calls them.
"""
from __future__ import annotations

import json

from .clock import Clock
from .db import Database
from .statuses import ALL, TRANSITIONS


class CaseStore:
    def __init__(self, db: Database, clock: Clock):
        self.db = db
        self.clock = clock

    # ---- requests (created by C1, immutable) ---------------------------------
    def insert_request(self, channel: str, text: str, entered_by: int | None,
                       name: str | None, email: str | None) -> tuple[str, str]:
        received_at = self.clock.now_iso()  # R1: server time only
        with self.db.transaction():
            seq = self.db.one("SELECT COALESCE(MAX(seq),0)+1 AS n FROM requests")["n"]
            request_id = f"REQ-{seq:06d}"
            self.db.execute(
                "INSERT INTO requests(seq,request_id,received_at,channel,entered_by,request_text) VALUES (?,?,?,?,?,?)",
                (seq, request_id, received_at, channel, entered_by, text),
            )
            self.db.execute("INSERT INTO requesters(request_id,name,email) VALUES (?,?,?)",
                            (request_id, name, email))
        return request_id, received_at

    def get_request(self, request_id: str) -> dict | None:
        r = self.db.one("SELECT * FROM requests WHERE request_id=?", (request_id,))
        return dict(r) if r else None

    def get_requester(self, request_id: str) -> dict | None:
        r = self.db.one("SELECT name,email FROM requesters WHERE request_id=?", (request_id,))
        return dict(r) if r else None

    # ---- status (C4 only) ------------------------------------------------------
    def init_status(self, request_id: str, status: str) -> None:
        self.db.execute(
            "INSERT INTO case_status(request_id,status,status_changed_at) VALUES (?,?,?)",
            (request_id, status, self.clock.now_iso()),
        )

    def get_status(self, request_id: str) -> dict | None:
        r = self.db.one("SELECT * FROM case_status WHERE request_id=?", (request_id,))
        return dict(r) if r else None

    def set_status(self, request_id: str, new_status: str) -> str:
        """Change status along an allowed transition. Returns the previous status."""
        if new_status not in ALL:
            raise ValueError(f"unknown status {new_status!r}")
        cur = self.get_status(request_id)["status"]
        if new_status not in TRANSITIONS[cur]:
            raise ValueError(f"transition {cur!r} -> {new_status!r} is not allowed")
        self.db.execute(
            "UPDATE case_status SET status=?, status_changed_at=? WHERE request_id=?",
            (new_status, self.clock.now_iso(), request_id),
        )
        return cur

    def mark_sampling(self, request_id: str) -> None:
        self.db.execute("UPDATE case_status SET sampling_marked=1 WHERE request_id=?", (request_id,))

    def list_cases(self, statuses: list[str] | None = None) -> list[dict]:
        sql = ("SELECT r.request_id, r.received_at, r.channel, r.request_text, s.status, "
               "s.status_changed_at, s.sampling_marked FROM requests r "
               "JOIN case_status s ON s.request_id=r.request_id")
        params: list = []
        if statuses:
            sql += " WHERE s.status IN (%s)" % ",".join("?" * len(statuses))
            params = statuses
        sql += " ORDER BY r.seq"
        return [dict(r) for r in self.db.all(sql, params)]

    # ---- AI candidates ---------------------------------------------------------
    def save_suggestion(self, request_id: str, result) -> int:
        cur = self.db.execute(
            "INSERT INTO ai_suggestions(request_id,model_id,prompt_version,department_catalog_version,"
            "category_catalog_version,departments_json,flags_json,confidence,latency_ms,status,created_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (request_id, result.model_id, result.prompt_version, result.department_catalog_version,
             result.category_catalog_version, json.dumps(result.candidate.departments),
             json.dumps(result.candidate.flags), result.candidate.confidence, result.latency_ms,
             "candidate", self.clock.now_iso()),
        )
        return cur.lastrowid

    def latest_suggestion(self, request_id: str) -> dict | None:
        r = self.db.one("SELECT * FROM ai_suggestions WHERE request_id=? ORDER BY suggestion_id DESC LIMIT 1",
                        (request_id,))
        if not r:
            return None
        d = dict(r)
        d["departments"] = json.loads(d.pop("departments_json"))
        d["flags"] = json.loads(d.pop("flags_json"))
        return d

    # ---- human decisions -------------------------------------------------------
    def save_decision(self, request_id: str, suggestion_id: int | None, user_id: int, stage: str,
                      action: str, departments: list[str], flags: list[dict], removed_reasons: dict) -> int:
        cur = self.db.execute(
            "INSERT INTO officer_decisions(request_id,suggestion_id,user_id,stage,action,final_departments_json,"
            "final_flags_json,removed_flag_reasons_json,decided_at) VALUES (?,?,?,?,?,?,?,?,?)",
            (request_id, suggestion_id, user_id, stage, action, json.dumps(departments), json.dumps(flags),
             json.dumps(removed_reasons), self.clock.now_iso()),
        )
        return cur.lastrowid

    def decisions(self, request_id: str) -> list[dict]:
        out = []
        for r in self.db.all("SELECT * FROM officer_decisions WHERE request_id=? ORDER BY decision_id", (request_id,)):
            d = dict(r)
            d["final_departments"] = json.loads(d.pop("final_departments_json"))
            d["final_flags"] = json.loads(d.pop("final_flags_json"))
            d["removed_flag_reasons"] = json.loads(d.pop("removed_flag_reasons_json"))
            out.append(d)
        return out

    def latest_decision(self, request_id: str) -> dict | None:
        ds = self.decisions(request_id)
        return ds[-1] if ds else None

    def save_records_return(self, request_id: str, user_id: int, department_id: str, note: str) -> int:
        return self.db.execute(
            "INSERT INTO records_returns(request_id,user_id,department_id,note,returned_at) VALUES (?,?,?,?,?)",
            (request_id, user_id, department_id, note, self.clock.now_iso()),
        ).lastrowid

    def records_returns(self, request_id: str) -> list[dict]:
        return [dict(r) for r in self.db.all(
            "SELECT * FROM records_returns WHERE request_id=? ORDER BY return_id", (request_id,))]

    def save_legal_review(self, request_id: str, user_id: int, outcome: str, note: str) -> int:
        return self.db.execute(
            "INSERT INTO legal_reviews(request_id,user_id,outcome,note,reviewed_at) VALUES (?,?,?,?,?)",
            (request_id, user_id, outcome, note, self.clock.now_iso()),
        ).lastrowid

    def legal_reviews(self, request_id: str) -> list[dict]:
        return [dict(r) for r in self.db.all(
            "SELECT * FROM legal_reviews WHERE request_id=? ORDER BY review_id", (request_id,))]

    def save_release(self, request_id: str, user_id: int, legal_review_id: int | None) -> int:
        return self.db.execute(
            "INSERT INTO release_actions(request_id,user_id,released_at,legal_review_id) VALUES (?,?,?,?)",
            (request_id, user_id, self.clock.now_iso(), legal_review_id),
        ).lastrowid

    def releases(self, request_id: str) -> list[dict]:
        return [dict(r) for r in self.db.all(
            "SELECT * FROM release_actions WHERE request_id=? ORDER BY release_id", (request_id,))]

    # ---- change entries (R11 / NFR-10) -------------------------------------------
    def save_change_entry(self, change_type: str, description: str, fingerprint: str,
                          supervisor_id: int, counsel_id: int) -> int:
        return self.db.execute(
            "INSERT INTO change_entries(change_type,description,config_fingerprint,supervisor_user_id,"
            "counsel_user_id,created_at) VALUES (?,?,?,?,?,?)",
            (change_type, description, fingerprint, supervisor_id, counsel_id, self.clock.now_iso()),
        ).lastrowid

    def is_fingerprint_approved(self, fingerprint: str) -> bool:
        return self.db.one("SELECT 1 FROM change_entries WHERE config_fingerprint=?", (fingerprint,)) is not None

    def change_entries(self) -> list[dict]:
        return [dict(r) for r in self.db.all("SELECT * FROM change_entries ORDER BY change_id")]
