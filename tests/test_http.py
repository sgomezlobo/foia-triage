"""End-to-end over real HTTP: interfaces I1, I3, I4, I6, the workbench pages, and input safety."""
import time

import pytest

from conftest import CLEAN, FLAGGED, make_services
from livesrv import Client, LiveServer
from foia_triage.app import create_app

PW = "test-pw"


@pytest.fixture(scope="module")
def srv():
    svc = make_services()
    with LiveServer(create_app(svc, run_monitor_thread=False)) as s:
        s.svc = svc
        yield s


def login(srv, user):
    c = Client(srv.base)
    st, out = c.json("POST", "/api/login", {"username": user, "password": PW})
    assert st == 200, out
    c.token = out["token"]
    return c


def wait_for(c, rid, not_status="Pending triage", tries=60):
    for _ in range(tries):
        st, v = c.json("GET", f"/api/requests/{rid}")
        if v["status"] != not_status:
            return v
        time.sleep(0.05)
    raise AssertionError("triage never finished")


def submit(srv, text=FLAGGED, **extra):
    st, out = Client(srv.base).json("POST", "/api/requests", {"channel": "portal", "text": text,
                                                              "requester": {"name": "Pat", "email": "p@example.test"}, **extra})
    assert st == 201, out
    return out["request_id"]


def test_i1_creates_case_with_server_timestamp_and_ignores_client_time(srv):
    t0 = time.time()
    st, out = Client(srv.base).json("POST", "/api/requests", {
        "channel": "portal", "text": CLEAN, "received_at": "1999-01-01T00:00:00Z", "status": "Released"})
    assert st == 201 and out["status"] == "Pending triage"
    assert out["received_at"].startswith("20") and not out["received_at"].startswith("1999")
    from foia_triage.clock import parse
    assert abs(parse(out["received_at"]).timestamp() - t0) < 2          # FR-03: within 2 seconds


def test_i1_rejections_return_400_with_a_clear_message(srv):
    c = Client(srv.base)
    st, out = c.json("POST", "/api/requests", {"channel": "portal", "text": "  "})
    assert st == 400 and "empty" in out["message"]
    st, out = c.json("POST", "/api/requests", {"channel": "portal", "text": "x" * 10_001})
    assert st == 400 and "limit" in out["message"]
    st, out = c.json("POST", "/api/requests", {"channel": "email", "text": CLEAN})
    assert st == 403
    st, out = c.json("POST", "/api/requests", {"channel": "email", "text": CLEAN}, {"X-Intake-Key": "test-key"})
    assert st == 201
    st, _ = c.request("POST", "/api/requests", "not json")[:2]
    assert st == 400


def test_triage_runs_in_the_background_and_meets_the_60_second_target(srv):
    t0 = time.time()
    rid = submit(srv)
    o = login(srv, "officer1")
    v = wait_for(o, rid)
    assert v["status"] == "AI suggestion ready" and time.time() - t0 < 60
    assert v["suggestion"]["flags"][0]["category"] == "INVESTIGATION"


def test_full_flagged_flow_over_http_with_expected_error_codes(srv):
    rid = submit(srv)
    o, counsel, lia = login(srv, "officer1"), login(srv, "counsel1"), login(srv, "liaison_police")
    wait_for(o, rid)
    # I3 errors
    assert counsel.json("POST", f"/api/requests/{rid}/decision", {"action": "accepted"})[0] == 403
    assert Client(srv.base).json("POST", f"/api/requests/{rid}/decision", {"action": "accepted"})[0] == 401
    st, out = o.json("POST", f"/api/requests/{rid}/decision",
                     {"action": "modified", "departments": ["POLICE"], "flags": []})
    assert st == 422 and "reason" in out["message"]
    # release too early -> 409 (G5/status)
    assert o.json("POST", f"/api/requests/{rid}/release")[0] == 409
    assert o.json("POST", f"/api/requests/{rid}/decision", {"action": "accepted"})[0] == 200
    assert o.json("POST", f"/api/requests/{rid}/decision", {"action": "accepted"})[0] == 409
    assert lia.json("POST", f"/api/requests/{rid}/records-returned", {"note": "sent"})[0] == 200
    assert counsel.json("POST", f"/api/requests/{rid}/legal-review", {"outcome": "cleared_for_release", "note": "x"})[0] == 409
    assert o.json("POST", f"/api/requests/{rid}/records-review", {})[1]["status"] == "Pending legal review"
    assert o.json("POST", f"/api/requests/{rid}/release")[0] == 409                       # legal review missing
    assert o.json("POST", f"/api/requests/{rid}/legal-review", {"outcome": "cleared_for_release", "note": "x"})[0] == 403
    assert counsel.json("POST", f"/api/requests/{rid}/legal-review", {"outcome": "cleared_for_release", "note": "ok"})[0] == 200
    assert counsel.json("POST", f"/api/requests/{rid}/release")[0] == 403
    st, out = o.json("POST", f"/api/requests/{rid}/release")
    assert st == 200 and out["status"] == "Released"
    st, v = o.json("GET", f"/api/requests/{rid}")
    kinds = [e["event_type"] for e in v["audit"]]
    assert "action_blocked" in kinds and kinds.count("released") == 1


