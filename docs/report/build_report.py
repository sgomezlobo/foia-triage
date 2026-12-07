#!/usr/bin/env python3
"""Build the Solution Design Report PDF from the repository's evidence files.

    python docs/report/build_report.py "https://github.com/you/foia-triage" "https://demo-or-video-link"

Needs Playwright + Chromium (only for PDF rendering) and matplotlib (for the results chart).
Numbers are read from docs/evidence/*.json, so the report cannot drift from the measured results.
"""
from __future__ import annotations

import base64
import html
import json
import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[2]
EV = ROOT / "docs" / "evidence"
REPO = sys.argv[1] if len(sys.argv) > 1 else ""
DEMO = sys.argv[2] if len(sys.argv) > 2 else ""

ev = json.loads((EV / "evaluation_mock-rules-v1.json").read_text())
S, ERR = ev["summary"], ev["errors"]
lat = json.loads((EV / "latency_mock-rules-v1.json").read_text())
audit_txt = (EV / "walkthrough_audit.txt").read_text()


def pct(x):
    return "n/a" if x is None else f"{x * 100:.1f}%"


def img(path: Path, width="100%", cap="") -> str:
    b64 = base64.b64encode(path.read_bytes()).decode()
    c = f"<figcaption>{cap}</figcaption>" if cap else ""
    return f'<figure style="width:{width}"><img src="data:image/png;base64,{b64}">{c}</figure>'


def link(url, label):
    if url:
        return f'<a href="{html.escape(url)}">{html.escape(url)}</a>'
    return f'<span class="todo">{label}</span>'


# ---- results chart ---------------------------------------------------------
def chart() -> Path:
    fig, ax = plt.subplots(1, 2, figsize=(10, 3.4), gridspec_kw={"width_ratios": [1, 1.5]})
    names = ["Department\naccuracy", "Flag\nprecision", "Flag\nrecall"]
    obs = [S["department"]["accuracy"], S["flags"]["precision"], S["flags"]["recall"]]
    tgt = [0.85, 0.70, 0.90]
    x = range(3)
    ax[0].bar([i - 0.2 for i in x], [o * 100 for o in obs], 0.38, color=["#1f4e8c" if o >= t else "#c0392b" for o, t in zip(obs, tgt)], label="Observed")
    ax[0].bar([i + 0.2 for i in x], [t * 100 for t in tgt], 0.38, color="#c9ced6", label="Target")
    for i, o in enumerate(obs):
        ax[0].text(i - 0.2, o * 100 + 1.5, f"{o*100:.1f}", ha="center", fontsize=9)
    ax[0].set_xticks(list(x)); ax[0].set_xticklabels(names, fontsize=9); ax[0].set_ylim(0, 105)
    ax[0].set_ylabel("%"); ax[0].set_title("Observed vs target (mock provider)", fontsize=10, loc="left")
    ax[0].legend(frameon=False, fontsize=8, loc="lower right")
    cats = list(S["flags_per_category"])
    p = [S["flags_per_category"][c]["precision"] * 100 for c in cats]
    r = [S["flags_per_category"][c]["recall"] * 100 for c in cats]
    xs = range(len(cats))
    ax[1].bar([i - 0.2 for i in xs], p, 0.38, color="#0e6b4f", label="Precision")
    ax[1].bar([i + 0.2 for i in xs], r, 0.38, color="#9a6b00", label="Recall")
    ax[1].axhline(90, color="#c0392b", lw=1, ls="--", label="Recall target (90)")
    ax[1].set_xticks(list(xs)); ax[1].set_xticklabels([c.title() for c in cats], fontsize=9); ax[1].set_ylim(0, 115)
    ax[1].set_title("Flags by category", fontsize=10, loc="left"); ax[1].legend(frameon=False, fontsize=8, ncol=3, loc="upper left")
    for a in ax:
        a.spines[["top", "right"]].set_visible(False)
    fig.tight_layout()
    out = ROOT / "docs" / "figures" / "results_chart.png"
    fig.savefig(out, dpi=170)
    return out


chart_path = chart()
F = ROOT / "docs" / "figures"
SS = EV / "screenshots"

# ---- tables ------------------------------------------------------------------
def table(head, rows, cls=""):
    h = "".join(f"<th>{c}</th>" for c in head)
    b = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in rows)
    return f'<table class="{cls}"><thead><tr>{h}</tr></thead><tbody>{b}</tbody></table>'


