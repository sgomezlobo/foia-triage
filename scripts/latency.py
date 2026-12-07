#!/usr/bin/env python3
"""Measure intake-to-suggestion latency over real HTTP (NFR-06).

    python scripts/latency.py [N]          # default N=60 requests, mock provider unless FOIA_AI_PROVIDER is set

For each request: time from POST /api/requests to the moment the case leaves 'Pending triage'
(i.e. a suggestion is ready, or the case fell back to Manual triage). The target is 60 seconds.

With the mock provider this measures the prototype's own overhead (HTTP, database, validation,
audit), NOT how long a hosted model takes. Run with FOIA_AI_PROVIDER=anthropic to include that.
"""
from __future__ import annotations

import json
import statistics
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

import foia_triage.auth  # noqa: E402
from foia_triage.app import create_app  # noqa: E402
from foia_triage.config import Settings  # noqa: E402
from foia_triage.evaluation import load_dataset  # noqa: E402
from foia_triage.seed import approve_current_configuration, seed_users  # noqa: E402
from foia_triage.services import build_services  # noqa: E402
from livesrv import Client, LiveServer  # noqa: E402


def main() -> None:
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 60
    foia_triage.auth.PBKDF2_ITERATIONS = 1000   # speed only; irrelevant to what is measured
    settings = Settings.from_env()
    settings.demo_password = "latency-run"
    svc = build_services(settings, db_path=":memory:")
    seed_users(svc)
    approve_current_configuration(svc)
    rows = load_dataset(ROOT / "data" / "labeled_requests.jsonl")
    texts = [rows[i % len(rows)]["text"] for i in range(n)]

    samples = []
    with LiveServer(create_app(svc, run_monitor_thread=False)) as srv:
        c = Client(srv.base)
        o = Client(srv.base)
        o.token = o.json("POST", "/api/login", {"username": "officer1", "password": "latency-run"})[1]["token"]
        for text in texts:
            t0 = time.perf_counter()
            _, out = c.json("POST", "/api/requests", {"channel": "portal", "text": text})
            rid = out["request_id"]
            while True:
                _, v = o.json("GET", f"/api/requests/{rid}")
                if v["status"] != "Pending triage":
                    break
                time.sleep(0.002)
            samples.append((time.perf_counter() - t0) * 1000)
            final = v["status"]

    samples.sort()
    p = lambda q: samples[min(len(samples) - 1, int(round(q * (len(samples) - 1))))]
    result = {
        "n": n, "provider": svc.triage.model_id,
        "run_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%SZ"),
        "median_ms": round(statistics.median(samples), 1), "p95_ms": round(p(0.95), 1),
        "max_ms": round(max(samples), 1), "min_ms": round(min(samples), 1),
        "target_ms": 60_000, "target_met": max(samples) < 60_000,
        "note": "Mock provider: measures prototype overhead only, not hosted-model latency."
                if svc.triage.model_id.startswith("mock") else "Includes real provider latency.",
    }
    out_dir = ROOT / "docs" / "evidence"
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / f"latency_{svc.triage.model_id}.json").write_text(json.dumps(result, indent=2))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
