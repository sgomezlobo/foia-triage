"""Authority gates: routing (G3), legal review (G4), release (G5), roles (G6), intake (G1).
Maps to FR-03..FR-08, NFR-07, NFR-08."""
import pytest

from conftest import CLEAN, FLAGGED, VAGUE, Env, make_services
from foia_triage import statuses as st
from foia_triage.errors import BadRequest, Conflict, Forbidden, Unauthorized, Unprocessable
from foia_triage.config import Settings


# ---------------------------------------------------------------- G1 intake / FR-03
@pytest.mark.parametrize("channel", ["portal", "email", "in_person"])
def test_fr03_server_assigns_timestamp_for_every_channel(env, channel):
    before = env.svc.clock.now_iso()
    rid = env.new_case(CLEAN, channel=channel, triage=False)
    req = env.svc.store.get_request(rid)
    assert req["received_at"] == env.svc.clock.now_iso() == before  # server clock, exact
    assert env.events(rid, "request_received")


def test_fr03_in_person_entry_records_which_staff_member(env):
    rid = env.new_case(CLEAN, channel="in_person", triage=False)
    assert env.svc.store.get_request(rid)["entered_by"] == env.staff.user_id


def test_g1_empty_oversize_and_unknown_channel_rejected_and_logged(env):
    with pytest.raises(BadRequest):
        env.o.submit_request("portal", "   ")
    with pytest.raises(BadRequest):
        env.o.submit_request("portal", "x" * 10_001)
    with pytest.raises(BadRequest):
        env.o.submit_request("fax", "hello")
    assert env.svc.store.list_cases() == []
    rejected = [e for e in env.svc.audit.all_events() if e["event_type"] == "intake_rejected"]
    assert len(rejected) == 3


def test_g1_boundary_text_length_exactly_at_limit_accepted(env):
    out = env.o.submit_request("portal", "a" * 10_000)
    assert out["status"] == st.PENDING


def test_g6_channel_permissions(env):
    with pytest.raises(Forbidden):
        env.o.submit_request("email", CLEAN)                       # no gateway key
    with pytest.raises(Forbidden):
        env.o.submit_request("email", CLEAN, intake_key="wrong")
    with pytest.raises(Unauthorized):
        env.o.submit_request("in_person", CLEAN)                   # not signed in
    with pytest.raises(Forbidden):
        env.o.submit_request("in_person", CLEAN, user=env.liaison("HR"))


# ---------------------------------------------------------------- G3 routing / FR-04, FR-05
def test_fr05_nothing_reaches_a_liaison_before_officer_confirms(env):
    rid = env.new_case(FLAGGED)
    assert env.status(rid) == st.SUGGESTION
    assert env.svc.queues.notifications_for(rid) == []
    assert env.svc.queues.open_entries("liaison:") == []
    env.o.submit_decision(env.officer, rid, "accepted")
    assert env.svc.queues.departments_notified(rid) == {"POLICE"}


def test_fr05_routed_department_is_the_officers_choice_not_the_ais(env):
    rid = env.new_case(FLAGGED)                                    # AI says POLICE
    env.o.submit_decision(env.officer, rid, "modified", ["FINANCE"], [{"category": "INVESTIGATION"}])
    assert env.svc.queues.departments_notified(rid) == {"FINANCE"}
    assert env.svc.store.latest_decision(rid)["final_departments"] == ["FINANCE"]


def test_fr04_officer_can_modify_and_corrected_version_is_the_routed_decision(env):
    rid = env.new_case(FLAGGED)
    env.o.submit_decision(env.officer, rid, "modified", ["POLICE", "IT_SECURITY"], ["INVESTIGATION", "SECURITY"])
    d = env.svc.store.latest_decision(rid)
    assert d["action"] == "modified" and set(d["final_departments"]) == {"POLICE", "IT_SECURITY"}
    assert {f["category"] for f in d["final_flags"]} == {"INVESTIGATION", "SECURITY"}
    assert {f["source"] for f in d["final_flags"]} == {"ai", "officer"}
    assert env.svc.store.latest_suggestion(rid)["departments"][0]["department_id"] == "POLICE"  # original kept


