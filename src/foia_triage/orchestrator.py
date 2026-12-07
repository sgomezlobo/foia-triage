"""C4 Workflow Orchestrator.

The only component allowed to change case status. It contains no AI. Gates G1, G3, G4, G5 and
the role check G6 live here as plain code, so no AI output and no client request can skip them.

Every public action that changes a case is `@guarded`: it runs in one database transaction and,
if it is refused, the refusal is written to the audit log (outside the rolled-back transaction).
"""
from __future__ import annotations

import hmac
from functools import wraps

from . import queues as q
from . import statuses as st
from .audit import AuditLog
from .auth import COUNSEL, LIAISON, OFFICER, STAFF, SUPERVISOR, User, require_role, require_user
from .catalogs import Catalogs
from .clock import Clock
from .config import Settings
from .db import Database
from .errors import AppError, BadRequest, Conflict, Forbidden, NotFound, Unprocessable
from .intake import IntakeService
from .monitor import ClockMonitor
from .store import CaseStore
from .triage.service import TriageFailure, TriageService

LEGAL_OUTCOMES = ("cleared_for_release", "release_with_redactions", "withhold_exempt")


def guarded(action: str):
    def deco(fn):
        @wraps(fn)
        def wrapper(self: "Orchestrator", user, request_id, *args, **kwargs):
            try:
                with self.db.transaction():
                    return fn(self, user, request_id, *args, **kwargs)
            except AppError as exc:
                self._log_blocked(user, request_id, action, exc)
                raise
        return wrapper
    return deco


