"""C3 GenAI Triage Service (interface I2).

Builds the prompt, calls the provider with a time budget, validates the reply (gate G2),
and returns a *candidate*. It never writes anywhere: persistence and every state change
belong to the orchestrator.

Retry rule (refines R6, see report change CH-8): invalid output is retried once while time
remains; timeouts and transport errors are NOT retried, because a second 30-second wait would
break the 60-second response target (NFR-06).
"""
from __future__ import annotations

import hashlib
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from dataclasses import dataclass

from ..catalogs import Catalogs
from .prompt import PROMPT_VERSION, SYSTEM_PROMPT, build_user_payload
from .providers import Provider
from .schema import Candidate, SchemaError, validate


class TriageFailure(Exception):
    def __init__(self, reason: str, detail: str, attempts: int):
        super().__init__(f"{reason}: {detail}")
        self.reason = reason  # timeout | provider_error | invalid_output
        self.detail = detail
        self.attempts = attempts


@dataclass(frozen=True)
class TriageResult:
    candidate: Candidate
    model_id: str
    prompt_version: str
    department_catalog_version: str
    category_catalog_version: str
    latency_ms: int
    attempts: int


class TriageService:
    def __init__(self, provider: Provider, catalogs: Catalogs, timeout_s: float = 30.0):
        self.provider = provider
        self.catalogs = catalogs
        self.timeout_s = timeout_s
        self._pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="triage")

    @property
    def model_id(self) -> str:
        return self.provider.model_id

    def fingerprint(self) -> str:
        """Identifies the model + prompt + catalogs in use. Must have a signed change entry (NFR-10)."""
        raw = "|".join(
            [self.model_id, PROMPT_VERSION, self.catalogs.department_version, self.catalogs.category_version]
        )
        return hashlib.sha256(raw.encode()).hexdigest()

    def triage(self, request_text: str) -> TriageResult:
        start = time.monotonic()
        deadline = start + self.timeout_s
        user_payload = build_user_payload(request_text, self.catalogs)
        last_error = ""
        for attempt in (1, 2):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TriageFailure("timeout", "time budget used up", attempt - 1)
            future = self._pool.submit(self.provider.complete, SYSTEM_PROMPT, user_payload, remaining)
            try:
                raw = future.result(timeout=remaining)
            except FutureTimeout:
                raise TriageFailure("timeout", f"no reply within {self.timeout_s:g}s", attempt) from None
            except Exception as exc:  # transport / provider failure
                raise TriageFailure("provider_error", f"{type(exc).__name__}: {exc}", attempt) from None
            try:
                candidate = validate(raw, request_text, self.catalogs)
            except SchemaError as exc:
                last_error = str(exc)
                continue
            return TriageResult(
                candidate=candidate,
                model_id=self.model_id,
                prompt_version=PROMPT_VERSION,
                department_catalog_version=self.catalogs.department_version,
                category_catalog_version=self.catalogs.category_version,
                latency_ms=int((time.monotonic() - start) * 1000),
                attempts=attempt,
            )
        raise TriageFailure("invalid_output", last_error, 2)
