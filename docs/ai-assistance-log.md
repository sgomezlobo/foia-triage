# Record of AI assistance

The author is responsible for the problem definition, requirements, architecture, design, and submitted work. AI (Claude) assisted as described.

| Area | What AI produced | How it was verified | Status / open item |
|---|---|---|---|
| Implementation | First draft of all modules in `src/foia_triage/`, templates, scripts | 124 automated tests; deliberate-breakage checks (9 mutations, each caught by a test); manual walkthrough with screenshots | Author must read the code. Gate logic (`orchestrator.py`) deserves line-by-line review. |
| Tests | First draft of the test suite | Each test passes, and the mutation checks showed the key ones fail when the protected behavior is removed | Add tests for any behavior you change |
| Labeled dataset | 100 synthetic requests with draft labels | Schema test only | **Labels are drafts. The author (ideally with a records professional) must review every label.** Update this row when done. |
| Mock AI provider | Keyword rules | Evaluation script | Written while the labeled file was visible, so its scores are optimistic. Not a language model. |
| Anthropic adapter | HTTP client using the standard library | Unit tests with a fake transport only | **Never run against the live API.** Try it with your own key before relying on it. |
| Legal categories | Five exemption-risk categories | None beyond plausibility | Must be checked against Chapter 119, F.S. by a records professional or attorney |
| Documentation | README, report, traceability table | Traceability test checks every cited test exists | Read and edit in your own words |

Rejected or revised AI output: none recorded yet. Add entries as you review (for example, rules you changed, tests you rewrote).
