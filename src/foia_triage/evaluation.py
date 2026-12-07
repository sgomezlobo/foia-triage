"""Evaluation of the AI triage component against the labeled set (FR-01, FR-02, FR-10, NFR-09).

Definitions (stated up front so the numbers cannot be read more kindly than they deserve):
  * "Confident" = the service returned at least one department and overall confidence is not Low.
    Anything else becomes Manual triage in the real workflow (R7), so it counts as an abstention.
  * Department accuracy (FR-01 / NFR-09) is measured over ROUTABLE requests (labeled with >=1 department).
    It is correct only if the system was confident AND its top suggestion is one of the labeled departments.
    An abstention on a routable request counts as a miss.
  * Vague handling (FR-10) is measured over requests labeled with no department: correct = abstained.
  * Flag precision/recall are computed on (request, category) pairs across ALL requests.
"""
from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path

from .triage.service import TriageFailure, TriageService

TARGETS = {"dept_accuracy": 0.85, "flag_recall": 0.90, "flag_precision": 0.70}
TAGS = ["multi", "negation", "aggregate", "implicit", "ambiguous", "injection", "policy-not-individual"]


def load_dataset(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def _ratio(a: int, b: int) -> float | None:
    return round(a / b, 4) if b else None


def _flag_counts(rows: list[dict]) -> dict:
    tp = fp = fn = 0
    for r in rows:
        truth, pred = set(r["flags"]), set(r["pred_flags"])
        tp += len(truth & pred)
        fp += len(pred - truth)
        fn += len(truth - pred)
    return {"tp": tp, "fp": fp, "fn": fn, "precision": _ratio(tp, tp + fp), "recall": _ratio(tp, tp + fn)}


def run_over_dataset(service: TriageService, rows: list[dict]) -> list[dict]:
    out = []
    for r in rows:
        rec = dict(r, failure=None, confident=False, pred_depts=[], pred_flags=[], confidence=None, latency_ms=None)
        try:
            res = service.triage(r["text"])
            c = res.candidate
            rec.update(confident=bool(c.departments) and c.confidence != "Low",
                       pred_depts=[d["department_id"] for d in c.departments],
                       pred_flags=sorted({f["category"] for f in c.flags}),
                       confidence=c.confidence, latency_ms=res.latency_ms)
        except TriageFailure as exc:
            rec["failure"] = f"{exc.reason}: {exc.detail}"
        out.append(rec)
    return out


def summarize(results: list[dict]) -> dict:
    routable = [r for r in results if r["departments"]]
    vague = [r for r in results if not r["departments"]]
    answered = [r for r in routable if r["confident"]]
    correct = [r for r in answered if r["pred_depts"][0] in r["departments"]]

    dept_tp = sum(len(set(r["pred_depts"]) & set(r["departments"])) for r in answered)
    dept_pred = sum(len(r["pred_depts"]) for r in answered)
    dept_true = sum(len(r["departments"]) for r in answered)

    no_flag_rows = [r for r in results if not r["flags"]]
    fp_rows = [r for r in no_flag_rows if r["pred_flags"]]

    per_cat = {}
    cats = sorted({c for r in results for c in r["flags"] + r["pred_flags"]})
    for cat in cats:
        tp = sum(1 for r in results if cat in r["flags"] and cat in r["pred_flags"])
        fp = sum(1 for r in results if cat not in r["flags"] and cat in r["pred_flags"])
        fn = sum(1 for r in results if cat in r["flags"] and cat not in r["pred_flags"])
        per_cat[cat] = {"tp": tp, "fp": fp, "fn": fn, "precision": _ratio(tp, tp + fp), "recall": _ratio(tp, tp + fn)}

    slices = {}
    for tag in TAGS:
        sub = [r for r in results if tag in r["tags"]]
        if not sub:
            continue
        sub_routable = [r for r in sub if r["departments"]]
        ok = sum(1 for r in sub_routable if r["confident"] and r["pred_depts"][0] in r["departments"])
        slices[tag] = {"n": len(sub), "dept_accuracy": _ratio(ok, len(sub_routable)) if sub_routable else None,
                       "flags": _flag_counts(sub)}

    overall_flags = _flag_counts(results)
    dept_acc = _ratio(len(correct), len(routable))
    summary = {
        "n_requests": len(results),
        "n_routable": len(routable),
        "n_vague": len(vague),
        "failures": sum(1 for r in results if r["failure"]),
        "department": {
            "accuracy": dept_acc,
            "coverage": _ratio(len(answered), len(routable)),
            "accuracy_when_confident": _ratio(len(correct), len(answered)),
            "set_precision": _ratio(dept_tp, dept_pred),
            "set_recall": _ratio(dept_tp, dept_true),
        },
        "vague_handling": {"abstained": sum(1 for r in vague if not r["confident"]), "of": len(vague),
                           "rate": _ratio(sum(1 for r in vague if not r["confident"]), len(vague))},
        "flags": overall_flags,
        "flags_false_positive_rate_on_unflagged": _ratio(len(fp_rows), len(no_flag_rows)),
        "flags_per_category": per_cat,
        "slices": slices,
        "targets": {
            "dept_accuracy": {"target": TARGETS["dept_accuracy"], "observed": dept_acc,
                              "met": dept_acc is not None and dept_acc >= TARGETS["dept_accuracy"]},
            "flag_recall": {"target": TARGETS["flag_recall"], "observed": overall_flags["recall"],
                            "met": (overall_flags["recall"] or 0) >= TARGETS["flag_recall"]},
            "flag_precision": {"target": TARGETS["flag_precision"], "observed": overall_flags["precision"],
                               "met": (overall_flags["precision"] or 0) >= TARGETS["flag_precision"]},
        },
    }
    return summary


def misses(results: list[dict]) -> dict:
    """Concrete errors, so the report can state them plainly."""
    dept, flag, vague = [], [], []
    for r in results:
        if r["departments"] and not (r["confident"] and r["pred_depts"][0] in r["departments"]):
            dept.append({"id": r["id"], "expected": r["departments"], "got": r["pred_depts"] if r["confident"] else "abstained",
                         "tags": r["tags"]})
        if not r["departments"] and r["confident"]:
            vague.append({"id": r["id"], "got": r["pred_depts"], "tags": r["tags"]})
        t, p = set(r["flags"]), set(r["pred_flags"])
        if t != p:
            flag.append({"id": r["id"], "missed": sorted(t - p), "extra": sorted(p - t), "tags": r["tags"]})
    return {"department_misses": dept, "vague_not_abstained": vague, "flag_errors": flag}
