# Architecture

![Implemented architecture](figures/architecture_implemented.png)

Case and Workflow Intelligence, as chosen in Assignment 2. The AI sits in one component (C3). A deterministic orchestrator (C4) enforces the gates.

| Gate | Where | Rule |
|---|---|---|
| G1 | `intake.py`, `store.py` | Server assigns ID and time; empty or oversized text rejected |
| G2 | `triage/schema.py` | AI output must match the schema, the catalogs, and quote the request text; otherwise rejected |
| G3 | `orchestrator.submit_decision` | Nothing is routed until the officer confirms |
| G4 | `orchestrator.complete_records_review`, `legal_review` | Officer-confirmed flags send the case to counsel |
| G5 | `orchestrator.release` | Only an officer releases; flagged cases need a recorded legal review |
| G6 | `auth.py`, `orchestrator.can_view`, `app.py` | Authenticated user and role check on every action |

![Case lifecycle](figures/state_lifecycle.png)

Planned diagrams from Assignment 2 are kept in `figures/architecture_planned_A2.png` and `figures/scenario_A2.png`. Figures are regenerated from `figures/*.dot` with Graphviz.

## What is simulated
Liaison notification (a table row), the agency identity provider (built-in login), the mail gateway (shared key header), and records retrieval/redaction (not present).
