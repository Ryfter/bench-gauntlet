from __future__ import annotations

from gauntlet.enrich import lmstudio, ollama
from gauntlet.enrich.types import Enricher, ModelMeta

# name -> fetch(base_url, transport=None) -> list[ModelMeta]
REGISTRY = {
    "lmstudio": lmstudio.fetch,
    "ollama": ollama.fetch,
}

__all__ = ["REGISTRY", "Enricher", "ModelMeta"]
