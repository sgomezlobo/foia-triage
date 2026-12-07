"""C1 Case Intake Service (interface I1, gate G1).

Validates a submission and creates the immutable request record with a server-assigned ID and
timestamp. It can only create new cases. Status and triage are the orchestrator's job.
"""
from __future__ import annotations

from .errors import BadRequest
from .store import CaseStore

CHANNELS = ("portal", "email", "in_person")


class IntakeService:
    def __init__(self, store: CaseStore, max_chars: int):
        self.store = store
        self.max_chars = max_chars

    def validate(self, channel: str, text) -> str:
        if channel not in CHANNELS:
            raise BadRequest(f"Unknown channel. Use one of: {', '.join(CHANNELS)}.")
        if not isinstance(text, str) or not text.strip():
            raise BadRequest("The request text is empty. Please describe the records you want.")
        text = text.strip()
        if len(text) > self.max_chars:
            raise BadRequest(
                f"The request is {len(text):,} characters; the limit is {self.max_chars:,}. Please shorten it."
            )
        if "\x00" in text:
            raise BadRequest("The request text contains unreadable characters.")
        return text

    def create(self, channel: str, text, requester: dict | None, entered_by: int | None) -> tuple[str, str, str]:
        """Return (request_id, received_at, cleaned_text). Any client-supplied time is ignored (R1)."""
        text = self.validate(channel, text)
        requester = requester or {}
        name = (requester.get("name") or "").strip() or None
        email = (requester.get("email") or "").strip() or None
        request_id, received_at = self.store.insert_request(channel, text, entered_by, name, email)
        return request_id, received_at, text
