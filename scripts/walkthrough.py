#!/usr/bin/env python3
"""Drive the real web UI through one request from intake to release and save screenshots.

Needs Playwright with a Chromium build (optional; only for regenerating the evidence screenshots):
    pip install playwright && playwright install chromium
    python scripts/walkthrough.py

Uses an in-memory database, synthetic data, the mock AI provider and a simulated clock.
Output: docs/evidence/screenshots/*.png
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

import foia_triage.auth  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

from foia_triage.app import create_app  # noqa: E402
from foia_triage.clock import SimulatedClock  # noqa: E402
from foia_triage.config import Settings  # noqa: E402
from foia_triage.seed import approve_current_configuration, seed_users  # noqa: E402
from foia_triage.services import build_services  # noqa: E402
from foia_triage.triage.providers import DisabledProvider  # noqa: E402
from livesrv import LiveServer  # noqa: E402

OUT = ROOT / "docs" / "evidence" / "screenshots"
PW = "walkthrough-demo"
MAIN_TEXT = "Copy of the internal affairs complaint and investigation file regarding Detective Nguyen."
VAGUE_TEXT = "All records."


def make(provider=None):
    foia_triage.auth.PBKDF2_ITERATIONS = 1000
    s = Settings(demo_password=PW, ai_timeout_s=5)
    svc = build_services(s, provider=provider, clock=SimulatedClock(), db_path=":memory:")
    seed_users(svc)
    approve_current_configuration(svc)
    return svc


def sign_in(browser, base, user):
    ctx = browser.new_context(viewport={"width": 1040, "height": 900})
    page = ctx.new_page()
    page.goto(base + "/login")
    page.fill("input[name=username]", user)
    page.fill("input[name=password]", PW)
    page.click("button.primary")
    page.wait_for_url("**/dashboard")
    return page


def shot(page, name):
    OUT.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(OUT / f"{name}.png"), full_page=True)
    print("saved", name)


def wait_triaged(svc, rid):
    for _ in range(200):
        if svc.store.get_status(rid)["status"] != "Pending triage":
            return
        time.sleep(0.02)
    raise RuntimeError("triage did not finish")


def main() -> None:
    svc = make()
    with LiveServer(create_app(svc, run_monitor_thread=False)) as srv, sync_playwright() as p:
        browser = p.chromium.launch()
        # 1-2 requester submits through the public portal
        ctx = browser.new_context(viewport={"width": 1040, "height": 760})
        page = ctx.new_page()
        page.goto(srv.base + "/submit")
        page.fill("input[name=name]", "Riley Reporter")
        page.fill("input[name=email]", "riley@example.test")
        page.fill("textarea[name=text]", MAIN_TEXT)
        shot(page, "01_portal_submit")
        page.click("button.primary")
        page.wait_for_url("**/submit/done**")
        rid = page.inner_text("strong.mono")
        shot(page, "02_portal_receipt")
        wait_triaged(svc, rid)

        # a vague request for the exception path
        page.goto(srv.base + "/submit")
        page.fill("textarea[name=text]", VAGUE_TEXT)
        page.click("button.primary")
        page.wait_for_url("**/submit/done**")
        vague = page.inner_text("strong.mono")
        wait_triaged(svc, vague)

        # 3-6 officer triage with a correction
        off = sign_in(browser, srv.base, "officer1")
        shot(off, "03_officer_dashboard")
        off.goto(f"{srv.base}/cases/{rid}")
        shot(off, "04_officer_sees_ai_candidate")
        # the officer disagrees: adds HR and confirms the Personnel flag the AI missed
        off.check("input[name=departments][value=HR]")
        off.check("input[name=flag_PERSONNEL]")
        shot(off, "05_officer_corrects_suggestion")
        off.click("button[name=action][value=modified]")
        off.wait_for_load_state()
        shot(off, "06_awaiting_department")

        # 7 liaison returns records (simulated), both departments
        for dept in ("POLICE", "HR"):
            lia = sign_in(browser, srv.base, f"liaison_{dept.lower()}")
            lia.goto(f"{srv.base}/cases/{rid}")
            if dept == "POLICE":
                shot(lia, "07_liaison_view")
            lia.fill("input[name=note]", "Records provided (synthetic).")
            lia.click("button.primary")
            lia.wait_for_load_state()

        # 8 officer reviews returned records, 9 counsel reviews, 10 release
        off.goto(f"{srv.base}/cases/{rid}")
        shot(off, "08_officer_records_review")
        off.click("button.primary:has-text('Finish records review')")
        off.wait_for_load_state()
        counsel = sign_in(browser, srv.base, "counsel1")
        counsel.goto(f"{srv.base}/cases/{rid}")
        counsel.select_option("select[name=outcome]", "release_with_redactions")
        counsel.fill("input[name=note]", "Redact third-party names; personnel details need statutory check.")
        shot(counsel, "09_counsel_legal_review")
        counsel.click("button.primary:has-text('Record legal review')")
        counsel.wait_for_load_state()
        off.goto(f"{srv.base}/cases/{rid}")
        shot(off, "10_officer_release")
        off.click("button.primary:has-text('Release records')")
        off.wait_for_load_state()
        shot(off, "11_released_with_history")
        lines = [f"{'id':>3}  {'actor':<28} {'event':<26} before -> after"]
        for e in svc.audit.events_for(rid):
            if e["event_type"] in ("case_viewed", "case_list_viewed"):
                continue
            actor = e["actor_type"] if not e["actor_id"] else svc.auth.get_user(e["actor_id"]).username
            lines.append(f"{e['event_id']:>3}  {actor:<28} {e['event_type']:<26} {e['before_state'] or '-'} -> {e['after_state'] or '-'}")
        ok, _ = svc.audit.verify_chain()
        lines.append(f"hash chain verified: {ok}")
        (ROOT / "docs" / "evidence" / "walkthrough_audit.txt").write_text("\n".join(lines) + "\n")

        # 12 exception: vague request needs manual triage
        off.goto(f"{srv.base}/cases/{vague}")
        shot(off, "12_exception_no_confident_suggestion")

        # 13 supervisor view with an aging case and audit verification
        svc.clock.advance(hours=80)
        sup = sign_in(browser, srv.base, "supervisor1")
        shot(sup, "13_supervisor_dashboard")
        browser.close()

    # 14 exception: AI provider unavailable
    svc2 = make(DisabledProvider())
    with LiveServer(create_app(svc2, run_monitor_thread=False)) as srv2, sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1040, "height": 760})
        page = ctx.new_page()
        page.goto(srv2.base + "/submit")
        page.fill("textarea[name=text]", "Please send me the 2025 budget for Parks and Recreation.")
        page.click("button.primary")
        page.wait_for_url("**/submit/done**")
        rid2 = page.inner_text("strong.mono")
        wait_triaged(svc2, rid2)
        off = sign_in(browser, srv2.base, "officer1")
        off.goto(f"{srv2.base}/cases/{rid2}")
        shot(off, "14_exception_ai_unavailable")
        browser.close()


if __name__ == "__main__":
    main()
