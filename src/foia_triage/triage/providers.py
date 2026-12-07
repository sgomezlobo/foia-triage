"""AI provider adapters (interface I2 sits above these).

The rest of the system only knows the `Provider` protocol, so a model can be replaced or
switched off without touching routing, review, or release code (design constraint in 5.1).
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Callable, Protocol

from . import mock_rules


class Provider(Protocol):
    model_id: str

    def complete(self, system: str, user: str, timeout: float) -> str:
        """Return the model's raw text reply. Raise on any transport error."""


class MockProvider:
    """Offline, deterministic keyword matcher. Not a language model; see mock_rules.py."""

    model_id = "mock-rules-v1"

    def complete(self, system: str, user: str, timeout: float) -> str:
        return mock_rules.run(user)


class DisabledProvider:
    """Used to simulate or configure an AI outage (FR-11, NFR-12)."""

    model_id = "disabled"

    def complete(self, system: str, user: str, timeout: float) -> str:
        raise ConnectionError("AI provider is disabled")


class AnthropicProvider:
    """Calls the Anthropic Messages API over HTTPS using only the standard library.

    The API key is read from configuration (environment), never from source code.
    Only `system` and `user` (request text + catalogs) are sent; no requester details.
    NOTE: not exercised against the live API in the automated tests; tests use a fake opener.
    """

    API_URL = "https://api.anthropic.com/v1/messages"

    def __init__(self, api_key: str, model: str, opener: Callable = urllib.request.urlopen):
        if not api_key:
            raise ValueError("ANTHROPIC_API_KEY is not set")
        self._key = api_key
        self.model_id = model
        self._open = opener

    def complete(self, system: str, user: str, timeout: float) -> str:
        body = json.dumps(
            {
                "model": self.model_id,
                "max_tokens": 1024,
                "temperature": 0,
                "system": system,
                "messages": [{"role": "user", "content": user}],
            }
        ).encode()
        req = urllib.request.Request(
            self.API_URL,
            data=body,
            method="POST",
            headers={
                "x-api-key": self._key,
                "anthropic-version": "2023-06-01",
                "content-type": "application/json",
            },
        )
        try:
            with self._open(req, timeout=timeout) as resp:
                payload = json.loads(resp.read().decode())
        except urllib.error.HTTPError as exc:
            raise ConnectionError(f"provider HTTP {exc.code}") from None
        parts = [b.get("text", "") for b in payload.get("content", []) if b.get("type") == "text"]
        if not parts:
            raise ValueError("provider returned no text content")
        return "".join(parts)


def make_provider(provider_name: str, model: str, api_key: str) -> Provider:
    name = provider_name.lower()
    if name == "mock":
        return MockProvider()
    if name == "anthropic":
        return AnthropicProvider(api_key, model)
    if name == "disabled":
        return DisabledProvider()
    raise ValueError(f"unknown AI provider {provider_name!r}")
