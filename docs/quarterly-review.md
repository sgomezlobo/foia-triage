# Quarterly accuracy review (NFR-09)

Described, not yet operated by any office.

1. Each quarter, the supervisor draws a random sample (suggested: 50 completed requests).
2. For each, compare the AI's top department suggestion (audit event `ai_suggestion_created`) with the officer's final departments (`officer_decision`).
3. Accuracy = matches / sample. Count requests that went to manual triage as misses.
4. If accuracy is below 85%, or flag recall falls below 90%, trigger a model and process review. Any resulting model, prompt or catalog change needs a signed change entry first.
5. Also review requests marked `sampling` (an officer removed an AI flag) to check the removals were justified.
