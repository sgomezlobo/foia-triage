"""Rule-based stand-in for the AI provider.

THIS IS NOT A LANGUAGE MODEL. It is a deterministic keyword matcher that returns the same JSON
shape a model would, so the whole system (gates, fallbacks, audit, UI) can run and be tested
offline. Scores measured with it describe this rule set only, not a real model.
"""
from __future__ import annotations

import json
import re

# (regex, weight). Weight 2 = strong signal, 1 = weak signal.
DEPARTMENT_RULES: dict[str, list[tuple[str, int]]] = {
    "POLICE": [
        (r"\bpolice\b", 2), (r"\bsheriff'?s?\b", 2), (r"\b911\b", 2), (r"\barrests?\b", 2),
        (r"\bbody[- ]?cam(era)?\b", 2), (r"\bincident reports?\b", 2), (r"\buse of force\b", 2),
        (r"\bcrash(es)? (reports?|statistics)\b", 2), (r"\btraffic crash", 2), (r"\bdispatch\b", 1),
        (r"\bdetective\b", 1), (r"\bcrime\b", 1), (r"\bshooting\b", 1), (r"\bburglary\b", 1),
        (r"\bpatrol\b", 1), (r"\bsearch warrant\b", 1), (r"\binternal affairs\b", 1),
    ],
    "HR": [
        (r"\bpersonnel\b", 2), (r"\bemployees?\b", 1), (r"\bhiring\b", 2), (r"\bjob postings?\b", 2),
        (r"\bsalar(y|ies)\b", 2), (r"\bperformance reviews?\b", 2), (r"\btermination\b", 2),
        (r"\bdisciplin\w+", 2), (r"\bovertime\b", 1), (r"\bpayroll\b", 1), (r"\bheadcount\b", 2),
        (r"\bharassment\b", 1), (r"\bbackground checks?\b", 2), (r"\bhandbook\b", 2),
        (r"\bpositions?\b", 1), (r"\bmisconduct\b", 1), (r"\blet go\b", 2), (r"\bfired\b", 2),
    ],
    "FINANCE": [
        (r"\bbudgets?\b", 2), (r"\binvoices?\b", 2), (r"\bpurchase orders?\b", 2), (r"\bbids?\b", 2),
        (r"\bRFP\b", 2), (r"\bcontracts?\b", 1), (r"\bexpenditures?\b", 2), (r"\bexpense reports?\b", 2),
        (r"\bcredit card\b", 2), (r"\bpayments?\b", 1), (r"\bspending\b", 2), (r"\bvendors?\b", 1),
        (r"\bpayroll\b", 1), (r"\bcosts?\b", 1), (r"\bprocurement\b", 2), (r"\bpaid\b", 1),
    ],
    "IT_SECURITY": [
        (r"\bnetwork\b", 2), (r"\bfirewall\b", 2), (r"\bserver\b", 2), (r"\bsoftware\b", 2),
        (r"\bcybersecurity\b", 2), (r"\bIT\b", 1), (r"\bemail (retention|accounts?)\b", 2),
        (r"\baccess logs?\b", 2), (r"\bbadge\b", 1), (r"\bdata center\b", 2), (r"\bpenetration test",2),
        (r"\blicense inventory\b", 1), (r"\bwebsite\b", 1), (r"\bemails?\b", 1),
    ],
    "PUBLIC_WORKS": [
        (r"\bpotholes?\b", 2), (r"\bwater (main|treatment|plant)\b", 2), (r"\bstreet ?lights?\b", 2),
        (r"\bresurfacing\b", 2), (r"\bpaving\b", 2), (r"\bstormwater\b", 2), (r"\bdrainage\b", 2),
        (r"\bsewer\b", 2), (r"\broads?\b", 1), (r"\btraffic signals?\b", 2), (r"\bmaintenance\b", 1),
        (r"\brepair\b", 1), (r"\bwork orders?\b", 1), (r"\bstreet sweeping\b", 2),
        (r"\bbuilding\b", 1), (r"\bfloor plans?\b", 1),
    ],
    "HEALTH_SERVICES": [
        (r"\bclinics?\b", 2), (r"\bhealth (department|inspections?|situation)\b", 2),
        (r"\bvaccinat\w+", 2), (r"\boverdose\b", 2), (r"\bmental health\b", 2), (r"\bambulance\b", 2),
        (r"\bpatients?\b", 2), (r"\bfoster\b", 2), (r"\bchild welfare\b", 2), (r"\bmedical\b", 1),
        (r"\brestaurant\b", 1), (r"\binspections?\b", 1), (r"\bemergency services\b", 1),
        (r"\bsalmonella\b", 2), (r"\bautopsy\b", 1),
    ],
    "EXEC_COMMS": [
        (r"\bmayor'?s?\b", 2), (r"\bcouncil\b", 2), (r"\bpress releases?\b", 2), (r"\bagenda\b", 2),
        (r"\bminutes\b", 1), (r"\bcommunications office\b", 2), (r"\bcity manager'?s?\b", 2),
        (r"\bpublic (calendar|statement)\b", 2), (r"\bordinance\b", 1), (r"\bstadium\b", 1),
    ],
    "PLANNING": [
        (r"\bzoning\b", 2), (r"\brezoning\b", 2), (r"\bbuilding permits?\b", 2), (r"\bpermits?\b", 2),
        (r"\bvariance\b", 2), (r"\bcode enforcement\b", 2), (r"\bcode violations?\b", 2),
        (r"\bland use\b", 2), (r"\bsite plan\b", 2), (r"\bGIS\b", 1), (r"\bparcel\b", 1),
        (r"\bflood zone\b", 1), (r"\binspection results?\b", 1),
    ],
}

