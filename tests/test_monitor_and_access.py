"""Clock monitor (FR-09) and role-based access (NFR-02, G6)."""
import pytest

from conftest import CLEAN, FLAGGED, Env, make_services
from foia_triage import statuses as st
from foia_triage.errors import Forbidden, NotFound, Unauthorized


# ---------------------------------------------------------------- FR-09
def test_fr09_attention_and_overdue_are_highlighted_by_age_with_a_simulated_clock(env):
    fresh = env.new_case(CLEAN)
    env.svc.clock.advance(hours=80)
    mid = env.new_case(CLEAN)                       # received at +80h
    env.svc.clock.advance(hours=60)                 # fresh is now 140h old, mid is 60h old
    rows = {c["request_id"]: c for c in env.o.list_cases(env.officer)}
    assert rows[fresh]["attention"] == "overdue" and rows[mid]["attention"] == "ok"
    env.svc.clock.advance(hours=20)                 # mid is 80h
    rows = {c["request_id"]: c for c in env.o.list_cases(env.officer)}
    assert rows[mid]["attention"] == "attention"
    assert rows[fresh]["elapsed_hours"] == 160.0


def test_fr09_monitor_raises_supervisor_queue_entries_without_changing_status(env):
    rid = env.new_case(FLAGGED)
    before = env.svc.store.get_status(rid)["status"]
    env.svc.clock.advance(hours=73)
    assert env.svc.monitor.run() == 1
    assert env.svc.store.get_status(rid)["status"] == before                 # R10: never changes status
    entries = env.svc.queues.open_entries("supervisor")
    assert [e["request_id"] for e in entries] == [rid] and entries[0]["reason"].startswith("Attention")
    assert env.svc.monitor.run() == 0                                          # idempotent
    env.svc.clock.advance(hours=50)
    assert env.svc.monitor.run() == 1                                          # now overdue, one more alert
    assert [a["level"] for a in env.svc.monitor.alerts()] == ["attention", "overdue"]
    assert env.events(rid, "overdue_alert")


def test_fr09_released_cases_are_not_flagged_and_supervisor_sees_alerts(env):
    rid = env.new_case(CLEAN)
    env.walk_to_ready(rid)
    env.o.release(env.officer, rid)
    env.svc.clock.advance(days=30)
    assert env.svc.monitor.run() == 0
    assert env.o.list_cases(env.supervisor)[0]["attention"] == "ok"


def test_fr09_elapsed_time_is_visible_on_the_case_view(env):
    rid = env.new_case(CLEAN)
    env.svc.clock.advance(hours=5, minutes=30)
    v = env.o.get_case(env.officer, rid)
    assert v["elapsed_hours"] == 5.5 and v["attention"] == "ok"


# ---------------------------------------------------------------- NFR-02 / G6 access
def routed_case(env):
    rid = env.new_case(FLAGGED)
    env.o.submit_decision(env.officer, rid, "accepted")
    return rid


def test_unauthenticated_users_cannot_read_anything(env):
    rid = env.new_case(CLEAN)
    with pytest.raises(Unauthorized):
        env.o.get_case(None, rid)
    with pytest.raises(Unauthorized):
        env.o.list_cases(None)


def test_intake_staff_cannot_read_cases(env):
    rid = env.new_case(CLEAN)
    with pytest.raises(Forbidden):
        env.o.get_case(env.staff, rid)
    assert env.o.list_cases(env.staff) == []


def test_liaison_sees_only_cases_routed_to_their_department_and_no_ai_or_decisions(env):
    rid = routed_case(env)
    other = env.new_case(CLEAN)
    assert [c["request_id"] for c in env.o.list_cases(env.liaison("POLICE"))] == [rid]
    assert env.o.list_cases(env.liaison("HR")) == []
    with pytest.raises(Forbidden):
        env.o.get_case(env.liaison("POLICE"), other)
    with pytest.raises(Forbidden):
        env.o.get_case(env.liaison("HR"), rid)
    v = env.o.get_case(env.liaison("POLICE"), rid)
    assert v["suggestion"] is None and v["decisions"] == [] and "requester" not in v and "audit" not in v


def test_counsel_sees_only_cases_that_reached_the_legal_queue(env):
    rid = routed_case(env)
    with pytest.raises(Forbidden):
        env.o.get_case(env.counsel, rid)                       # not in legal yet
    env.o.records_returned(env.liaison("POLICE"), rid, "ok")
    env.o.complete_records_review(env.officer, rid)
    v = env.o.get_case(env.counsel, rid)
    assert "requester" not in v and "audit" in v                # counsel never sees requester identity
    assert [c["request_id"] for c in env.o.list_cases(env.counsel)] == [rid]


def test_officer_and_supervisor_see_requester_details(env):
    rid = env.new_case(CLEAN, requester={"name": "Pat", "email": "pat@example.test"})
    assert env.o.get_case(env.officer, rid)["requester"]["name"] == "Pat"
    assert env.o.get_case(env.supervisor, rid)["requester"]["email"] == "pat@example.test"


def test_nfr02_access_is_logged_with_user_identity_and_timestamp(env):
    rid = env.new_case(CLEAN)
    env.o.get_case(env.officer, rid)
    with pytest.raises(Forbidden):
        env.o.get_case(env.liaison("HR"), rid)
    viewed = env.events(rid, "case_viewed")
    assert viewed[0]["actor_id"] == env.officer.user_id and viewed[0]["timestamp"]
    blocked = env.events(rid, "action_blocked")
    assert blocked[0]["actor_id"] == env.liaison("HR").user_id


def test_unknown_request_is_404_not_a_leak(env):
    with pytest.raises(NotFound):
        env.o.get_case(env.officer, "REQ-999999")


def test_passwords_are_salted_hashes_and_wrong_password_fails(env):
    row = env.svc.db.one("SELECT password_hash, salt FROM users WHERE username='officer1'")
    assert "test-pw" not in row["password_hash"] and len(row["salt"]) == 32
    assert env.svc.auth.authenticate("officer1", "test-pw")
    assert env.svc.auth.authenticate("officer1", "nope") is None
    assert env.svc.auth.authenticate("ghost", "test-pw") is None
    a = env.svc.db.one("SELECT salt FROM users WHERE username='officer2'")["salt"]
    assert a != row["salt"]


def test_sessions_expire_and_can_be_ended(env):
    tok = env.svc.auth.create_session(env.officer)
    assert env.svc.auth.user_from_token(tok).username == "officer1"
    env.svc.clock.advance(hours=9)
    assert env.svc.auth.user_from_token(tok) is None
    tok2 = env.svc.auth.create_session(env.officer)
    env.svc.auth.end_session(tok2)
    assert env.svc.auth.user_from_token(tok2) is None
