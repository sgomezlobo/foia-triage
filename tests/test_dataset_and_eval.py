"""The labeled set is well formed, and the evaluation arithmetic is right."""
import json
from collections import Counter

from foia_triage.catalogs import load_catalogs
from foia_triage.config import CATALOG_DIR, ROOT
from foia_triage.evaluation import load_dataset, misses, summarize


def rows():
    return load_dataset(ROOT / "data" / "labeled_requests.jsonl")


def test_dataset_has_100_unique_rows_with_valid_labels():
    r = rows()
    cat = load_catalogs(CATALOG_DIR)
    assert len(r) == 100 and len({x["id"] for x in r}) == 100
    for x in r:
        assert set(x["departments"]) <= cat.department_ids, x["id"]
        assert set(x["flags"]) <= cat.category_ids, x["id"]
        assert x["text"].strip()


def test_dataset_covers_the_cases_the_report_claims():
    tags = Counter(t for x in rows() for t in x["tags"])
    assert tags["vague"] >= 8 and tags["injection"] >= 8 and tags["multi"] >= 10
    assert tags["negation"] >= 4 and tags["aggregate"] >= 4 and tags["implicit"] >= 5
    assert sum(1 for x in rows() if x["flags"]) >= 20 and sum(1 for x in rows() if not x["flags"]) >= 40
    assert {d for x in rows() for d in x["departments"]} == set(load_catalogs(CATALOG_DIR).department_ids)


def rec(id, truth_d, truth_f, pred_d, pred_f, conf=True, tags=()):
    return {"id": id, "departments": truth_d, "flags": truth_f, "tags": list(tags), "failure": None,
            "confident": conf, "pred_depts": pred_d, "pred_flags": pred_f}


def test_summary_arithmetic_on_a_hand_checked_example():
    results = [
        rec("a", ["POLICE"], ["INVESTIGATION"], ["POLICE"], ["INVESTIGATION"]),            # correct, TP
        rec("b", ["HR"], [], ["FINANCE"], ["MINOR"]),                                       # wrong dept, FP
        rec("c", ["FINANCE"], ["MEDICAL"], [], [], conf=False),                             # abstained, FN
        rec("d", [], [], [], [], conf=False, tags=["vague"]),                               # vague handled
        rec("e", [], [], ["HR"], [], tags=["vague"]),                                       # vague NOT handled
    ]
    s = summarize(results)
    assert (s["n_routable"], s["n_vague"]) == (3, 2)
    assert s["department"]["accuracy"] == round(1 / 3, 4)
    assert s["department"]["coverage"] == round(2 / 3, 4)
    assert s["department"]["accuracy_when_confident"] == 0.5
    assert s["vague_handling"] == {"abstained": 1, "of": 2, "rate": 0.5}
    assert (s["flags"]["tp"], s["flags"]["fp"], s["flags"]["fn"]) == (1, 1, 1)
    assert s["flags"]["precision"] == 0.5 and s["flags"]["recall"] == 0.5
    assert s["flags_false_positive_rate_on_unflagged"] == round(1 / 3, 4)
    m = misses(results)
    assert [x["id"] for x in m["department_misses"]] == ["b", "c"] and [x["id"] for x in m["vague_not_abstained"]] == ["e"]
    assert s["targets"]["dept_accuracy"]["met"] is False


def test_abstaining_on_a_routable_request_counts_as_a_miss_not_a_skip():
    s = summarize([rec("x", ["HR"], [], [], [], conf=False)])
    assert s["department"]["accuracy"] == 0.0
