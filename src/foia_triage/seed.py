"""Create demo users, sign off the current AI configuration, and optionally load demo cases.

    python -m foia_triage.seed                # users + configuration sign-off
    python -m foia_triage.seed --demo-cases   # also load ~10 synthetic requests and triage them

Demo users all share FOIA_DEMO_PASSWORD (see .env.example). DEMO ONLY: never use these accounts
or that password anywhere real.
"""
from __future__ import annotations

import argparse
import json

from .auth import COUNSEL, LIAISON, OFFICER, STAFF, SUPERVISOR
from .config import ROOT
from .services import Services, build_services

DEMO_USERS = [
    ("staff1", "Sam Intake", STAFF, None),
    ("officer1", "Olivia Officer", OFFICER, None),
    ("officer2", "Omar Officer", OFFICER, None),
    ("counsel1", "Carla Counsel", COUNSEL, None),
    ("supervisor1", "Sunil Supervisor", SUPERVISOR, None),
]


def seed_users(svc: Services) -> None:
    pw = svc.settings.demo_password
    for username, name, role, dept in DEMO_USERS:
        if not svc.auth.get_by_username(username):
            svc.auth.create_user(username, name, role, pw, dept)
    for dept_id, dept in svc.catalogs.departments.items():
        username = f"liaison_{dept_id.lower()}"
        if not svc.auth.get_by_username(username):
            svc.auth.create_user(username, f"{dept['name']} liaison", LIAISON, pw, dept_id)


def approve_current_configuration(svc: Services) -> None:
    if svc.orchestrator.config_approved():
        return
    sup = svc.auth.get_by_username("supervisor1")
    counsel = svc.auth.get_by_username("counsel1")
    svc.orchestrator.approve_configuration(
        sup, counsel, f"Baseline sign-off: model {svc.triage.model_id}, catalogs "
                      f"{svc.catalogs.department_version} / {svc.catalogs.category_version}")


def load_demo_cases(svc: Services, n: int = 10) -> list[str]:
    ids = []
    path = ROOT / "data" / "labeled_requests.jsonl"
    wanted = ["R031", "R001", "R004", "R033", "R066", "R037", "R010", "R039", "R013", "R087"]
    rows = {json.loads(l)["id"]: json.loads(l) for l in path.read_text().splitlines() if l.strip()}
    for rid in wanted[:n]:
        out = svc.orchestrator.submit_request(
            "portal", rows[rid]["text"], {"name": f"Demo Requester {rid}", "email": f"{rid.lower()}@example.test"})
        svc.orchestrator.run_triage(out["request_id"])
        ids.append(out["request_id"])
    return ids


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--demo-cases", action="store_true")
    args = ap.parse_args()
    svc = build_services()
    seed_users(svc)
    approve_current_configuration(svc)
    print("Demo users ready (password from FOIA_DEMO_PASSWORD).")
    if args.demo_cases:
        print("Loaded demo cases:", ", ".join(load_demo_cases(svc)))


if __name__ == "__main__":
    main()
