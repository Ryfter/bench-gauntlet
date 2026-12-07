"""Shared test utilities — not a test file."""
from __future__ import annotations

import json

import httpx
import pytest

from gauntlet.client import OpenAIClient


def sse(*chunks: str, prompt_tokens: int = 10, completion_tokens: int = 5) -> str:
    """Build a minimal OpenAI-compatible SSE response body for use in MockTransport handlers."""
    lines = []
    for chunk in chunks:
        lines.append("data: " + json.dumps({
            "choices": [{"delta": {"content": chunk}, "finish_reason": None}],
        }))
    lines.append("data: " + json.dumps({
        "choices": [{"delta": {}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": prompt_tokens, "completion_tokens": completion_tokens},
    }))
    lines.append("data: [DONE]")
    return "\n".join(lines) + "\n"


def install_unreachable_client(monkeypatch: pytest.MonkeyPatch) -> None:
    """Force OpenAIClient onto a MockTransport that refuses the connection.

    Default-suite tests must not open a socket. See tests/conftest.py.
    """
    real_init = OpenAIClient.__init__

    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    refused = httpx.MockTransport(handler)

    def _init(
        self: OpenAIClient,
        base_url: str,
        api_key: str | None = None,
        timeout: float = 120.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        real_init(self, base_url, api_key=api_key, timeout=timeout, transport=refused)

    monkeypatch.setattr(OpenAIClient, "__init__", _init)
