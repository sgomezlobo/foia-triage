# Contributing

This is a course prototype, but it is kept in a state where someone else can pick it up.

## Ground rules
1. **Synthetic data only.** Never commit real requester, employee, patient, student or agency records, or any credential or API key. `.env` is git-ignored; use `.env.example` for new settings.
2. **Human authority is not negotiable.** Do not add any path that routes, redacts, or releases without a recorded human action. `tests/test_architecture.py` fails if the AI package can reach state-changing code or if anything but the orchestrator changes a case.
3. **Gate logic needs tests first.** Anything touching G1-G6, the state machine, or the audit log needs a test that fails without the change.
4. **AI-generated code is a candidate.** Read it, run it, and note material AI help in `docs/ai-assistance-log.md`.
5. **Changing the model, prompt, or catalogs** changes the configuration fingerprint. The AI stays off until a supervisor and counsel sign it off (see `docs/change-entry-template.md`).

## Workflow
```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt && pip install -e .
python -m pytest              # must pass
python scripts/evaluate.py    # if you touched triage code, compare with docs/evidence/
```
Use small commits with messages that say why (`Block release when flag exists without legal review`, not `fix`). Open a pull request using the template; CI runs the tests.

## Updating the labeled dataset
Edit `data/labeled_requests.jsonl`, keep ids unique, and record who reviewed labels. Do not tune triage rules against the same file and then report its scores as if they were held-out results.