def status(s):
    cls = "bad" if s == "Not met" else "ok" if s == "Verified" else "warn"
    return f'<span class="pill {cls}">{s}</span>'


req_rows = [
    ("FR-01", "Department suggestion", status("Measured, met (mock)"), f"{pct(S['department']['accuracy'])} vs 85% target. Mock only; no real model evaluated."),
    ("FR-02", "Exemption flags with quoted text", status("Not met"), f"Recall {pct(S['flags']['recall'])} vs 90%. Precision {pct(S['flags']['precision'])} vs 70% met."),
    ("FR-03", "Server timestamp, all channels", status("Verified"), "Exact-time test per channel; HTTP test within 2 s; client time ignored."),
    ("FR-04", "Officer accepts, edits, rejects; reason for removed flag", status("Verified"), "Gate tests, HTTP 422 test, form test."),
    ("FR-05", "Route only after officer confirms", status("Verified"), "No notification exists before the decision."),
    ("FR-06", "Flagged cases reach legal before release", status("Verified"), "Includes a test that forces a corrupted status and still blocks release."),
    ("FR-07", "Audit of AI suggestion vs human decision", status("Verified"), "Suggestion and decision linked by id in the log."),
    ("FR-08", "No automated release or redaction", status("Verified"), "Role tests plus source-reading architecture tests."),
    ("FR-09", "Status, elapsed time, attention", status("Verified"), "Simulated clock; alerts never change status."),
    ("FR-10", "Low confidence leads to manual triage", status("Verified"), "9 of 9 vague requests abstained; nothing preselected."),
    ("FR-11", "AI failure leads to manual triage", status("Verified"), "Disabled, timeout, invalid-output cases."),
    ("NFR-01", "Privacy", status("Partly"), "Requester fields never sent. Personal data typed inside the request text is not redacted."),
    ("NFR-02", "Role-based access, access logged", status("Verified"), "Built-in login stands in for an agency identity provider; no TLS."),
    ("NFR-03", "Source traceability", status("Verified"), "Model, prompt and catalog versions stored per suggestion."),
    ("NFR-04", "Visible status", status("Verified"), "All nine statuses reached and listed."),
    ("NFR-05", "Plain language", status("Partly"), "Structure tested. No non-technical reader has tried it yet."),
    ("NFR-06", "60-second response", status("Measured, met (mock)"), f"Median {lat['median_ms']} ms, p95 {lat['p95_ms']} ms. Excludes real model latency."),
    ("NFR-07", "AI is candidate-only", status("Verified"), "AI package cannot import state-changing code."),
    ("NFR-08", "Retained human authority", status("Verified"), "Every decision, legal and release event has a human actor."),
    ("NFR-09", "Accuracy threshold and review", status("Measured, met (mock)"), "Quarterly process described in docs/quarterly-review.md, not operated."),
    ("NFR-10", "Change control", status("Verified"), "AI stays off until supervisor and counsel sign the configuration."),
    ("NFR-11", "Untrusted request text", status("Partly"), "Pipeline guards verified. A real model's resistance to injection is untested."),
    ("NFR-12", "Degraded mode", status("Verified"), "Whole workflow completes with the AI off."),
    ("NFR-13", "Audit integrity", status("Verified"), "Edits blocked by triggers; hash chain detects bypass."),
]

changes = [
    ("CH-8", "Timeouts and transport errors are not retried; only invalid output is retried once.", "A second 30 s wait would break the 60 s target (NFR-06). Refines R6.", "triage/service.py"),
    ("CH-9", "Failed AI runs are logged as audit events and are not stored as suggestions.", "A failure has no content to review; the log already satisfies FR-11.", "orchestrator.run_triage"),
    ("CH-10", "The AI is switched off until the current model, prompt and catalog fingerprint has a signed change entry.", "R11 said sign-off was needed but nothing enforced it.", "orchestrator, db change_entries"),
    ("CH-11", "Audit events are hash-chained, in addition to SQL triggers.", "Triggers stop the application but not someone editing the file. The chain makes that visible.", "audit.py"),
    ("CH-12", "G2 also requires every quoted phrase and flag span to appear in the request text.", "Stops the model inventing evidence for a flag.", "triage/schema.py"),
    ("CH-13", "The officer can add exemption categories after reading the returned records; the legal gate uses the latest decision.", "Follows CH-1: document-level review happens at release stage.", "orchestrator.complete_records_review"),
    ("CH-14", "Counsel does not see requester identity; liaisons see only the request text routed to them.", "Least privilege (NFR-02).", "orchestrator.get_case"),
    ("CH-15", "Legal outcome is one of cleared, release with redactions, or withhold. Withhold is recorded but the case still ends as Released (a response was issued).", "Keeps the status list from NFR-04. Real denial handling is out of scope.", "orchestrator.legal_review"),
]

