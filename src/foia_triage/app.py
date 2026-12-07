"""HTTP layer: JSON API (interfaces I1-I6) and the server-rendered Human Workbench (C6).

C6 only calls the orchestrator (C4). It has no direct path to the store's write methods.
"""
from __future__ import annotations

import html
import json
import logging
import re
import threading
from pathlib import Path
from urllib.parse import quote, urlparse

from jinja2 import Environment, FileSystemLoader, select_autoescape
from markupsafe import Markup
from starlette.applications import Starlette
from starlette.background import BackgroundTask
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from . import statuses as st
from .auth import COUNSEL, LIAISON, OFFICER, ROLE_LABELS, SUPERVISOR, User, require_role, require_user
from .errors import AppError, BadRequest, Forbidden, NotFound, Unauthorized
from .orchestrator import LEGAL_OUTCOMES
from .services import Services, build_services

log = logging.getLogger("foia_triage")
HERE = Path(__file__).parent
COOKIE = "foia_session"

EVENT_TEXT = {
    "request_received": "Request received and logged.",
    "ai_suggestion_created": "AI assistant produced a candidate suggestion (not a decision).",
    "ai_failure": "AI assistant failed or was unavailable; the case needs manual triage.",
    "suggestion_ready": "Suggestion is ready for the records officer.",
    "moved_to_manual_triage": "Moved to manual triage (no confident suggestion).",
    "officer_decision": "Records officer made the routing decision.",
    "liaison_notified": "Department liaison notified.",
    "marked_for_supervisor_sampling": "Marked for supervisor sampling because an AI flag was removed.",
    "escalated": "Escalated to the supervisor.",
    "escalation_resolved": "Supervisor returned the case to the officer.",
    "records_returned": "A department returned records.",
    "all_records_returned": "All routed departments have returned records.",
    "sent_to_legal_review": "Sent to legal counsel for review.",
    "records_review_complete": "Officer finished reviewing records; no exemption flags.",
    "legal_review_recorded": "Legal counsel recorded a review.",
    "released": "Records released by the records officer.",
    "attention_alert": "Open longer than the attention threshold.",
    "overdue_alert": "Open longer than the overdue threshold.",
    "action_blocked": "An action was refused.",
    "case_viewed": "Case opened.",
    "case_list_viewed": "Case list opened.",
}