# (regex, one-line reason)
FLAG_RULES: dict[str, list[tuple[str, str]]] = {
    "INVESTIGATION": [
        (r"\b(open|ongoing|active|pending|criminal) investigation\b", "Mentions an open or ongoing criminal investigation."),
        (r"\bunder investigation\b", "Says a matter is under investigation."),
        (r"\bsearch warrant\b", "Mentions a search warrant, which may be tied to an open case."),
        (r"\binformants?\b", "Mentions an informant, which may identify a confidential source."),
        (r"\bwitness statements?\b", "Mentions witness statements, which may be part of an open case."),
        (r"\binternal affairs\b", "Mentions an internal affairs matter."),
        (r"\bdetective notes\b", "Mentions detective notes from a case file."),
    ],
    "PERSONNEL": [
        (r"\bpersonnel files?\b", "Asks for an individual's personnel file."),
        (r"\bdisciplinary (records?|action|referrals?)\b", "Asks about discipline of a specific employee."),
        (r"\bperformance reviews?\b", "Asks for individual performance reviews."),
        (r"\btermination letter\b", "Asks for a termination letter."),
        (r"\bharassment complaint\b", "Mentions a harassment complaint about an employee."),
        (r"\bbackground check\b", "Asks for background-check results on a person."),
        (r"\bmisconduct allegations?\b", "Asks about misconduct allegations against employees."),
        (r"\blet go\b", "Asks why a named employee left."),
    ],
    "MINOR": [
        (r"\bjuveniles?\b", "Mentions juveniles."),
        (r"\bminors?\b", "Mentions minors."),
        (r"\bstudents?\b", "Mentions students, who may be minors."),
        (r"\bchild(ren)?\b", "Mentions a child or children."),
        (r"\b\d{1,2}-year-old\b", "Mentions a person who may be under 18."),
        (r"\bseven-year-old\b", "Mentions a young child."),
        (r"\bfoster\b", "Mentions foster care, which involves children."),
        (r"\bschool\b", "Mentions a school, so minors may be involved."),
    ],
    "MEDICAL": [
        (r"\bmedical records?\b", "Asks for medical records."),
        (r"\btreatment notes\b", "Asks for treatment notes."),
        (r"\bpatient (names?|care records?)\b", "Asks for patient-identifying records."),
        (r"\bpatient\b", "Mentions a patient."),
        (r"\bdiagnos\w+", "Mentions diagnoses."),
        (r"\bmental health\b", "Mentions mental-health records."),
        (r"\boverdose\b", "Mentions overdoses."),
        (r"\bhealth situation\b", "Mentions an individual's health situation."),
    ],
    "SECURITY": [
        (r"\bfloor plans?\b", "Asks for building floor plans."),
        (r"\balarm codes?\b", "Asks for alarm codes."),
        (r"\bcamera placement\b", "Asks where security cameras are placed."),
        (r"\bsecurity camera\b", "Mentions security camera systems."),
        (r"\bnetwork diagram\b", "Asks for a network diagram."),
        (r"\bfirewall\b", "Asks about firewall configuration."),
        (r"\bvulnerability assessment\b", "Asks for a vulnerability assessment."),
        (r"\bevacuation plans?\b", "Asks for emergency evacuation plans."),
        (r"\bpenetration test\b", "Asks for penetration-test results."),
        (r"\bbadge swipe\b", "Asks for badge-swipe records."),
        (r"\bincident response plan\b", "Asks for a security incident response plan."),
    ],
}

NEGATION = re.compile(r"\b(no|not|non|without|excluding|exclude|isn't|aren't)\b[^.;,]{0,30}$", re.I)


def _negated(text: str, start: int) -> bool:
    return bool(NEGATION.search(text[max(0, start - 40):start]))


def run(payload_json: str) -> str:
    payload = json.loads(payload_json)
    text: str = payload["request_text"]
    allowed_depts = {d["id"] for d in payload["departments"]}
    allowed_cats = {c["id"] for c in payload["categories"]}

    scores: dict[str, int] = {}
    phrases: dict[str, tuple[int, str]] = {}
    for dept, rules in DEPARTMENT_RULES.items():
        if dept not in allowed_depts:
            continue
        for pattern, weight in rules:
            for m in re.finditer(pattern, text, re.I if pattern != r"\bIT\b" else 0):
                scores[dept] = scores.get(dept, 0) + weight
                if dept not in phrases or weight > phrases[dept][0]:
                    phrases[dept] = (weight, m.group(0))

    ranked = sorted(scores.items(), key=lambda kv: -kv[1])
    departments = []
    overall = "Low"
    if ranked:
        top = ranked[0][1]
        overall = "High" if top >= 4 else "Medium" if top >= 2 else "Low"
        for dept, score in ranked[:3]:
            if score >= 2 and score * 2 >= top:
                band = "High" if score >= 4 else "Medium"
                departments.append(
                    {"department_id": dept, "phrase": phrases[dept][1], "confidence_band": band}
                )
        if not departments and overall == "Low":
            dept, score = ranked[0]
            departments.append({"department_id": dept, "phrase": phrases[dept][1], "confidence_band": "Low"})

    flags = []
    seen_cats: set[str] = set()
    for cat, rules in FLAG_RULES.items():
        if cat not in allowed_cats:
            continue
        for pattern, reason in rules:
            m = re.search(pattern, text, re.I)
            if not m or cat in seen_cats or _negated(text, m.start()):
                continue
            seen_cats.add(cat)
            flags.append({"category": cat, "text_span": m.group(0), "reason": reason})
    return json.dumps({"departments": departments, "flags": flags, "confidence": overall})