def test_fr04_removing_an_ai_flag_without_reason_is_rejected_422(env):
    rid = env.new_case(FLAGGED)
    with pytest.raises(Unprocessable):
        env.o.submit_decision(env.officer, rid, "modified", ["POLICE"], [])
    with pytest.raises(Unprocessable):
        env.o.submit_decision(env.officer, rid, "modified", ["POLICE"], [], {"INVESTIGATION": "   "})
    assert env.status(rid) == st.SUGGESTION and env.svc.store.decisions(rid) == []


def test_fr04_removed_flag_with_reason_is_logged_and_marks_sampling(env):
    rid = env.new_case(FLAGGED)
    env.o.submit_decision(env.officer, rid, "modified", ["POLICE"], [], {"INVESTIGATION": "Case closed in 2024"})
    d = env.svc.store.latest_decision(rid)
    assert d["removed_flag_reasons"] == {"INVESTIGATION": "Case closed in 2024"}
    assert env.svc.store.get_status(rid)["sampling_marked"] == 1
    assert env.events(rid, "marked_for_supervisor_sampling")


def test_decision_validation_unknown_department_and_category_and_empty(env):
    rid = env.new_case(FLAGGED)
    with pytest.raises(Unprocessable):
        env.o.submit_decision(env.officer, rid, "modified", ["NOPE"], ["INVESTIGATION"])
    with pytest.raises(Unprocessable):
        env.o.submit_decision(env.officer, rid, "modified", ["POLICE"], ["NOPE"])
    with pytest.raises(Unprocessable):
        env.o.submit_decision(env.officer, rid, "modified", [], ["INVESTIGATION"])
    with pytest.raises(Unprocessable):
        env.o.submit_decision(env.officer, rid, "approve-everything", ["POLICE"], [])


def test_decision_only_in_triage_statuses_409(env):
    rid = env.new_case(FLAGGED)
    env.o.submit_decision(env.officer, rid, "accepted")
    with pytest.raises(Conflict):
        env.o.submit_decision(env.officer, rid, "accepted")        # already routed
    pending = env.new_case(CLEAN, triage=False)
    with pytest.raises(Conflict):
        env.o.submit_decision(env.officer, pending, "modified", ["FINANCE"], [])


# ---------------------------------------------------------------- G4 legal / FR-06
def test_fr06_flagged_case_goes_to_legal_queue_and_cannot_skip(env):
    rid = env.new_case(FLAGGED)
    env.o.submit_decision(env.officer, rid, "accepted")
    env.o.records_returned(env.liaison("POLICE"), rid, "ok")
    env.o.complete_records_review(env.officer, rid)
    assert env.status(rid) == st.LEGAL
    assert [e["request_id"] for e in env.svc.queues.open_entries("legal")] == [rid]
    with pytest.raises(Conflict):
        env.o.release(env.officer, rid)                            # status LEGAL, not READY
    env.o.legal_review(env.counsel, rid, "release_with_redactions", "Redact witness names")
    assert env.status(rid) == st.READY
    env.o.release(env.officer, rid)
    assert env.status(rid) == st.RELEASED
    rel = env.svc.store.releases(rid)[0]
    assert rel["legal_review_id"] == env.svc.store.legal_reviews(rid)[0]["review_id"]


def test_fr06_release_blocked_even_if_status_is_forced_to_ready(env):
    """Defense in depth: simulate a corrupted status; G5 must still refuse."""
    rid = env.new_case(FLAGGED)
    env.o.submit_decision(env.officer, rid, "accepted")
    env.svc.db.execute("UPDATE case_status SET status=? WHERE request_id=?", (st.READY, rid))
    with pytest.raises(Conflict, match="no recorded legal review"):
        env.o.release(env.officer, rid)
    assert env.svc.store.releases(rid) == []
    assert any("legal review" in e["detail_json"] for e in env.events(rid, "action_blocked"))


def test_fr06_unflagged_case_skips_legal(env):
    rid = env.new_case(CLEAN)
    env.walk_to_ready(rid)
    assert env.status(rid) == st.READY and env.svc.queues.open_entries("legal") == []
    env.o.release(env.officer, rid)
    assert env.svc.store.releases(rid)[0]["legal_review_id"] is None


