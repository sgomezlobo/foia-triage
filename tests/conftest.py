import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))  # lets tests import helper modules by name

import foia_triage.auth
foia_triage.auth.PBKDF2_ITERATIONS = 1_000  # fast hashing for tests only; production default is 200,000

from foia_triage.clock import SimulatedClock
from foia_triage.config import Settings
from foia_triage.seed import approve_current_configuration, seed_users
from foia_triage.services import build_services
from foia_triage.triage.providers import MockProvider

FLAGGED = ("Please provide the complete police report, witness statements, and body camera footage "
           "for the open investigation into the Dunes Avenue burglary.")
CLEAN = "Please send me the annual budget and expense reports for the Parks department for 2025."
VAGUE = "All records."


def make_services(provider=None, settings=None, approve=True, clock=None):
    settings = settings or Settings(demo_password="test-pw", intake_key="test-key", ai_timeout_s=5)
    svc = build_services(settings, provider=provider or MockProvider(),
                         clock=clock or SimulatedClock(), db_path=":memory:")
    seed_users(svc)
    if approve:
        approve_current_configuration(svc)
    return svc


class Env:
    """Convenience wrapper: services + the seeded users by short name."""

    def __init__(self, svc):
        self.svc = svc
        self.o = svc.orchestrator
        a = svc.auth
        self.officer = a.get_by_username("officer1")
        self.officer2 = a.get_by_username("officer2")
        self.counsel = a.get_by_username("counsel1")
        self.supervisor = a.get_by_username("supervisor1")
        self.staff = a.get_by_username("staff1")
        self.liaison = lambda dept: a.get_by_username(f"liaison_{dept.lower()}")

    def new_case(self, text=FLAGGED, channel="portal", triage=True, requester=None):
        out = self.o.submit_request(channel, text, requester or {"name": "Pat Requester", "email": "pat@example.test"},
                                    user=self.staff if channel == "in_person" else None,
                                    intake_key="test-key" if channel == "email" else None)
        if triage:
            self.o.run_triage(out["request_id"])
        return out["request_id"]

    def events(self, rid, kind=None):
        ev = self.svc.audit.events_for(rid)
        return [e for e in ev if kind is None or e["event_type"] == kind]

    def status(self, rid):
        return self.svc.store.get_status(rid)["status"]

    def walk_to_ready(self, rid, depts=None):
        """Drive a case: accept, return records from every routed dept, finish review."""
        self.o.submit_decision(self.officer, rid, "accepted") if depts is None else \
            self.o.submit_decision(self.officer, rid, "modified", depts, [])
        for d in sorted(self.svc.queues.departments_notified(rid)):
            self.o.records_returned(self.liaison(d), rid, "ok")
        return self.o.complete_records_review(self.officer, rid)


@pytest.fixture
def env():
    return Env(make_services())
