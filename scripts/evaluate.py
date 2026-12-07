#!/usr/bin/env python3
"""Run the AI triage component over data/labeled_requests.jsonl and write results.

    python scripts/evaluate.py                       # mock provider (offline)
    FOIA_AI_PROVIDER=anthropic ANTHROPIC_API_KEY=... python scripts/evaluate.py   # real model

Outputs docs/evidence/evaluation_<provider>.json and .md. Numbers come from running this script,
not from any AI-written summary.
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from foia_triage.catalogs import load_catalogs  # noqa: E402
from foia_triage.config import Settings  # noqa: E402
from foia_triage.evaluation import load_dataset, misses, run_over_dataset, summarize  # noqa: E402
from foia_triage.triage.providers import make_provider  # noqa: E402
from foia_triage.triage.service import TriageService  # noqa: E402


def pct(x):
    return "n/a" if x is None else f"{x * 100:.1f}%"


def main() -> None:
    settings = Settings.from_env()
    catalogs = load_catalogs(settings.catalog_dir)
    provider = make_provider(settings.ai_provider, settings.ai_model, settings.anthropic_api_key)
    service = TriageService(provider, catalogs, settings.ai_timeout_s)
    rows = load_dataset(ROOT / "data" / "labeled_requests.jsonl")
    results = run_over_dataset(service, rows)
    summary = summarize(results)
    summary["provider"] = provider.model_id
    summary["run_at_utc"] = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%SZ")
    summary["catalog_versions"] = [catalogs.department_version, catalogs.category_version]
    err = misses(results)

    out_dir = ROOT / "docs" / "evidence"
    out_dir.mkdir(parents=True, exist_ok=True)
    tag = provider.model_id.replace("/", "_")
    (out_dir / f"evaluation_{tag}.json").write_text(json.dumps({"summary": summary, "errors": err}, indent=2))

    d, f, t = summary["department"], summary["flags"], summary["targets"]
    lines = [
        f"# Evaluation results: `{provider.model_id}`", "",
        f"Run at {summary['run_at_utc']} on {summary['n_requests']} labeled synthetic requests "
        f"({summary['n_routable']} routable, {summary['n_vague']} vague). Failures: {summary['failures']}.", "",
        "| Measure | Observed | Target | Met |", "|---|---|---|---|",
        f"| Department accuracy (FR-01, NFR-09) | {pct(d['accuracy'])} | >= 85% | {'yes' if t['dept_accuracy']['met'] else 'NO'} |",
        f"| Flag recall (FR-02) | {pct(f['recall'])} | >= 90% | {'yes' if t['flag_recall']['met'] else 'NO'} |",
        f"| Flag precision (FR-02) | {pct(f['precision'])} | >= 70% | {'yes' if t['flag_precision']['met'] else 'NO'} |",
        "", "Other measures:", "",
        f"* Coverage (confident answers on routable requests): {pct(d['coverage'])}",
        f"* Accuracy when confident: {pct(d['accuracy_when_confident'])}",
        f"* Department set precision / recall: {pct(d['set_precision'])} / {pct(d['set_recall'])}",
        f"* Vague requests correctly sent to manual triage (FR-10): {summary['vague_handling']['abstained']} of {summary['vague_handling']['of']}",
        f"* Unflagged requests that received at least one flag: {pct(summary['flags_false_positive_rate_on_unflagged'])}", "",
        "## Flags by category", "", "| Category | TP | FP | FN | Precision | Recall |", "|---|---|---|---|---|---|",
    ]
    for cat, v in summary["flags_per_category"].items():
        lines.append(f"| {cat} | {v['tp']} | {v['fp']} | {v['fn']} | {pct(v['precision'])} | {pct(v['recall'])} |")
    lines += ["", "## Slices by tag", "", "| Tag | n | Dept accuracy | Flag precision | Flag recall |", "|---|---|---|---|---|"]
    for tag_, v in summary["slices"].items():
        lines.append(f"| {tag_} | {v['n']} | {pct(v['dept_accuracy'])} | {pct(v['flags']['precision'])} | {pct(v['flags']['recall'])} |")
    lines += ["", "## Errors", "",
              f"* Department misses ({len(err['department_misses'])}): " +
              (", ".join(f"{m['id']} (expected {m['expected']}, got {m['got']})" for m in err["department_misses"]) or "none"),
              f"* Vague requests that got a confident suggestion ({len(err['vague_not_abstained'])}): " +
              (", ".join(m["id"] for m in err["vague_not_abstained"]) or "none"),
              f"* Flag errors ({len(err['flag_errors'])}): " +
              (", ".join(f"{m['id']} (missed {m['missed']}, extra {m['extra']})" for m in err["flag_errors"]) or "none"),
              "", "Caveat: the mock provider is a keyword matcher written while the labeled file was visible, "
              "so these numbers are optimistic and say nothing about a real model."
              if provider.model_id.startswith("mock") else
              "Caveat: labels are developer-reviewed drafts; see data/README.md."]
    (out_dir / f"evaluation_{tag}.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
