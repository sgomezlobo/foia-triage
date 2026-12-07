"""C3 GenAI Triage Service.

Import boundary (enforced by tests/test_architecture.py): nothing in this package may
import the store, the orchestrator, the database, or the audit log. The AI side of the
system can only return data; it has no way to change a case (NFR-07, R3).
"""