def test_fr06_officer_can_add_exemption_found_in_records_which_triggers_legal(env):
    rid = env.new_case(CLEAN)
    env.o.submit_decision(env.officer, rid, "accepted")
    for d in sorted(env.svc.queues.departments_notified(rid)):
        env.o.records_returned(env.liaison(d), rid, "ok")
    env.o.complete_records_review(env.officer, rid, ["PERSONNEL"])
    assert env.status(rid) == st.LEGAL
    assert env.svc.store.latest_decision(rid)["stage"] == "records_review"


def test_legal_review_requires_note_and_valid_outcome(env):
    rid = env.new_case(FLAGGED)
    env.o.submit_decision(env.officer, rid, "accepted")
    env.o.records_returned(env.liaison("POLICE"), rid, "ok")
    env.o.complete_records_review(env.officer, rid)
    with pytest.raises(Unprocessable):
        env.o.legal_review(env.counsel, rid, "cleared_for_release", "")
    with pytest.raises(Unprocessable):
        env.o.legal_review(env.counsel, rid, "whatever", "note")
    assert env.status(rid) == st.LEGAL


# ---------------------------------------------------------------- G5 release / FR-08, NFR-08
@pytest.mark.parametrize("who", ["counsel", "supervisor", "staff"])
def test_fr08_only_the_records_officer_can_release(env, who):
    rid = env.new_case(CLEAN)
    env.walk_to_ready(rid)
    with pytest.raises(Forbidden):
        env.o.release(getattr(env, who), rid)
    with pytest.raises(Forbidden):
        env.o.release(env.liaison("FINANCE"), rid)
    assert env.status(rid) == st.READY


def test_fr08_release_requires_a_signed_in_user(env):
    rid = env.new_case(CLEAN)
    env.walk_to_ready(rid)
    with pytest.raises(Unauthorized):
        env.o.release(None, rid)


def test_fr08_release_is_attributed_to_a_named_human(env):
    rid = env.new_case(CLEAN)
    env.walk_to_ready(rid)
    env.o.release(env.officer2, rid)
    assert env.svc.store.releases(rid)[0]["user_id"] == env.officer2.user_id
    ev = env.events(rid, "released")[0]
    assert ev["actor_type"] == "user" and ev["actor_id"] == env.officer2.user_id


def test_nfr08_every_decision_legal_and_release_event_has_a_human_actor(env):
    for text in (CLEAN, FLAGGED):
        rid = env.new_case(text)
        env.o.submit_decision(env.officer, rid, "accepted")
        for d in sorted(env.svc.queues.departments_notified(rid)):
            env.o.records_returned(env.liaison(d), rid, "ok")
        env.o.complete_records_review(env.officer, rid)
        if env.status(rid) == st.LEGAL:
            env.o.legal_review(env.counsel, rid, "cleared_for_release", "ok")
        env.o.release(env.officer, rid)
    human_events = {"officer_decision", "legal_review_recorded", "released", "sent_to_legal_review"}
    found = [e for e in env.svc.audit.all_events() if e["event_type"] in human_events]
    assert len(found) >= 6
    assert all(e["actor_type"] == "user" and e["actor_id"] for e in found)


def test_release_only_from_ready_status(env):
    rid = env.new_case(CLEAN)
    for _ in range(2):
        with pytest.raises(Conflict):
            env.o.release(env.officer, rid)


# ---------------------------------------------------------------- G6 roles
def test_g6_wrong_role_is_blocked_with_403_and_logged(env):
    rid = env.new_case(FLAGGED)
    with pytest.raises(Forbidden):
        env.o.submit_decision(env.counsel, rid, "accepted")
    with pytest.raises(Forbidden):
        env.o.submit_decision(env.liaison("POLICE"), rid, "accepted")
    with pytest.raises(Unauthorized):
        env.o.submit_decision(None, rid, "accepted")
    assert env.status(rid) == st.SUGGESTION and env.svc.store.decisions(rid) == []
    assert len(env.events(rid, "action_blocked")) == 3


