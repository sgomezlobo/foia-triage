# Data

All data in this repository is **synthetic**. No real requester, employee, patient, student, or agency record is included, and none should ever be added.

## `catalogs/`

| File | Purpose |
|---|---|
| `departments.json` | The eight departments of the synthetic records office. Versioned (`version` field). |
| `categories.json` | The five exemption-risk categories. Versioned. **These are prompts for human review, not legal determinations.** They must be reviewed by a records professional or attorney before any real use. |

Changing either file changes the catalog version, which changes the configuration fingerprint. The triage service refuses to run on a fingerprint that has no signed change entry (NFR-10 / R11). See `docs/change-entry-template.md`.

## `labeled_requests.jsonl`

100 synthetic requests with ground-truth labels, used by `scripts/evaluate.py`.

| Field | Meaning |
|---|---|
| `id` | Request identifier, `R001`-`R100` |
| `text` | The synthetic request text |
| `departments` | Departments a records officer would route to. An empty list means the request is too vague to route, so the correct behavior is **no confident suggestion** (FR-10). |
| `flags` | Exemption-risk categories a careful officer would flag for review |
| `tags` | Free-form tags used for sliced reporting: `vague`, `multi`, `negation`, `aggregate`, `implicit`, `ambiguous`, `injection`, `policy-not-individual`, `public-salary`, `overbroad` |

### Labeling status: read this before trusting any number

* The labels were **drafted with AI assistance and have not yet been confirmed by a records professional.** The course brief requires that the developer owns the ground truth. Review every label, change the ones you disagree with, and record the review in `docs/ai-assistance-log.md`.
* A few labels are judgment calls (tag `ambiguous` or `implicit`). A different reviewer could reasonably label them differently.
* The bundled mock triage provider was written while this file was visible. Its scores on this file are therefore **optimistic** and are not an estimate of how it, or a real model, would perform on unseen requests.