class Orchestrator:
    def __init__(self, db: Database, store: CaseStore, audit: AuditLog, queues: q.QueueService,
                 triage: TriageService, intake: IntakeService, monitor: ClockMonitor,
                 catalogs: Catalogs, clock: Clock, settings: Settings):
        self.db, self.store, self.audit, self.queues = db, store, audit, queues
        self.triage, self.intake, self.monitor = triage, intake, monitor
        self.catalogs, self.clock, self.settings = catalogs, clock, settings

    # ------------------------------------------------------------------ helpers
    def _log_blocked(self, user: User | None, request_id: str | None, action: str, exc: AppError) -> None:
        self.audit.append(request_id, "user" if user else "system", user.user_id if user else None,
                          "action_blocked",
                          detail={"action": action, "http_status": exc.status, "reason": exc.message})

    def _case(self, request_id: str) -> dict:
        s = self.store.get_status(request_id)
        if not s:
            raise NotFound(f"No request with ID {request_id}.")
        return s

    @staticmethod
    def _actor(user: User) -> tuple[str, int]:
        return "user", user.user_id

    def _final_flags(self, request_id: str) -> list[dict]:
        d = self.store.latest_decision(request_id)
        return d["final_flags"] if d else []

    def _move(self, request_id: str, new_status: str, actor_type: str, actor_id: int | None,
              event_type: str, detail: dict | None = None) -> None:
        before = self.store.set_status(request_id, new_status)
        detail = dict(detail or {})
        gate = st.GATES.get((before, new_status))
        if gate:
            detail["gate"] = gate
        self.audit.append(request_id, actor_type, actor_id, event_type, before, new_status, detail)

    # ------------------------------------------------------------------ G1 intake (C1 -> C2 -> C8)
    def submit_request(self, channel: str, text, requester: dict | None = None,
                       user: User | None = None, intake_key: str | None = None) -> dict:
        try:
            self._check_channel_permission(channel, user, intake_key)
            with self.db.transaction():
                entered_by = user.user_id if (channel == "in_person" and user) else None
                request_id, received_at, _ = self.intake.create(channel, text, requester, entered_by)
                self.store.init_status(request_id, st.PENDING)
                self.queues.add(q.TRIAGE, request_id, "New request")
                self.audit.append(request_id, "user" if entered_by else "system", entered_by,
                                  "request_received", None, st.PENDING,
                                  {"channel": channel, "gate": "G1", "entered_by": entered_by})
            return {"request_id": request_id, "received_at": received_at, "status": st.PENDING}
        except AppError as exc:
            self.audit.append(None, "user" if user else "system", user.user_id if user else None,
                              "intake_rejected",
                              detail={"channel": channel, "http_status": exc.status, "reason": exc.message})
            raise

    def _check_channel_permission(self, channel: str, user: User | None, intake_key: str | None) -> None:
        if channel == "portal":
            return
        if channel == "email":
            if not intake_key or not hmac.compare_digest(intake_key, self.settings.intake_key):
                raise Forbidden("Email intake requires the mail-gateway key.")
            return
        if channel == "in_person":
            require_role(user, STAFF, OFFICER)
            return
        raise BadRequest("Unknown channel.")

    # ------------------------------------------------------------------ C3 call + R6/R7 fallbacks
    def config_approved(self) -> bool:
        return self.store.is_fingerprint_approved(self.triage.fingerprint())

    def run_triage(self, request_id: str) -> str:
        """Ask the AI for a candidate suggestion. Never raises for AI problems: they become Manual triage."""
        case = self._case(request_id)
        if case["status"] != st.PENDING:
            raise Conflict(f"Triage already ran for {request_id} (status: {case['status']}).")
        text = self.store.get_request(request_id)["request_text"]

        failure: TriageFailure | None = None
        result = None
        if not self.config_approved():
            failure = TriageFailure("unapproved_configuration",
                                    "No signed change entry for the current model/prompt/catalogs", 0)
        else:
            try:  # the AI call happens OUTSIDE any database transaction
                result = self.triage.triage(text)
            except TriageFailure as exc:
                failure = exc

        with self.db.transaction():
            if self._case(request_id)["status"] != st.PENDING:
                return self._case(request_id)["status"]
            if failure:
                self.audit.append(request_id, "ai", None, "ai_failure", detail={
                    "reason": failure.reason, "detail": failure.detail, "attempts": failure.attempts,
                    "model_id": self.triage.model_id})
                self._move(request_id, st.MANUAL, "system", None, "moved_to_manual_triage",
                           {"cause": "ai_failure", "rule": "R6"})
                return st.MANUAL
            sid = self.store.save_suggestion(request_id, result)
            cand = result.candidate
            self.audit.append(request_id, "ai", None, "ai_suggestion_created", detail={
                "suggestion_id": sid, "model_id": result.model_id, "prompt_version": result.prompt_version,
                "department_catalog_version": result.department_catalog_version,
                "category_catalog_version": result.category_catalog_version,
                "departments": cand.departments, "flags": cand.flags, "confidence": cand.confidence,
                "latency_ms": result.latency_ms, "attempts": result.attempts, "status": "candidate"})
            if not cand.departments or cand.confidence == "Low":
                self._move(request_id, st.MANUAL, "system", None, "moved_to_manual_triage",
                           {"cause": "low_confidence_or_no_department", "rule": "R7"})
                return st.MANUAL
            self._move(request_id, st.SUGGESTION, "system", None, "suggestion_ready", {"suggestion_id": sid})
            return st.SUGGESTION

    # ------------------------------------------------------------------ G3 routing decision (I3)
    @guarded("decision")
    def submit_decision(self, user: User | None, request_id: str, action: str,
                        departments: list[str] | None = None, flags: list | None = None,
                        reasons: dict | None = None) -> dict:
        require_role(user, OFFICER)
        case = self._case(request_id)
        if case["status"] not in (st.SUGGESTION, st.MANUAL):
            raise Conflict(f"A routing decision can only be made while the case is in "
                           f"'{st.SUGGESTION}' or '{st.MANUAL}' (now: '{case['status']}').")
        if action not in ("accepted", "modified", "rejected"):
            raise Unprocessable("Action must be accepted, modified or rejected.")
        sugg = self.store.latest_suggestion(request_id)
        confident = bool(sugg and sugg["departments"] and sugg["confidence"] != "Low")
        reasons = {k: (v or "").strip() for k, v in (reasons or {}).items()}

        if action == "accepted":
            if case["status"] != st.SUGGESTION or not confident:
                raise Unprocessable("There is no confident suggestion to accept. Choose a department.")
            final_depts = [d["department_id"] for d in sugg["departments"]]
            final_flags = [{"category": f["category"], "text_span": f["text_span"], "source": "ai"}
                           for f in sugg["flags"]]
        else:
            final_depts = list(dict.fromkeys(departments or []))
            if not final_depts:
                raise Unprocessable("Choose at least one department.")
            bad = [d for d in final_depts if d not in self.catalogs.department_ids]
            if bad:
                raise Unprocessable(f"Unknown department: {bad[0]}.")
            ai_spans = {f["category"]: f["text_span"] for f in (sugg["flags"] if sugg else [])}
            final_flags = []
            for f in flags or []:
                cat = f if isinstance(f, str) else f.get("category")
                if cat not in self.catalogs.category_ids:
                    raise Unprocessable(f"Unknown exemption category: {cat}.")
                if any(x["category"] == cat for x in final_flags):
                    continue
                span = None if isinstance(f, str) else f.get("text_span")
                final_flags.append({"category": cat, "text_span": span or ai_spans.get(cat),
                                    "source": "ai" if cat in ai_spans else "officer"})
        if not sugg:
            action = "manual"  # nothing to accept or reject

        ai_cats = {f["category"] for f in (sugg["flags"] if sugg else [])}
        removed = sorted(ai_cats - {f["category"] for f in final_flags})
        missing = [c for c in removed if not reasons.get(c)]
        if missing:
            names = ", ".join(self.catalogs.category_name(c) for c in missing)
            raise Unprocessable(f"A short reason is required when removing an AI flag: {names}.")
        removed_reasons = {c: reasons[c] for c in removed}

        did = self.store.save_decision(request_id, sugg["suggestion_id"] if sugg else None, user.user_id,
                                       "triage", action, final_depts, final_flags, removed_reasons)
        self.queues.close(request_id, q.TRIAGE)
        self._move(request_id, st.AWAITING, *self._actor(user), "officer_decision", {
            "decision_id": did, "action": action, "suggestion_id": sugg["suggestion_id"] if sugg else None,
            "final_departments": final_depts, "final_flags": final_flags,
            "removed_flag_reasons": removed_reasons})
        scoped = self.store.get_request(request_id)["request_text"]
        for dept in final_depts:
            self.queues.add(q.liaison_queue(dept), request_id, "Routed by records officer")
            self.queues.notify_liaison(request_id, dept, scoped)  # simulated I5, after G3
            self.audit.append(request_id, "system", None, "liaison_notified",
                              detail={"department_id": dept, "gate": "G3"})
        if removed:
            self.store.mark_sampling(request_id)
            self.queues.add(q.SUPERVISOR, request_id, "Sampling: officer removed an AI flag")
            self.audit.append(request_id, "system", None, "marked_for_supervisor_sampling",
                              detail={"removed_categories": removed})
        return self.case_state(request_id)

    # ------------------------------------------------------------------ escalation (supervisor path)
    @guarded("escalate")
    def escalate(self, user: User | None, request_id: str, reason: str) -> dict:
        require_role(user, OFFICER)
        case = self._case(request_id)
        if case["status"] not in (st.SUGGESTION, st.MANUAL):
            raise Conflict(f"Only cases awaiting triage can be escalated (now: '{case['status']}').")
        if not (reason or "").strip():
            raise Unprocessable("Say why this request needs the supervisor.")
        self.queues.close(request_id, q.TRIAGE)
        self.queues.add(q.SUPERVISOR, request_id, f"Escalated: {reason.strip()}")
        self._move(request_id, st.ESCALATED, *self._actor(user), "escalated", {"reason": reason.strip()})
        return self.case_state(request_id)

    @guarded("resolve_escalation")
    def resolve_escalation(self, user: User | None, request_id: str, note: str) -> dict:
        require_role(user, SUPERVISOR)
        case = self._case(request_id)
        if case["status"] != st.ESCALATED:
            raise Conflict(f"This case is not escalated (now: '{case['status']}').")
        if not (note or "").strip():
            raise Unprocessable("Add a note for the records officer.")
        self.queues.close(request_id, q.SUPERVISOR)
        self.queues.add(q.TRIAGE, request_id, f"Returned by supervisor: {note.strip()}")
        self._move(request_id, st.MANUAL, *self._actor(user), "escalation_resolved", {"note": note.strip()})
        return self.case_state(request_id)

    # ------------------------------------------------------------------ liaison returns records (simulated)
    @guarded("records_returned")
    def records_returned(self, user: User | None, request_id: str, note: str) -> dict:
        require_role(user, LIAISON)
        case = self._case(request_id)
        if user.department_id not in self.queues.departments_notified(request_id):
            raise Forbidden("This request was not routed to your department.")
        if case["status"] != st.AWAITING:
            raise Conflict(f"Records can only be returned while awaiting a department (now: '{case['status']}').")
        if any(r["department_id"] == user.department_id for r in self.store.records_returns(request_id)):
            raise Conflict("Your department has already returned records for this request.")
        self.store.save_records_return(request_id, user.user_id, user.department_id,
                                       (note or "").strip() or "Records provided.")
        self.queues.close(request_id, q.liaison_queue(user.department_id))
        self.audit.append(request_id, "user", user.user_id, "records_returned",
                          detail={"department_id": user.department_id})
        notified = self.queues.departments_notified(request_id)
        returned = {r["department_id"] for r in self.store.records_returns(request_id)}
        if notified <= returned:
            self._move(request_id, st.RETURNED, "system", None, "all_records_returned")
        return self.case_state(request_id)

    # ------------------------------------------------------------------ G4 legal gate
    @guarded("records_review")
    def complete_records_review(self, user: User | None, request_id: str,
                                exempt_categories: list[str] | None = None) -> dict:
        require_role(user, OFFICER)
        case = self._case(request_id)
        if case["status"] != st.RETURNED:
            raise Conflict(f"Records review applies once records are returned (now: '{case['status']}').")
        prev = self.store.latest_decision(request_id)
        flags = list(prev["final_flags"]) if prev else []
        have = {f["category"] for f in flags}
        for cat in exempt_categories or []:
            if cat not in self.catalogs.category_ids:
                raise Unprocessable(f"Unknown exemption category: {cat}.")
            if cat not in have:
                flags.append({"category": cat, "text_span": None, "source": "officer_review"})
                have.add(cat)
        action = "records_review_flags_added" if len(flags) > len(prev["final_flags"]) else "records_review"
        self.store.save_decision(request_id, prev["suggestion_id"], user.user_id, "records_review", action,
                                 prev["final_departments"], flags, {})
        if flags:
            self.queues.add(q.LEGAL, request_id, "Officer-confirmed exemption flags: " +
                            ", ".join(self.catalogs.category_name(f["category"]) for f in flags))
            self._move(request_id, st.LEGAL, *self._actor(user), "sent_to_legal_review",
                       {"flags": [f["category"] for f in flags]})
        else:
            self._move(request_id, st.READY, *self._actor(user), "records_review_complete", {"flags": []})
        return self.case_state(request_id)

    @guarded("legal_review")
    def legal_review(self, user: User | None, request_id: str, outcome: str, note: str) -> dict:
        require_role(user, COUNSEL)
        case = self._case(request_id)
        if case["status"] != st.LEGAL:
            raise Conflict(f"This case is not waiting for legal review (now: '{case['status']}').")
        if outcome not in LEGAL_OUTCOMES:
            raise Unprocessable("Outcome must be one of: " + ", ".join(LEGAL_OUTCOMES) + ".")
        if not (note or "").strip():
            raise Unprocessable("Counsel must record a note with the review.")
        rid = self.store.save_legal_review(request_id, user.user_id, outcome, note.strip())
        self.queues.close(request_id, q.LEGAL)
        self._move(request_id, st.READY, *self._actor(user), "legal_review_recorded",
                   {"review_id": rid, "outcome": outcome})
        return self.case_state(request_id)

    # ------------------------------------------------------------------ G5 release (I6)
    @guarded("release")
    def release(self, user: User | None, request_id: str) -> dict:
        require_role(user, OFFICER)
        case = self._case(request_id)
        if case["status"] != st.READY:
            raise Conflict(f"Only a case that is '{st.READY}' can be released (now: '{case['status']}').")
        flagged = bool(self._final_flags(request_id))
        reviews = self.store.legal_reviews(request_id)
        # Defense in depth: checked again here even though status READY should already imply it.
        if flagged and not reviews:
            raise Conflict("Release blocked: this request has exemption flags and no recorded legal review.")
        rel_id = self.store.save_release(request_id, user.user_id, reviews[-1]["review_id"] if flagged else None)
        self.queues.close(request_id, "")
        self._move(request_id, st.RELEASED, *self._actor(user), "released",
                   {"release_id": rel_id, "legal_review_id": reviews[-1]["review_id"] if flagged else None})
        return self.case_state(request_id)

    # ------------------------------------------------------------------ NFR-10 / R11
    def approve_configuration(self, supervisor: User, counsel: User, description: str,
                              change_type: str = "model_prompt_catalog") -> int:
        require_role(supervisor, SUPERVISOR)
        require_role(counsel, COUNSEL)
        if not description.strip():
            raise Unprocessable("Describe the change being approved.")
        fp = self.triage.fingerprint()
        with self.db.transaction():
            cid = self.store.save_change_entry(change_type, description.strip(), fp,
                                               supervisor.user_id, counsel.user_id)
            self.audit.append(None, "user", supervisor.user_id, "configuration_approved", detail={
                "change_id": cid, "fingerprint": fp, "model_id": self.triage.model_id,
                "counsel_user_id": counsel.user_id, "description": description.strip()})
        return cid

    # ------------------------------------------------------------------ read models (G6 access rules)
    def can_view(self, user: User | None, request_id: str) -> bool:
        if user is None:
            return False
        if user.role in (OFFICER, SUPERVISOR):
            return True
        if user.role == COUNSEL:
            return self.queues.ever_in_queue(request_id, q.LEGAL)
        if user.role == LIAISON:
            return user.department_id in self.queues.departments_notified(request_id)
        return False

    def case_state(self, request_id: str) -> dict:
        """Minimal, role-neutral state returned after an action."""
        s = self._case(request_id)
        return {"request_id": request_id, "status": s["status"], "sampling_marked": bool(s["sampling_marked"])}

    def get_case(self, user: User | None, request_id: str) -> dict:
        require_user(user)
        self._case(request_id)
        if not self.can_view(user, request_id):
            exc = Forbidden("You do not have access to this request.")
            self._log_blocked(user, request_id, "view_case", exc)
            raise exc
        self.audit.append(request_id, "user", user.user_id, "case_viewed", detail={"role": user.role})
        req = self.store.get_request(request_id)
        status = self._case(request_id)
        hours = self.monitor.elapsed_hours(req["received_at"])
        sugg = self.store.latest_suggestion(request_id)
        confident = bool(sugg and sugg["departments"] and sugg["confidence"] != "Low")
        view = {
            "request_id": request_id,
            "received_at": req["received_at"],
            "channel": req["channel"],
            "request_text": req["request_text"],
            "status": status["status"],
            "sampling_marked": bool(status["sampling_marked"]),
            "elapsed_hours": round(hours, 1),
            "attention": self.monitor.level(hours, status["status"]),
            "suggestion": None,
            "decisions": self.store.decisions(request_id),
            "records_returns": self.store.records_returns(request_id),
            "legal_reviews": self.store.legal_reviews(request_id),
            "releases": self.store.releases(request_id),
            "departments_routed": sorted(self.queues.departments_notified(request_id)),
        }
        if sugg:
            view["suggestion"] = {
                "confident": confident,
                "confidence": sugg["confidence"],
                "departments": [dict(d, name=self.catalogs.department_name(d["department_id"]))
                                for d in sugg["departments"]] if confident else [],
                "flags": [dict(f, category_name=self.catalogs.category_name(f["category"]))
                          for f in sugg["flags"]],
                "model_id": sugg["model_id"], "prompt_version": sugg["prompt_version"],
                "department_catalog_version": sugg["department_catalog_version"],
                "category_catalog_version": sugg["category_catalog_version"],
                "suggestion_id": sugg["suggestion_id"],
            }
        if user.role in (OFFICER, SUPERVISOR):
            view["requester"] = self.store.get_requester(request_id)
        if user.role in (OFFICER, SUPERVISOR, COUNSEL):
            view["audit"] = self.audit.events_for(request_id)
        if user.role == LIAISON:  # liaisons see only what they need to find records
            view["decisions"], view["legal_reviews"], view["releases"] = [], [], []
            view["suggestion"] = None
        return view

    def list_cases(self, user: User | None) -> list[dict]:
        require_user(user)
        out = []
        for c in self.store.list_cases():
            if not self.can_view(user, c["request_id"]):
                continue
            hours = self.monitor.elapsed_hours(c["received_at"])
            out.append({
                "request_id": c["request_id"], "status": c["status"], "received_at": c["received_at"],
                "channel": c["channel"], "snippet": c["request_text"][:110],
                "elapsed_hours": round(hours, 1), "attention": self.monitor.level(hours, c["status"]),
                "sampling_marked": bool(c["sampling_marked"]),
            })
        self.audit.append(None, "user", user.user_id, "case_list_viewed", detail={"role": user.role, "count": len(out)})
        return out