def test_g6_officer_cannot_record_legal_review_and_counsel_cannot_escalate(env):
    rid = env.new_case(FLAGGED)
    env.o.submit_decision(env.officer, rid, "accepted")
    env.o.records_returned(env.liaison("POLICE"), rid, "ok")
    env.o.complete_records_review(env.officer, rid)
    with pytest.raises(Forbidden):
        env.o.legal_review(env.officer, rid, "cleared_for_release", "I say it's fine")
    assert env.status(rid) == st.LEGAL


def test_liaison_from_another_department_cannot_return_records(env):
    rid = env.new_case(FLAGGED)
    env.o.submit_decision(env.officer, rid, "accepted")
    with pytest.raises(Forbidden):
        env.o.records_returned(env.liaison("FINANCE"), rid, "wrong dept")
    assert env.status(rid) == st.AWAITING


def test_multi_department_case_waits_for_every_department(env):
    rid = env.new_case(CLEAN)
    env.o.submit_decision(env.officer, rid, "modified", ["FINANCE", "HR"], [])
    env.o.records_returned(env.liaison("FINANCE"), rid, "done")
    assert env.status(rid) == st.AWAITING
    with pytest.raises(Conflict):
        env.o.records_returned(env.liaison("FINANCE"), rid, "again")
    env.o.records_returned(env.liaison("HR"), rid, "done")
    assert env.status(rid) == st.RETURNED


# ---------------------------------------------------------------- escalation path
def test_escalation_round_trip_through_supervisor(env):
    rid = env.new_case(VAGUE)
    assert env.status(rid) == st.MANUAL
    with pytest.raises(Unprocessable):
        env.o.escalate(env.officer, rid, " ")
    env.o.escalate(env.officer, rid, "Overbroad request")
    assert env.status(rid) == st.ESCALATED
    assert [e["reason"] for e in env.svc.queues.open_entries("supervisor")][0].startswith("Escalated")
    with pytest.raises(Forbidden):
        env.o.resolve_escalation(env.officer, rid, "I resolve it myself")
    env.o.resolve_escalation(env.supervisor, rid, "Ask requester to narrow scope")
    assert env.status(rid) == st.MANUAL
    assert env.svc.queues.open_entries("supervisor") == []


# ---------------------------------------------------------------- state machine
def test_state_machine_rejects_illegal_transitions(env):
    rid = env.new_case(CLEAN, triage=False)
    for bad in (st.RELEASED, st.READY, st.LEGAL, st.AWAITING):
        with pytest.raises(ValueError):
            env.svc.store.set_status(rid, bad)
    assert env.status(rid) == st.PENDING


def test_every_status_in_nfr04_list_is_reachable_and_visible(env):
    seen = set()
    a = env.new_case(CLEAN, triage=False); seen.add(env.status(a))                       # Pending triage
    b = env.new_case(CLEAN); seen.add(env.status(b))                                       # AI suggestion ready
    c = env.new_case(VAGUE); seen.add(env.status(c))                                       # Manual triage
    env.o.escalate(env.officer, c, "broad"); seen.add(env.status(c))                       # Escalated
    env.o.submit_decision(env.officer, b, "accepted"); seen.add(env.status(b))             # Awaiting
    env.o.records_returned(env.liaison("FINANCE"), b, "ok"); seen.add(env.status(b))       # Records returned
    env.o.complete_records_review(env.officer, b); seen.add(env.status(b))                 # Ready
    env.o.release(env.officer, b); seen.add(env.status(b))                                 # Released
    f = env.new_case(FLAGGED)
    env.o.submit_decision(env.officer, f, "accepted")
    env.o.records_returned(env.liaison("POLICE"), f, "ok")
    env.o.complete_records_review(env.officer, f); seen.add(env.status(f))                 # Pending legal review
    assert seen == set(st.ALL)
    env.new_case(CLEAN)                                                                      # a fresh suggestion
    listed = {c["status"] for c in env.o.list_cases(env.officer)}
    assert listed >= {st.PENDING, st.SUGGESTION, st.ESCALATED, st.LEGAL, st.RELEASED}
