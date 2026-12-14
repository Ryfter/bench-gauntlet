"""Load and unload models on another machine's LM Studio, over its native API.

The `lms` CLI only reaches this machine (`llm_bench_local.vram`). These calls go to the
target's own URL, so they can only ever affect that machine. All HTTP is done by
the `OpenAIClient` passed in. Needs LM Studio 0.4.0 or later.
"""
from __future__ import annotations

from llm_bench_local import errors
from llm_bench_local.client import OpenAIClient


def loaded(client: OpenAIClient) -> list[str]:
    """Instance ids resident on that machine; empty if it cannot be asked."""
    try:
        payload = client.get_json("/api/v1/models")
    except errors.LLMBenchError:
        return []
    return [instance["id"]
            for model in payload.get("models") or []
            for instance in model.get("loaded_instances") or []
            if instance.get("id")]


def load(client: OpenAIClient, model: str, *, context: int) -> str | None:
    """The new instance id, or None if the model did not load."""
    try:
        reply = client.post_json("/api/v1/models/load",
                                 {"model": model, "context_length": context})
    except errors.LLMBenchError:
        return None
    return reply.get("instance_id") or None


def unload(client: OpenAIClient, instance_id: str) -> bool:
    try:
        client.post_json("/api/v1/models/unload", {"instance_id": instance_id})
    except errors.LLMBenchError:
        return False
    return True