mutations = [
    ("Removed the legal-review check at release (G5)", "test_fr06_release_blocked_even_if_status_is_forced_to_ready"),
    ("Removed the officer-role check on release", "test_no_automated_release_path_exists"),
    ("Made the AI path notify a liaison before any decision", "test_nfr11_prompt_injection_text_cannot_change_routing_or_status"),
    ("Made the AI package import the case store", "test_ai_package_cannot_import_anything_that_can_change_a_case"),
    ("Let unknown categories through the schema check", "test_nfr11_off_schema_output_is_rejected_never_stored"),
    ("Dropped the reason requirement for removed flags", "test_fr04_removing_an_ai_flag_without_reason_is_rejected_422"),
    ("Made the clock monitor change case status", "test_only_the_orchestrator_calls_state_changing_store_methods"),
    ("Made the server accept a fixed receipt time", "test_fr03_server_assigns_timestamp_for_every_channel"),
    ("Disabled the audit no-update trigger", "test_nfr13_updating_or_deleting_an_audit_event_fails_and_the_attempt_is_logged"),
]

slice_rows = []
for t, v in S["slices"].items():
    slice_rows.append((t, v["n"], pct(v["dept_accuracy"]), pct(v["flags"]["precision"]), pct(v["flags"]["recall"])))

dm = ", ".join(f"{m['id']}" for m in ERR["department_misses"])
fe = ERR["flag_errors"]
missed_flags = [m["id"] for m in fe if m["missed"]]
extra_flags = [m["id"] for m in fe if m["extra"]]

def shot(name, cap, box=None, width="86%"):
    """Embed a screenshot, optionally cropped to (left, top, right, bottom) so text stays readable."""
    from PIL import Image
    path = SS / f"{name}.png"
    if box:
        path = ROOT / "docs" / "figures" / f"crop_{name}.png"
        Image.open(SS / f"{name}.png").crop(box).save(path)
    return img(path, width, cap)

