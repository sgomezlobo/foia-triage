# FOIA Request Intake Assistant

AI-assisted intake and review support for a public records office. A prototype for **CEN 4010, Principles of Software Engineering** (Florida Atlantic University).

**Repository:** `https://github.com/sgomezlobo/foia-triage`  ·  **Author:** Santiago Gomez Lobo Cesar

## The problem
Records offices receive more requests than they can read. An officer must read each one by hand to decide which department holds the records and whether it touches exempt material (open investigations, personnel files, minors, medical information, security systems). Under Florida's Public Records Act (Chapter 119, F.S.) an unreasonable delay can be treated as a denial. Evidence: a GAO report on FOIA backlogs and reporting on a 1,570-request backlog at FDLE (see the PDF report).

## What this prototype does
1. Takes a request (portal, email, or in person) and logs it with a server-assigned time.
2. Asks an AI component for a **candidate** suggestion: likely department(s) and possible exempt-content language, each with the quoted phrase behind it.
3. Shows the candidate to a records officer, who accepts, edits or rejects it. **Nothing is routed until the officer confirms.**
4. Sends officer-confirmed flagged requests to legal counsel before release.
5. Lets only a named records officer release. The AI cannot route, redact or release.
6. Records every step in an append-only, hash-chained audit log.
7. Falls back to manual triage when the AI is unsure, slow, broken, off, or not signed off.

![Architecture](docs/figures/architecture_implemented.png)

## Quick start
Requires Python 3.11+ (developed and tested on 3.13).

```bash
git clone <your repo url> && cd foia-triage
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt && pip install -e .
cp .env.example .env                                   # then edit the demo password
python -m foia_triage.seed --demo-cases                # demo users, AI sign-off, 10 synthetic requests
python -m foia_triage                                  # http://127.0.0.1:8000
```

Demo accounts (password is `FOIA_DEMO_PASSWORD` from `.env`; **demo only**):

| Username | Role |
|---|---|
| `staff1` | Intake staff (enters in-person requests) |
| `officer1`, `officer2` | Records officer |
| `counsel1` | Legal counsel |
| `supervisor1` | Records supervisor |
| `liaison_police`, `liaison_hr`, `liaison_finance`, `liaison_it_security`, `liaison_public_works`, `liaison_health_services`, `liaison_exec_comms`, `liaison_planning` | Department liaison |

### Demo path (5 minutes)
1. Open `/submit` and submit: *Copy of the internal affairs complaint and investigation file regarding Detective Nguyen.*
2. Sign in as `officer1`. Open the case. Read the AI candidate (highlighted phrase, department, reason). Tick **Human Resources** and **Personnel matter** (things the AI missed) and press *Confirm my edited selection*.
3. Sign in as `liaison_police` and `liaison_hr` in turn and press *Mark records returned*.
4. As `officer1`, press *Finish records review*. The case goes to legal because it carries flags.
5. As `counsel1`, record a legal review.
6. As `officer1`, press *Release*. Read the **History** panel: AI suggestion, human decision, who and when.
7. Exception paths: submit `All records.` (no confident suggestion), or set `FOIA_AI_PROVIDER=disabled` and restart (every case goes to manual triage and the workflow still completes).

Screenshots of this path are in `docs/evidence/screenshots/`.

## Using a real model (optional)
The default AI provider is a **rule-based mock** that works offline. It is not a language model. To use the Anthropic API, put your key in `.env` (never commit it):

```
FOIA_AI_PROVIDER=anthropic
ANTHROPIC_API_KEY=...
FOIA_AI_MODEL=claude-haiku-5-5
```
Then run `python -m foia_triage.seed` again: a new model changes the configuration fingerprint, and the AI stays off until it is signed off (`docs/change-entry-template.md`). The adapter has only been tested with a fake transport, not the live API.

## Configuration
| Variable | Default | Meaning |
|---|---|---|
| `FOIA_DB_PATH` | `var/foia.db` | SQLite file |
| `FOIA_AI_PROVIDER` | `mock` | `mock`, `anthropic`, or `disabled` |
| `FOIA_AI_MODEL` | `claude-haiku-5-5` | Model id for the Anthropic adapter |
| `ANTHROPIC_API_KEY` | empty | Key for the Anthropic adapter |
| `FOIA_AI_TIMEOUT_S` | `30` | Total AI time budget per request |
| `FOIA_INTAKE_KEY` | demo value | Shared secret for the simulated mail gateway (`X-Intake-Key`) |
| `FOIA_DEMO_PASSWORD` | demo value | Password given to demo users by the seed script |
| `FOIA_ATTENTION_HOURS` / `FOIA_OVERDUE_HOURS` | `72` / `120` | Internal attention thresholds, not statutory deadlines |

## Testing and evaluation
```bash
python -m pytest                 # 124 tests, about 2 seconds
python scripts/evaluate.py       # accuracy / flag precision / recall on the 100 labeled requests
python scripts/latency.py 60     # intake-to-suggestion latency over real HTTP
python scripts/walkthrough.py    # optional, needs Playwright: regenerates the screenshots
```
Results are written to `docs/evidence/`. `docs/requirements-traceability.md` maps every requirement to code, tests, and an honest status.

### Current results (mock provider, run on this repo)
| Measure | Observed | Target |
|---|---|---|
| Department accuracy | 86.8% | 85% |
| Flag precision | 86.8% | 70% |
| Flag recall | **84.6%** | 90% (**not met**) |
| Vague requests sent to manual triage | 9 of 9 | n/a |
| Intake-to-suggestion latency (n=60) | median 3 ms, p95 6 ms | under 60 s |

These describe the mock only. It was written while the labeled file was visible, so the scores are optimistic, and the latency excludes any hosted model.

## Project layout
```
src/foia_triage/
  intake.py          C1  intake and validation (G1)
  store.py db.py     C2  case store, SQLite, immutability triggers
  triage/            C3  AI component: prompt, schema check (G2), providers, mock rules
  orchestrator.py    C4  state machine and gates G3, G4, G5 (the only code that changes a case)
  queues.py          C5  queues and simulated liaison notification
  app.py templates/  C6  JSON API and web workbench (G6 role checks)
  monitor.py         C7  elapsed time and attention alerts
  audit.py           C8  append-only, hash-chained audit log
data/                catalogs and the labeled synthetic dataset
tests/               pytest suite (gates, AI boundary, audit, access, HTTP, architecture)
scripts/             evaluate, latency, walkthrough
docs/                architecture, traceability, AI-assistance log, evidence, figures
```
Built on Starlette (the toolkit FastAPI is built on), Jinja2, and SQLite from the standard library, to keep dependencies small.

## Known limitations
* Synthetic office and data. No contact was made with a real records office.
* The AI is a mock by default; no real model has been evaluated. The Anthropic adapter is untested against the live API.
* Flag recall misses the 90% target; implicit language (for example "the shooting on 5th Avenue") is often missed. See `docs/evidence/`.
* Dataset labels are AI-drafted and need review by the author and ideally a records professional (`data/README.md`).
* Exemption categories need legal review. Nothing here is legal advice.
* Personal details typed into the request text are not redacted before the AI sees them.
* Built-in login stands in for an agency identity provider; no TLS; single-process SQLite.
* Records retrieval, redaction, retention scheduling and real notifications are out of scope.
* The readability of AI output for a non-technical reader (NFR-05) has not been tested with a person.

## Data guidance
Use synthetic or explicitly authorized data only. Never commit real requester information, agency records, credentials or keys. See `data/README.md`.

## Contributing, license
See `CONTRIBUTING.md`, `SECURITY.md`. Licensed under the MIT License (`LICENSE`).
