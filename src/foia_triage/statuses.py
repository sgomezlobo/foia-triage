"""Case statuses (NFR-04) and the allowed transitions (Figure 3). Used only by the orchestrator (C4)."""

PENDING = "Pending triage"
MANUAL = "Manual triage"
SUGGESTION = "AI suggestion ready"
AWAITING = "Awaiting department response"
RETURNED = "Records returned"
LEGAL = "Pending legal review"
READY = "Ready for release"
RELEASED = "Released"
ESCALATED = "Escalated"

ALL = [PENDING, MANUAL, SUGGESTION, AWAITING, RETURNED, LEGAL, READY, RELEASED, ESCALATED]
OPEN = [s for s in ALL if s != RELEASED]

TRANSITIONS: dict[str, set[str]] = {
    PENDING: {SUGGESTION, MANUAL},
    SUGGESTION: {AWAITING, ESCALATED},
    MANUAL: {AWAITING, ESCALATED},
    ESCALATED: {MANUAL},
    AWAITING: {RETURNED},
    RETURNED: {LEGAL, READY},
    LEGAL: {READY},
    READY: {RELEASED},
    RELEASED: set(),
}

# Which gate guards each transition (documentation + used in audit detail).
GATES = {
    (SUGGESTION, AWAITING): "G3",
    (MANUAL, AWAITING): "G3",
    (RETURNED, LEGAL): "G4",
    (LEGAL, READY): "G4",
    (READY, RELEASED): "G5",
}