def test_api_access_rules(srv):
    rid = submit(srv, CLEAN)
    assert Client(srv.base).json("GET", f"/api/requests/{rid}")[0] == 401
    assert login(srv, "liaison_hr").json("GET", f"/api/requests/{rid}")[0] == 403
    assert login(srv, "officer1").json("GET", "/api/requests/REQ-999999")[0] == 404
    assert login(srv, "counsel1").json("GET", "/api/audit/verify")[0] == 403
    st, out = login(srv, "supervisor1").json("GET", "/api/audit/verify")
    assert st == 200 and out["ok"] is True
    assert Client(srv.base).json("POST", "/api/login", {"username": "officer1", "password": "bad"})[0] == 401
    assert Client(srv.base).json("GET", "/api/nope")[0] == 404


def test_supervisor_can_trigger_clock_monitor(srv):
    assert login(srv, "officer1").json("POST", "/api/monitor/run")[0] == 403
    st, out = login(srv, "supervisor1").json("POST", "/api/monitor/run")
    assert st == 200 and "alerts_created" in out


# ---------------------------------------------------------------- workbench pages
def web_login(srv, user):
    c = Client(srv.base)
    st, _, headers = c.request("POST", "/login", {"username": user, "password": PW}, form=True)
    assert st == 303 and "foia_session" in headers.get("set-cookie", "")
    assert "HttpOnly" in headers["set-cookie"] and "samesite=lax" in headers["set-cookie"].lower()
    return c


def test_workbench_officer_flow_through_the_html_forms(srv):
    rid = submit(srv)
    o = web_login(srv, "officer1")
    wait_for(login(srv, "officer1"), rid)
    st, body, _ = o.request("GET", "/dashboard")
    assert st == 200 and rid in body and "Needs triage" in body
    st, body, _ = o.request("GET", f"/cases/{rid}")
    assert st == 200
    assert "not a decision" in body and "open investigation" in body and "<mark" in body
    assert "Police Records" in body and "model mock-rules-v1" in body
    assert 'name="departments" value="POLICE"' in body and "checked" in body
    # removing the flag without a reason shows an error and changes nothing
    st, body, _ = o.request("POST", f"/cases/{rid}/decision",
                            {"action": "modified", "departments": ["POLICE"]}, form=True)
    assert st == 422 and "reason is required" in body
    st, _, h = o.request("POST", f"/cases/{rid}/decision",
                         {"action": "accepted", "departments": ["POLICE"], "flag_INVESTIGATION": "on"}, form=True)
    assert st == 303 and h["location"] == f"/cases/{rid}"
    assert "Awaiting department response" in o.request("GET", f"/cases/{rid}")[1]


def test_workbench_role_dashboards_and_denials(srv):
    rid = submit(srv, CLEAN)
    wait_for(login(srv, "officer1"), rid)
    sup = web_login(srv, "supervisor1")
    body = sup.request("GET", "/dashboard")[1]
    assert "verified, no gaps or edits" in body and "All cases" in body
    lia = web_login(srv, "liaison_hr")
    assert lia.request("GET", f"/cases/{rid}")[0] == 403
    assert Client(srv.base).request("GET", "/dashboard")[0] == 303          # redirected to login
    assert Client(srv.base).request("GET", f"/cases/{rid}")[0] == 303
    assert web_login(srv, "counsel1").request("GET", "/dashboard")[0] == 200


def test_public_portal_submission_page(srv):
    c = Client(srv.base)
    assert "Submit a public records request" in c.request("GET", "/submit")[1]
    st, _, h = c.request("POST", "/submit", {"name": "Pat", "email": "p@example.test", "text": CLEAN}, form=True)
    assert st == 303 and h["location"].startswith("/submit/done?id=REQ-")
    st, body, _ = c.request("POST", "/submit", {"name": "Pat", "text": "   "}, form=True)
    assert st == 400 and "empty" in body and 'value="Pat"' in body            # message shown, entries kept
    st, body, _ = c.request("GET", h["location"])
    assert "Your request number" in body


def test_in_person_entry_by_staff_is_attributed(srv):
    s = web_login(srv, "staff1")
    st, _, h = s.request("POST", "/submit", {"channel": "in_person", "text": CLEAN}, form=True)
    assert st == 303
    rid = h["location"].split("id=")[1].split("&")[0]
    row = srv.svc.store.get_request(rid)
    assert row["channel"] == "in_person" and row["entered_by"] is not None
    assert s.request("GET", f"/cases/{rid}")[0] == 403                          # staff cannot read cases


def test_cross_site_form_posts_are_refused(srv):
    c = Client(srv.base)
    st, body, _ = c.request("POST", "/login", {"username": "officer1", "password": PW}, form=True,
                            headers={"Origin": "http://evil.example"})
    assert st == 403 and "Cross-site" in body


def test_html_in_request_text_is_escaped_in_the_workbench(srv):
    rid = submit(srv, "<script>alert(1)</script> invoices for 2025 <img src=x onerror=alert(2)>")
    wait_for(login(srv, "officer1"), rid)
    body = web_login(srv, "officer1").request("GET", f"/cases/{rid}")[1]
    assert "<script>alert(1)</script>" not in body and "&lt;script&gt;" in body
    assert "<img src=x" not in body


def test_ai_unavailable_banner_shows_manual_triage_message():
    from foia_triage.triage.providers import DisabledProvider
    svc = make_services(provider=DisabledProvider())
    with LiveServer(create_app(svc, run_monitor_thread=False)) as s:
        rid = Client(s.base).json("POST", "/api/requests", {"channel": "portal", "text": CLEAN})[1]["request_id"]
        o = Client(s.base)
        o.token = o.json("POST", "/api/login", {"username": "officer1", "password": PW})[1]["token"]
        wait_for(o, rid)
        c = web_login(s, "officer1")
        body = c.request("GET", f"/cases/{rid}")[1]
        assert "No AI suggestion is available" in body and "Manual triage" in body
