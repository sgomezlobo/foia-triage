# Change entry template (NFR-10 / R11)

The triage service computes a **configuration fingerprint** = SHA-256 of
`model id | prompt version | department catalog version | category catalog version`.
Until a change entry exists for the current fingerprint, the AI is switched off and every request goes to manual triage.

Record one entry per change using `Orchestrator.approve_configuration(supervisor, counsel, description)`. It requires a user with the
**supervisor** role and a user with the **legal counsel** role, stores both ids, and writes a `configuration_approved` audit event.

| Field | Fill in |
|---|---|
| What changed (model / prompt / department catalog / category catalog / flagging rules) | |
| Old and new version identifiers | |
| Why | |
| Evaluation re-run (`scripts/evaluate.py`) and result vs targets | |
| Supervisor sign-off (name, date) | |
| Legal counsel sign-off (name, date) | |

`python -m foia_triage.seed` signs off the baseline using the demo supervisor and counsel accounts. That is demo bootstrap only.
