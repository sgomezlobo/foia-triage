"""Audit trail and immutability. Maps to FR-07, NFR-13, and the 'blocked actions are logged' rule."""
import json
import sqlite3

import pytest

from conftest import CLEAN, FLAGGED, Env, make_services
from foia_triage import statuses as st
from foia_triage.errors import Conflict


def test_nfr13_updating_or_deleting_an_audit_event_fails_and_the_attempt_is_logged(env):
    rid = env.new_case(CLEAN, triage=False)
    first = env.events(rid)[0]["event_id"]
    with pytest.raises(sqlite3.IntegrityError, match="audit_append_only"):
        env.svc.db.execute("UPDATE audit_events SET event_type='nothing happened' WHERE event_id=?", (first,))
    with pytest.raises(sqlite3.IntegrityError, match="audit_append_only"):
        env.svc.db.execute("DELETE FROM audit_events WHERE event_id=?", (first,))
    with pytest.raises(sqlite3.IntegrityError):
        env.svc.db.execute("DELETE FROM audit_events")
    tamper = [e for e in env.svc.audit.all_events() if e["event_type"] == "tamper_attempt_blocked"]
    assert len(tamper) == 3
    assert env.events(rid)[0]["event_type"] == "request_received"          # original untouched
    assert env.svc.audit.verify_chain() == (True, None)


@pytest.mark.parametrize("sql", [
    "UPDATE requests SET request_text='changed'",
    "DELETE FROM requests",
    "UPDATE officer_decisions SET action='accepted'",
    "DELETE FROM officer_decisions",
    "UPDATE release_actions SET user_id=1",
    "DELETE FROM release_actions",
    "UPDATE legal_reviews SET outcome='x'",
    "UPDATE ai_suggestions SET confidence='High'",
    "DELETE FROM ai_suggestions",
    "UPDATE change_entries SET description='x'",
])
def test_decision_records_are_immutable(env, sql):
    rid = env.new_case(FLAGGED)
    env.o.submit_decision(env.officer, rid, "accepted")
    env.o.records_returned(env.liaison("POLICE"), rid, "ok")
    env.o.complete_records_review(env.officer, rid)
    env.o.legal_review(env.counsel, rid, "cleared_for_release", "ok")
    env.o.release(env.officer, rid)
    with pytest.raises(sqlite3.IntegrityError, match="immutable_record"):
        env.svc.db.execute(sql)
    assert any(e["event_type"] == "tamper_attempt_blocked" for e in env.svc.audit.all_events())


def test_nfr13_hash_chain_detects_tampering_even_when_triggers_are_bypassed(env):
    rid = env.new_case(CLEAN)
    env.o.submit_decision(env.officer, rid, "accepted")
    assert env.svc.audit.verify_chain() == (True, None)
    # An attacker with file access drops the trigger and edits history.
    env.svc.db.execute("DROP TRIGGER audit_no_update")
    victim = env.events(rid, "officer_decision")[0]["event_id"]
    env.svc.db.execute("UPDATE audit_events SET actor_id=999 WHERE event_id=?", (victim,))
    ok, bad = env.svc.audit.verify_chain()
    assert ok is False and bad == victim


def test_fr07_reviewer_can_reconstruct_what_ai_suggested_and_what_the_human_decided(env):
    rid = env.new_case(FLAGGED)
    env.o.submit_decision(env.officer, rid, "modified", ["POLICE", "HR"], [], {"INVESTIGATION": "Closed case"})
    ai = json.loads(env.events(rid, "ai_suggestion_created")[0]["detail_json"])
    human = json.loads(env.events(rid, "officer_decision")[0]["detail_json"])
    assert ai["departments"][0]["department_id"] == "POLICE" and ai["flags"][0]["category"] == "INVESTIGATION"
    assert ai["status"] == "candidate"
    assert human["action"] == "modified" and human["final_departments"] == ["POLICE", "HR"]
    assert human["final_flags"] == [] and human["removed_flag_reasons"] == {"INVESTIGATION": "Closed case"}
    assert human["suggestion_id"] == ai["suggestion_id"]                      # the link between the two
    actor = env.events(rid, "officer_decision")[0]
    assert (actor["actor_type"], actor["actor_id"]) == ("user", env.officer.user_id)


def test_fr07_corrections_are_new_records_not_edits(env):
    rid = env.new_case(CLEAN)
    env.o.submit_decision(env.officer, rid, "accepted")
    for d in sorted(env.svc.queues.departments_notified(rid)):
        env.o.records_returned(env.liaison(d), rid, "ok")
    env.o.complete_records_review(env.officer, rid, ["MEDICAL"])
    ds = env.svc.store.decisions(rid)
    assert [d["stage"] for d in ds] == ["triage", "records_review"]
    assert ds[0]["final_flags"] == [] and [f["category"] for f in ds[1]["final_flags"]] == ["MEDICAL"]


def test_every_state_change_is_in_the_audit_log_with_before_and_after(env):
    rid = env.new_case(CLEAN)
    env.walk_to_ready(rid)
    env.o.release(env.officer, rid)
    moves = [(e["before_state"], e["after_state"]) for e in env.events(rid) if e["after_state"]]
    assert moves == [(None, st.PENDING), (st.PENDING, st.SUGGESTION), (st.SUGGESTION, st.AWAITING),
                     (st.AWAITING, st.RETURNED), (st.RETURNED, st.READY), (st.READY, st.RELEASED)]


def test_blocked_actions_are_logged_with_reason_and_do_not_change_anything(env):
    rid = env.new_case(CLEAN)
    before = env.svc.store.get_status(rid)
    with pytest.raises(Conflict):
        env.o.release(env.officer, rid)
    ev = env.events(rid, "action_blocked")
    assert len(ev) == 1
    d = json.loads(ev[0]["detail_json"])
    assert d["action"] == "release" and d["http_status"] == 409
    assert (ev[0]["actor_type"], ev[0]["actor_id"]) == ("user", env.officer.user_id)
    assert env.svc.store.get_status(rid) == before


def test_a_failed_action_rolls_back_completely(env):
    rid = env.new_case(FLAGGED)
    n = len(env.events(rid, "officer_decision"))
    with pytest.raises(Exception):
        env.o.submit_decision(env.officer, rid, "modified", ["POLICE"], [])    # 422: reason missing
    assert len(env.events(rid, "officer_decision")) == n == 0
    assert env.svc.store.decisions(rid) == [] and env.svc.queues.notifications_for(rid) == []