def create_app(services: Services | None = None, run_monitor_thread: bool = True) -> Starlette:
    svc = services or build_services()
    orch = svc.orchestrator
    env = Environment(loader=FileSystemLoader(str(HERE / "templates")),
                      autoescape=select_autoescape(["html"]))

    # ---------------------------------------------------------------- helpers
    def current_user(request: Request) -> User | None:
        token = request.cookies.get(COOKIE)
        if not token:
            auth = request.headers.get("authorization", "")
            if auth.lower().startswith("bearer "):
                token = auth[7:].strip()
        return svc.auth.user_from_token(token)

    def actor_name(e: dict) -> str:
        if e["actor_type"] == "ai":
            return "AI assistant"
        if e["actor_type"] == "system" or not e["actor_id"]:
            return "System"
        u = svc.auth.get_user(e["actor_id"])
        return f"{u.display_name} ({ROLE_LABELS[u.role]})" if u else "Unknown user"

    def describe(e: dict) -> str:
        base = EVENT_TEXT.get(e["event_type"], e["event_type"].replace("_", " ").capitalize())
        try:
            d = json.loads(e["detail_json"])
        except ValueError:
            d = {}
        if e["event_type"] == "action_blocked":
            base += f" ({d.get('reason', '')})"
        elif e["event_type"] == "officer_decision":
            depts = ", ".join(svc.catalogs.department_name(x) for x in d.get("final_departments", []))
            flags = ", ".join(svc.catalogs.category_name(f["category"]) for f in d.get("final_flags", [])) or "none"
            base += f" Action: {d.get('action')}. Departments: {depts}. Exemption flags confirmed: {flags}."
            if d.get("removed_flag_reasons"):
                base += " AI flag removed with reason: " + "; ".join(
                    f"{svc.catalogs.category_name(c)}: {r}" for c, r in d["removed_flag_reasons"].items())
        elif e["event_type"] == "ai_failure":
            base += f" Reason: {d.get('reason')}."
        elif e["event_type"] == "legal_review_recorded":
            base += f" Outcome: {d.get('outcome', '').replace('_', ' ')}."
        elif e["event_type"] == "liaison_notified":
            base += f" ({svc.catalogs.department_name(d.get('department_id', ''))})"
        return base

    def highlight(text: str, spans: list[dict]) -> Markup:
        """Wrap each AI-flagged phrase in <mark class=cat-X>. Everything else is HTML-escaped."""
        marks: list[tuple[int, int, str]] = []
        for s in spans:
            if not s.get("text_span"):
                continue
            m = re.search(re.escape(s["text_span"]).replace(r"\ ", r"\s+"), text, re.I)
            if m and not any(a < m.end() and m.start() < b for a, b, _ in marks):
                marks.append((m.start(), m.end(), s["category"]))
        marks.sort()
        out, pos = [], 0
        for a, b, cat in marks:
            out.append(html.escape(text[pos:a]))
            out.append(f'<mark class="cat-{html.escape(cat)}" title="{html.escape(svc.catalogs.category_name(cat))}">'
                       f'{html.escape(text[a:b])}</mark>')
            pos = b
        out.append(html.escape(text[pos:]))
        return Markup("".join(out))

    env.globals.update(highlight=highlight, describe=describe, actor_name=actor_name,
                       dept_name=svc.catalogs.department_name, cat_name=svc.catalogs.category_name,
                       departments=list(svc.catalogs.departments.values()),
                       categories=list(svc.catalogs.categories.values()),
                       ROLE_LABELS=ROLE_LABELS, LEGAL_OUTCOMES=LEGAL_OUTCOMES, st=st)

    def render(request: Request, name: str, status_code: int = 200, **ctx) -> HTMLResponse:
        ctx.setdefault("user", current_user(request))
        return HTMLResponse(env.get_template(name).render(**ctx), status_code=status_code)

    def same_origin(request: Request) -> None:
        """Basic CSRF defense for cookie-authenticated form posts."""
        origin = request.headers.get("origin") or request.headers.get("referer")
        if origin and urlparse(origin).netloc != request.headers.get("host"):
            raise Forbidden("Cross-site form submission refused.")

    def api_error(exc: AppError) -> JSONResponse:
        return JSONResponse({"error": exc.code, "message": exc.message}, status_code=exc.status)

    async def body_json(request: Request) -> dict:
        try:
            data = await request.json()
        except ValueError:
            raise BadRequest("Request body must be JSON.") from None
        if not isinstance(data, dict):
            raise BadRequest("Request body must be a JSON object.")
        return data

    def safe_triage(request_id: str) -> None:
        try:
            orch.run_triage(request_id)
        except Exception:  # never let a background failure vanish silently
            log.exception("triage failed unexpectedly for %s", request_id)

    # ---------------------------------------------------------------- JSON API
    async def health(request: Request):
        return JSONResponse({"ok": True, "ai_provider": svc.triage.model_id,
                             "configuration_approved": orch.config_approved()})

    async def api_login(request: Request):
        try:
            data = await body_json(request)
            user = svc.auth.authenticate(str(data.get("username", "")), str(data.get("password", "")))
            if not user:
                raise Unauthorized("Wrong username or password.")
            return JSONResponse({"token": svc.auth.create_session(user), "role": user.role})
        except AppError as exc:
            return api_error(exc)

    async def api_create_request(request: Request):  # I1
        try:
            data = await body_json(request)
            out = orch.submit_request(str(data.get("channel", "portal")), data.get("text"),
                                      data.get("requester"), current_user(request),
                                      request.headers.get("x-intake-key"))
            return JSONResponse(out, status_code=201, background=BackgroundTask(safe_triage, out["request_id"]))
        except AppError as exc:
            return api_error(exc)

    async def api_list(request: Request):
        try:
            return JSONResponse({"cases": orch.list_cases(current_user(request))})
        except AppError as exc:
            return api_error(exc)

    async def api_get(request: Request):
        try:
            return JSONResponse(orch.get_case(current_user(request), request.path_params["rid"]))
        except AppError as exc:
            return api_error(exc)

    async def api_decision(request: Request):  # I3
        try:
            d = await body_json(request)
            return JSONResponse(orch.submit_decision(current_user(request), request.path_params["rid"],
                                                     d.get("action", ""), d.get("departments"),
                                                     d.get("flags"), d.get("reasons")))
        except AppError as exc:
            return api_error(exc)

    async def api_legal(request: Request):  # I4
        try:
            d = await body_json(request)
            return JSONResponse(orch.legal_review(current_user(request), request.path_params["rid"],
                                                  d.get("outcome", ""), d.get("note", "")))
        except AppError as exc:
            return api_error(exc)

    async def api_release(request: Request):  # I6
        try:
            return JSONResponse(orch.release(current_user(request), request.path_params["rid"]))
        except AppError as exc:
            return api_error(exc)

    async def api_escalate(request: Request):
        try:
            d = await body_json(request)
            return JSONResponse(orch.escalate(current_user(request), request.path_params["rid"], d.get("reason", "")))
        except AppError as exc:
            return api_error(exc)

    async def api_resolve(request: Request):
        try:
            d = await body_json(request)
            return JSONResponse(orch.resolve_escalation(current_user(request), request.path_params["rid"],
                                                        d.get("note", "")))
        except AppError as exc:
            return api_error(exc)

    async def api_records_returned(request: Request):
        try:
            d = await body_json(request)
            return JSONResponse(orch.records_returned(current_user(request), request.path_params["rid"],
                                                      d.get("note", "")))
        except AppError as exc:
            return api_error(exc)

    async def api_records_review(request: Request):
        try:
            d = await body_json(request)
            return JSONResponse(orch.complete_records_review(current_user(request), request.path_params["rid"],
                                                             d.get("exempt_categories")))
        except AppError as exc:
            return api_error(exc)

    async def api_audit_verify(request: Request):
        try:
            require_role(current_user(request), OFFICER, SUPERVISOR)
            ok, bad = svc.audit.verify_chain()
            return JSONResponse({"ok": ok, "first_bad_event_id": bad})
        except AppError as exc:
            return api_error(exc)

    async def api_monitor_run(request: Request):
        try:
            require_role(current_user(request), SUPERVISOR)
            return JSONResponse({"alerts_created": svc.monitor.run()})
        except AppError as exc:
            return api_error(exc)

    # ---------------------------------------------------------------- HTML workbench
    async def home(request: Request):
        return RedirectResponse("/submit", status_code=303)

    async def submit_get(request: Request):
        return render(request, "submit.html", error=None, form={}, max_chars=svc.settings.max_text_chars)

    async def submit_post(request: Request):
        form = await request.form()
        data = {"name": form.get("name", ""), "email": form.get("email", "")}
        try:
            same_origin(request)
            user = current_user(request)
            channel = "in_person" if form.get("channel") == "in_person" else "portal"
            out = orch.submit_request(channel, form.get("text", ""), data, user)
            return RedirectResponse(f"/submit/done?id={out['request_id']}&at={quote(out['received_at'])}",
                                    status_code=303, background=BackgroundTask(safe_triage, out["request_id"]))
        except AppError as exc:
            return render(request, "submit.html", status_code=exc.status, error=exc.message,
                          form={"name": data["name"], "email": data["email"], "text": form.get("text", "")},
                          max_chars=svc.settings.max_text_chars)

    async def submit_done(request: Request):
        return render(request, "submit_done.html", rid=request.query_params.get("id", ""),
                      at=request.query_params.get("at", ""))

    async def login_get(request: Request):
        return render(request, "login.html", error=None)

    async def login_post(request: Request):
        form = await request.form()
        try:
            same_origin(request)
            user = svc.auth.authenticate(str(form.get("username", "")), str(form.get("password", "")))
            if not user:
                raise Unauthorized("Wrong username or password.")
            resp = RedirectResponse("/dashboard", status_code=303)
            resp.set_cookie(COOKIE, svc.auth.create_session(user), httponly=True, samesite="lax", max_age=8 * 3600)
            return resp
        except AppError as exc:
            return render(request, "login.html", status_code=exc.status, error=exc.message)

    async def logout(request: Request):
        svc.auth.end_session(request.cookies.get(COOKIE))
        resp = RedirectResponse("/login", status_code=303)
        resp.delete_cookie(COOKIE)
        return resp

    def sections_for(user: User, cases: list[dict]) -> list[tuple[str, str, list[dict]]]:
        def pick(*statuses):
            return [c for c in cases if c["status"] in statuses]
        if user.role == OFFICER:
            return [
                ("Needs triage", "Review the AI candidate (or choose a department yourself) and confirm.",
                 pick(st.PENDING, st.MANUAL, st.SUGGESTION)),
                ("Records returned: review for exempt content", "Departments have sent records back.", pick(st.RETURNED)),
                ("Ready for release", "Only you can release.", pick(st.READY)),
                ("Waiting on others", "Departments, legal counsel or the supervisor.", pick(st.AWAITING, st.LEGAL, st.ESCALATED)),
                ("Released", "", pick(st.RELEASED)),
            ]
        if user.role == SUPERVISOR:
            attention = [c for c in cases if c["attention"] != "ok"]
            return [
                ("Needs your decision", "Escalated by a records officer.", pick(st.ESCALATED)),
                ("Needs attention", "Open longer than the office's internal thresholds.", attention),
                ("Marked for sampling", "An officer removed an AI flag.", [c for c in cases if c["sampling_marked"]]),
                ("All cases", "", cases),
            ]
        if user.role == COUNSEL:
            return [("Pending your review", "Requests with officer-confirmed exemption flags.", pick(st.LEGAL)),
                    ("Previously reviewed", "", [c for c in cases if c["status"] != st.LEGAL])]
        if user.role == LIAISON:
            return [("Requests routed to your department", "", cases)]
        return []

    async def dashboard(request: Request):
        user = current_user(request)
        if not user:
            return RedirectResponse("/login", status_code=303)
        svc.monitor.run()
        cases = orch.list_cases(user) if user.role != "staff" else []
        extra = {}
        if user.role == SUPERVISOR:
            ok, bad = svc.audit.verify_chain()
            extra["audit_ok"], extra["audit_bad"] = ok, bad
            extra["alert_count"] = len(svc.monitor.alerts())
        return render(request, "dashboard.html", sections=sections_for(user, cases), **extra)

    async def case_page(request: Request, error: str | None = None, status_code: int = 200):
        user = current_user(request)
        if not user:
            return RedirectResponse("/login", status_code=303)
        rid = request.path_params["rid"]
        try:
            case = orch.get_case(user, rid)
        except AppError as exc:
            return render(request, "error.html", status_code=exc.status, message=exc.message)
        done_depts = {r["department_id"] for r in case["records_returns"]}
        return render(request, "case.html", status_code=status_code, case=case, error=error,
                      done_depts=done_depts,
                      final_flags={f["category"] for d in case["decisions"][-1:] for f in d["final_flags"]})

    async def case_action(request: Request):
        user = current_user(request)
        if not user:
            return RedirectResponse("/login", status_code=303)
        rid, action = request.path_params["rid"], request.path_params["action"]
        form = await request.form()
        try:
            same_origin(request)
            if action == "decision":
                ai_cats = [c["id"] for c in svc.catalogs.categories.values()]
                flags = [c for c in ai_cats if form.get(f"flag_{c}")]
                reasons = {c: form.get(f"reason_{c}", "") for c in ai_cats}
                orch.submit_decision(user, rid, str(form.get("action", "modified")),
                                     form.getlist("departments"), flags, reasons)
            elif action == "escalate":
                orch.escalate(user, rid, str(form.get("reason", "")))
            elif action == "resolve":
                orch.resolve_escalation(user, rid, str(form.get("note", "")))
            elif action == "records-returned":
                orch.records_returned(user, rid, str(form.get("note", "")))
            elif action == "records-review":
                orch.complete_records_review(user, rid, form.getlist("exempt_categories"))
            elif action == "legal-review":
                orch.legal_review(user, rid, str(form.get("outcome", "")), str(form.get("note", "")))
            elif action == "release":
                orch.release(user, rid)
            else:
                raise NotFound("Unknown action.")
            return RedirectResponse(f"/cases/{rid}", status_code=303)
        except AppError as exc:
            return await case_page(request, error=exc.message, status_code=exc.status)

    async def not_found(request: Request, exc):
        if request.url.path.startswith("/api/"):
            return JSONResponse({"error": "not_found", "message": "No such endpoint."}, status_code=404)
        return render(request, "error.html", status_code=404, message="Page not found.")

    routes = [
        Route("/health", health),
        Route("/api/login", api_login, methods=["POST"]),
        Route("/api/requests", api_create_request, methods=["POST"]),
        Route("/api/requests", api_list, methods=["GET"]),
        Route("/api/requests/{rid}", api_get, methods=["GET"]),
        Route("/api/requests/{rid}/decision", api_decision, methods=["POST"]),
        Route("/api/requests/{rid}/legal-review", api_legal, methods=["POST"]),
        Route("/api/requests/{rid}/release", api_release, methods=["POST"]),
        Route("/api/requests/{rid}/escalate", api_escalate, methods=["POST"]),
        Route("/api/requests/{rid}/resolve-escalation", api_resolve, methods=["POST"]),
        Route("/api/requests/{rid}/records-returned", api_records_returned, methods=["POST"]),
        Route("/api/requests/{rid}/records-review", api_records_review, methods=["POST"]),
        Route("/api/audit/verify", api_audit_verify, methods=["GET"]),
        Route("/api/monitor/run", api_monitor_run, methods=["POST"]),
        Route("/", home),
        Route("/submit", submit_get, methods=["GET"]),
        Route("/submit", submit_post, methods=["POST"]),
        Route("/submit/done", submit_done),
        Route("/login", login_get, methods=["GET"]),
        Route("/login", login_post, methods=["POST"]),
        Route("/logout", logout, methods=["POST"]),
        Route("/dashboard", dashboard),
        Route("/cases/{rid}", case_page, methods=["GET"]),
        Route("/cases/{rid}/{action}", case_action, methods=["POST"]),
        Mount("/static", StaticFiles(directory=str(HERE / "static")), name="static"),
    ]
    app = Starlette(routes=routes, exception_handlers={404: not_found})
    app.state.services = svc

    if run_monitor_thread:
        stop = threading.Event()

        def loop():
            while not stop.wait(60):
                try:
                    svc.monitor.run()
                except Exception:
                    log.exception("clock monitor failed")
        threading.Thread(target=loop, daemon=True, name="clock-monitor").start()
    return app