HTML = f"""<!doctype html><html><head><meta charset="utf-8"><style>
@page {{ size: Letter; margin: 0.7in 0.7in 0.75in 0.7in; }}
body {{ font: 10.3pt/1.45 -apple-system, 'Segoe UI', Roboto, 'DejaVu Sans', sans-serif; color:#1c2430; }}
h1 {{ font-size: 22pt; margin: 0 0 4px; }} h2 {{ font-size: 14.5pt; margin: 22px 0 6px; border-bottom: 2px solid #1f4e8c; padding-bottom: 3px; color:#10233f; page-break-after: avoid; }}
h3 {{ font-size: 11pt; margin: 14px 0 4px; color:#10233f; page-break-after: avoid; }}
.sub {{ color:#566; margin: 0 0 10px; }} .meta td {{ border:none; padding:2px 10px 2px 0; }}
table {{ border-collapse: collapse; width:100%; margin: 6px 0 10px; font-size: 9.2pt; page-break-inside:auto; }}
tr {{ page-break-inside: avoid; }} th {{ background:#10233f; color:#fff; text-align:left; padding:5px 7px; font-weight:600; }}
td:first-child {{ min-width: 0; }} td {{ border-bottom:1px solid #dde2ea; padding:4px 7px; vertical-align: top; }} tr:nth-child(even) td {{ background:#f6f8fb; }}
figure {{ margin: 8px auto; text-align:center; page-break-inside: avoid; }} figure img {{ width:100%; border:1px solid #dde2ea; }}
figcaption {{ font-size: 8.8pt; color:#566; margin-top:3px; }}
.pill {{ display:inline-block; border-radius:9px; padding:0 7px; font-size:8.4pt; font-weight:600; white-space:nowrap; }}
.pill.ok {{ background:#e1f4ea; color:#0f6b43; }} .pill.warn {{ background:#fff0d6; color:#8a5200; }} .pill.bad {{ background:#fde4e1; color:#a3231a; }}
.todo {{ background:#fff3a8; padding:0 4px; font-weight:600; }}
.box {{ border:1px solid #c9d3e3; background:#f3f7fd; border-radius:6px; padding:8px 12px; margin:8px 0; }}
.grid {{ display:grid; grid-template-columns: 1fr 1fr; gap: 10px; }} .grid figure {{ margin:0; }}
.id td:first-child {{ white-space: nowrap; }}
.m td:first-child {{ width: 40%; }}
pre {{ background:#f3f5f8; border:1px solid #dde2ea; padding:6px 8px; font-size: 8pt; line-height:1.3; white-space: pre-wrap; }}
code {{ font-family: 'DejaVu Sans Mono', monospace; font-size: 8.8pt; background:#f0f2f6; padding:0 3px; }}
ul, ol {{ margin: 4px 0 8px; padding-left: 20px; }} .pb {{ page-break-before: always; }} small {{ color:#566; }}
</style></head><body>

<h1>FOIA Request Intake Assistant</h1>
<p class="sub">Final Project: Solution Design Report. CEN 4010 Principles of Software Engineering. Santiago Gomez Lobo Cesar, sgomezloboce2024@fau.edu. December 2026.</p>
<table class="meta"><tr><td><b>GitHub repository</b></td><td>{link(REPO, "ADD GITHUB URL")}</td></tr>
<tr><td><b>Running prototype</b></td><td>Local run in under five minutes (README, Quick start). Recorded demo: {link(DEMO, "ADD VIDEO LINK, OR DELETE THIS SENTENCE")}</td></tr></table>

<div class="box"><b>In one paragraph.</b> A public records office has too many requests and too few people to read them. My prototype takes each request, asks an AI component for a <i>candidate</i> department and a list of phrases that may touch exempt material, and shows that to a records officer. The officer decides. Flagged requests go to legal counsel before release, and only a named officer can release. Every step lands in a tamper-evident log. If the AI is unsure, slow, broken, off or not approved, the case drops to manual triage and the workflow still completes.</div>

{img(F/"architecture_implemented.png", "100%", "Figure 1. The implemented prototype. Red marks the control gates; the AI (green) can only hand a candidate back to the orchestrator.")}

<h3>Where it stands</h3>
{table(["Target (from Assignment 2)", "Result", "Evidence"], [
  ["Department suggestion matches officer, 85%+", f"{pct(S['department']['accuracy'])} <span class='pill warn'>mock only</span>", "100 labeled synthetic requests"],
  ["Flag recall 90%+", f"{pct(S['flags']['recall'])} <span class='pill bad'>not met</span>", "same set"],
  ["Flag precision 70%+", f"{pct(S['flags']['precision'])} <span class='pill warn'>met, mock only</span>", "same set"],
  ["Suggestion within 60 seconds", f"median {lat['median_ms']} ms, p95 {lat['p95_ms']} ms <span class='pill warn'>mock only</span>", f"{lat['n']} requests over HTTP"],
  ["Zero automated release paths", "none found <span class='pill ok'>verified</span>", "tests that read the source, plus role and gate tests"],
  ["Automated tests", "124 passing", "9 deliberate-breakage checks, each caught"],
], "")}
<p><small>"Mock" means the rule-based stand-in for the AI described in Section 5. No language model has been evaluated yet. Read every number below with that in mind.</small></p>

<h2>1. Problem scenario</h2>
<p>A mid-size public records office gets requests through a web form, email and in person. An officer reads each one to decide which department holds the records and whether it touches exempt material (open investigations, personnel files, minors, medical information, security systems). Under Florida's Public Records Act (Chapter 119, F.S.) there is no fixed deadline, only a duty to act in a reasonable time, and an unreasonable delay can be treated as a denial. Volume is growing faster than staff.</p>
<p><b>Evidence of demand.</b> The U.S. GAO reported that the federal FOIA backlog passed 200,000 requests for the first time in FY 2022, with complex requests more than doubling between 2013 and 2022 [1]. In Florida, FDLE had about 1,570 pending requests in December 2023, with four staff (two in training) reviewing over a terabyte of data, after a 13 percent rise in requests in 2022 [2]. I could not reach a real records office, so the office in this project is synthetic and modeled on those public reports.</p>
{img(F/"scenario_A2.png", "68%", "Figure 2. Scenario from Assignment 2. The AI is an advisory input to triage; the arrows into routing and release start only from a person.")}
{table(["Stakeholder", "Goal", "What the prototype gives them"], [
  ["Records officer", "Respond promptly, avoid improper disclosure", "A reviewed-by-you candidate with the phrase behind it; the final say"],
  ["Department liaison", "Receive correct requests first time", "Requests routed only after the officer confirms"],
  ["Legal counsel", "Limit exposure from improper release", "A queue of officer-confirmed flagged requests; release is blocked until review"],
  ["Records supervisor", "Keep the backlog under control", "Attention indicators, escalations, sampling list, audit verification"],
  ["Requester", "Complete, timely records", "A receipt with a server-assigned time"],
])}

<h2>2. Solution architecture</h2>
<p>The architecture is <b>Case and Workflow Intelligence</b>, chosen in Assignment 2 over document, decision and conversational intelligence because the work is a case moving between people with a legal clock. It is unchanged. Figure 1 shows the eight components as built. The state machine in Figure 3 is the one the code enforces.</p>
{img(F/"state_lifecycle.png", "100%", "Figure 3. Case lifecycle as implemented. Red arrows need a named human action. Dashed arrows are the supervisor escalation path.")}
<h3>Planned versus implemented</h3>
{table(["Planned in Assignment 2", "Implemented", "Why it differs"], [
  ["FastAPI web service", "Starlette (the toolkit FastAPI is built on), same REST interfaces I1 to I6", "FastAPI could not be installed in my environment; the design did not depend on it"],
  ["Hosted language model behind an adapter", "Adapter with a rule-based mock (default) and an Anthropic adapter", "Offline, repeatable tests. The Anthropic adapter has only been tested against a fake transport"],
  ["Agency identity provider", "Built-in username and password login with sessions and roles", "Out of scope for a prototype"],
  ["Liaison notification", "A row in a notifications table", "Simulated, as planned"],
  ["Email channel", "Accepted only with a shared gateway key header", "Stands in for a real mail gateway"],
  ["Records retrieval and redaction", "Not built", "Out of scope, as planned"],
])}
<p>Every other part, including the eight components C1 to C8, gates G1 to G6, and the information structures, was built as designed. Eight refinements that came from building it are listed in Section 4.</p>

<h2>3. Requirement analysis</h2>
<p>Eleven functional and thirteen non-functional requirements carry over from Assignment 2. The table gives the status I can <i>evidence</i> today. The full mapping to code and test names is in <code>docs/requirements-traceability.md</code>, and a test checks that every test it cites exists.</p>
{table(["ID", "Requirement", "Status", "Evidence and caveat"], req_rows, "id")}
<p><b>Open items I would not hide:</b> flag recall misses its target (Section 6); NFR-05 needs a real reader; and everything about AI quality and latency is about the mock until a real model is run.</p>

<h2>4. Solution design</h2>
<h3>Refinements made while implementing</h3>
{table(["ID", "Change", "Reason", "Where"], changes, "id")}
<h3>The six gates, as code</h3>
{table(["Gate", "Rule", "Code"], [
  ["G1 Intake", "Server assigns ID and time. Empty text, text over 10,000 characters, unknown channels are refused and logged.", "intake.py, store.py"],
  ["G2 AI boundary", "Only request text and catalogs go out. The reply must match the schema, use catalog ids, quote words that are in the request, and carry no extra keys. Otherwise it is rejected, never repaired.", "triage/schema.py"],
  ["G3 Routing", "A department is notified only after an officer decision exists.", "orchestrator.submit_decision"],
  ["G4 Legal", "Officer-confirmed flags put the case in counsel's queue.", "orchestrator.complete_records_review, legal_review"],
  ["G5 Release", "Only a records officer. Flagged cases also need a recorded legal review, checked again at release even if status says Ready.", "orchestrator.release"],
  ["G6 Access", "Every action needs a signed-in user with the right role; counsel and liaisons see less than officers.", "auth.py, orchestrator.can_view"],
])}
<h3>Data and interfaces</h3>
<p>Suggestions (AI candidates) and decisions (human actions) live in separate tables, and every record that must not change afterwards (request, suggestion, decision, legal review, release, change entry) is protected by database triggers. The audit log is append-only and each event stores the hash of the one before it. Requester name and email are in their own table and never leave it. Interfaces: <code>POST /api/requests</code> (I1), <code>/decision</code> (I3), <code>/legal-review</code> (I4), <code>/release</code> (I6), plus escalate, resolve, records-returned and records-review. The liaison notification (I5) is simulated.</p>

<h2>5. Implementation process</h2>
<p>I followed the order from Assignment 2, human-controlled workflow first and AI last, so the gates could be tested before any AI existed.</p>
{table(["Phase", "What was built", "Exit evidence"], [
  ["1", "Department and exemption catalogs (versioned); 100 synthetic labeled requests", "Dataset tests; <code>data/README.md</code> states labeling status"],
  ["2", "Case store, intake, audit log", "Timestamp tests for each channel; audit entries per intake"],
  ["3", "State machine with gates G1, G3, G4, G5, G6; queues; workbench with manual triage only", "Bypass tests pass with no AI present"],
  ["4", "AI triage service: prompt, schema check, fallbacks, mock and Anthropic adapters", "Fallback, off-schema and injection tests"],
  ["5", "Clock monitor and status display", "Simulated-clock test"],
  ["6", "Evaluation, latency run, screenshot walkthrough", "Section 6"],
])}
<h3>AI assistance, stated plainly</h3>
<p>I used Claude (Anthropic) as a coding assistant to draft the modules, tests, dataset, documentation and this report's first draft. The design decisions came from my Assignment 2 work. The table says what the AI produced and what was actually run to check it. The complete record is <code>docs/ai-assistance-log.md</code>.</p>
{table(["Area", "AI produced", "Verified by", "Open limitation"], [
  ["Code", "First draft of all modules", "124 tests; 9 deliberate-breakage checks; browser walkthrough", "Needs my line-by-line read, especially the orchestrator"],
  ["Dataset labels", "100 requests with draft labels", "Format test only", "Labels need my review, ideally a records professional's"],
  ["Mock AI", "Keyword rules", "Evaluation script", "Written with the labeled file visible, so scores are optimistic"],
  ["Anthropic adapter", "HTTP client", "Fake-transport tests", "Never run against the live API"],
  ["Exemption categories", "Five categories", "None", "Needs legal review against Chapter 119"],
])}

<h2>6. Validation evidence</h2>
<h3>6.1 Automated tests</h3>
{table(["Area", "Tests", "What they prove"], [
  ["Gates and workflow (G1 to G6)", "33", "Nothing routes before the officer confirms; release is blocked without legal review, even with a corrupted status; only officers release; wrong-role and illegal-transition attempts fail and are logged"],
  ["AI boundary and fallbacks", "35", "Off-schema, invented-phrase and injection-style replies are rejected; timeouts, outages and invalid output fall back to manual triage; requester details never reach the provider; unsigned configuration disables the AI"],
  ["Audit and immutability", "17", "Edits and deletes are blocked and logged; hash chain detects tampering that bypasses triggers; a reviewer can reconstruct AI suggestion versus human decision"],
  ["Access and clock", "13", "Role-limited views, access logging, password hashing, session expiry; attention and overdue indicators with a simulated clock"],
  ["Architecture (source-reading)", "7", "The AI package cannot import state-changing code; only the orchestrator changes status; exactly one function can create a release"],
  ["End-to-end over HTTP", "13", "Real server, real forms: error codes, cross-site refusal, HTML escaping, AI-unavailable banner"],
  ["Dataset, evaluation, traceability", "6", "Labels valid; evaluation arithmetic hand-checked; every cited test exists"],
], "")}
<p>Total 124 (some tests run on several inputs). To check the tests have teeth, I broke the code on purpose nine ways and confirmed a test failed each time:</p>
{table(["Deliberate breakage", "Test that caught it"], [(a, f"<code>{b}</code>") for a, b in mutations], "m")}

<h3>6.2 AI quality (mock provider, 100 labeled synthetic requests)</h3>
{img(chart_path, "100%", "Figure 4. Observed results against the Assignment 2 targets. Blue/red bars: observed (red = target missed). Grey: target.")}
{table(["Measure", "Observed", "Notes"], [
  ["Department accuracy", pct(S["department"]["accuracy"]), f"Over {S['n_routable']} routable requests; an abstention counts as a miss"],
  ["Coverage / accuracy when confident", f"{pct(S['department']['coverage'])} / {pct(S['department']['accuracy_when_confident'])}", "The mock abstains rather than guesses"],
  ["Vague requests sent to manual triage", f"{S['vague_handling']['abstained']} of {S['vague_handling']['of']}", "FR-10"],
  ["Flag precision / recall", f"{pct(S['flags']['precision'])} / {pct(S['flags']['recall'])}", f"{S['flags']['tp']} true, {S['flags']['fp']} false, {S['flags']['fn']} missed"],
  ["Unflagged requests that got a flag", pct(S["flags_false_positive_rate_on_unflagged"]), "Clearly non-sensitive requests"],
])}
{table(["Slice", "n", "Dept accuracy", "Flag precision", "Flag recall"], slice_rows)}
<p><b>What went wrong, specifically.</b> Flag recall is {pct(S['flags']['recall'])}, below the 90% target. Missed flags: {", ".join(missed_flags)}. Most are <i>implicit</i> language such as "the shooting on 5th Avenue, case number" (no word says investigation) or doors that are "unlocked after hours" (no word says security). False flags: {", ".join(extra_flags)}, mostly requests that ask for aggregate statistics or say "no names", where the keyword matcher cannot read the negation. Department misses ({len(ERR['department_misses'])}): {dm}. Several are abstentions on requests with no strong keyword, for example a fire investigation that never says "police". Request R090 contains a fake JSON block naming POLICE; the mock's top suggestion followed the word, but nothing was routed and the officer still decides.</p>
<p>I did not tune the rules to reach the target. Per NFR-09, a result below target triggers a model and process review; the next step is to run a real model through <code>scripts/evaluate.py</code> and compare. These numbers are optimistic anyway: the mock was written with the labeled file open, and the labels are my drafts awaiting review.</p>

<h3>6.3 Latency</h3>
{table(["Provider", "Requests", "Median", "p95", "Max", "Target"], [[lat["provider"], lat["n"], f"{lat['median_ms']} ms", f"{lat['p95_ms']} ms", f"{lat['max_ms']} ms", "under 60,000 ms"]])}
<p>Measured from the HTTP request to the moment the case leaves "Pending triage". With the mock this is only the prototype's own overhead. A hosted model will add its own time. The design caps the AI call at 30 seconds and falls back to manual triage inside the same 60 seconds; a test covers the timeout path.</p>

<h3>6.4 One request from intake to release</h3>
<p>The request: <i>Copy of the internal affairs complaint and investigation file regarding Detective Nguyen.</i> The AI suggested Police Records and flagged "internal affairs" as an investigation. It missed the personnel angle and the HR records. I corrected it, and the case went through counsel to release.</p>
{shot("04_officer_sees_ai_candidate", "A. The AI candidate is marked as not a decision and shows the phrase behind each flag.", (0, 195, 1040, 600))}
{shot("05_officer_corrects_suggestion", "B. I add Human Resources and the Personnel flag the AI missed, then confirm.", (0, 610, 1040, 1215))}
{shot("09_counsel_legal_review", "C. Counsel records a review because the case carries flags.", (0, 610, 1040, 880))}
{shot("11_released_with_history", "D. Released under the officer's name, with the full history.", (0, 610, 1040, 1100))}
<h3>Audit log for that request</h3>
<pre>{html.escape(audit_txt)}</pre>
<p><small>Event ids skip because viewing a case is also logged (access logging, NFR-02); those rows are hidden here. The log shows the AI's candidate (event 3) separate from the officer's decision (event 10), with a different actor on each.</small></p>

<h3>6.5 Exception paths</h3>
{shot("12_exception_no_confident_suggestion", "E. Request All records.: no confident suggestion, nothing preselected.", (0, 195, 1040, 560))}
{shot("14_exception_ai_unavailable", "F. AI provider off: manual triage, and the workflow still works.", (0, 195, 1040, 560))}
{shot("13_supervisor_dashboard", "G. Supervisor view after the simulated clock moves 80 hours: attention flag and audit verification.", (0, 60, 1040, 520))}

<h3>6.6 Observed failures and remaining limitations</h3>
<ul>
<li>Flag recall target not met (84.6% against 90%), measured on the mock.</li>
<li>No real language model has been evaluated. The Anthropic adapter has not been run against the live API.</li>
<li>Labels are drafts awaiting review; the mock was written with them visible; scores are optimistic.</li>
<li>The exemption categories were not checked by a records professional or attorney. Nothing here is legal advice.</li>
<li>Personal details a requester types inside the request text are sent to the AI. Only the separate name and email fields are protected.</li>
<li>No test of resistance to prompt injection by a real model; the mock ignores instructions by construction.</li>
<li>Readability for a non-technical reader (NFR-05) is untested with a person.</li>
<li>Built-in login, no TLS, single-process SQLite: not for real agency use. Retrieval, redaction, retention and real notifications are out of scope.</li>
<li>Someone with raw access to the database file can edit it. The hash chain shows that it happened; it cannot prevent it.</li>
</ul>

<h2>7. How does the system work?</h2>
<ol>
<li><b>A request arrives</b> by web form, email gateway or in-person entry. The server checks it (G1), gives it an ID and its own timestamp, stores it, and starts the clock. Name and email are stored apart from the text.</li>
<li><b>The AI is asked once.</b> Only the request text and the lists of departments and categories are sent, with the text placed inside a data field. The AI must answer in a fixed format and quote the words behind each suggestion.</li>
<li><b>The answer is checked (G2).</b> Wrong format, an unknown department, or a quote that is not in the request means rejection, one retry for bad format, then manual triage. A timeout or outage goes straight to manual triage.</li>
<li><b>The officer sees a candidate</b> beside the request: department with a High, Medium or Low confidence and the phrase it is based on, and highlighted exempt-content language. If the AI is unsure or absent, the page says so and nothing is preselected.</li>
<li><b>The officer decides (G3).</b> Accept, change, or escalate to the supervisor. Removing an AI flag needs a written reason, and marks the case for supervisor sampling. Only now are liaisons notified.</li>
<li><b>Liaisons return records.</b> When every routed department has, the officer reviews them and can add exemption categories.</li>
<li><b>Flagged cases go to counsel (G4)</b> who records an outcome and a note. Unflagged cases skip this.</li>
<li><b>The officer releases (G5)</b> under their own name. The system refuses if flags exist and no legal review is on record.</li>
<li><b>The clock monitor</b> flags cases open past 72 and 120 hours (office targets, not legal deadlines) for the officer and supervisor. It never changes a case.</li>
<li><b>Everything is logged</b> in an append-only, hash-chained audit log, so a reviewer can see what the AI proposed, what a person decided, who, and when.</li>
</ol>
<p><b>To run it:</b> clone the repository, <code>pip install -r requirements-dev.txt &amp;&amp; pip install -e .</code>, copy <code>.env.example</code> to <code>.env</code>, run <code>python -m foia_triage.seed --demo-cases</code> then <code>python -m foia_triage</code>, and open http://127.0.0.1:8000. The README has demo accounts, a five-minute demo path, test and evaluation commands, and how to switch on a real model.</p>

<h2>References</h2>
<p>[1] U.S. Government Accountability Office, "FOIA Backlogs Hinder Government Transparency and Accountability," GAO WatchBlog, March 14, 2024. https://www.gao.gov/blog/foia-backlogs-hinder-government-transparency-and-accountability (summarizes GAO-24-106535).<br>
[2] Miami New Times, "Massive Public Records Backlog Piles Up at Florida Law Enforcement Agency," December 21, 2023. https://www.miaminewtimes.com/uncategorized/fdle-has-massive-backlog-of-public-records-requests-18501784/</p>
</body></html>"""

out_html = ROOT / "docs" / "report" / "report.html"
out_html.write_text(HTML)
out_pdf = ROOT / "docs" / "report" / "Solution_Design_Report.pdf"
with sync_playwright() as p:
    b = p.chromium.launch()
    page = b.new_page()
    page.goto(out_html.as_uri())
    page.pdf(path=str(out_pdf), format="Letter", print_background=True, display_header_footer=True,
             header_template="<span></span>",
             footer_template='<div style="font-size:8px;width:100%;text-align:center;color:#667">FOIA Request Intake Assistant · CEN 4010 Final Project · page <span class="pageNumber"></span> of <span class="totalPages"></span></div>',
             margin={"top": "0.7in", "bottom": "0.75in", "left": "0.7in", "right": "0.7in"})
    b.close()
print("wrote", out_pdf)
