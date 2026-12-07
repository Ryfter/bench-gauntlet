"""Embeddings retrieval eval. Embed a small corpus + queries, rank docs by cosine
similarity per query, and score recall@k. Pure math is unit-tested; run_embed_cell
is the only network-touching part."""
from __future__ import annotations

import math

from gauntlet import errors
from gauntlet.models import Cell


def cosine(a: list[float], b: list[float]) -> float:
    if len(a) != len(b):
        raise ValueError(
            f"cosine: embedding lengths differ ({len(a)} vs {len(b)}); "
            "zip(..., strict=True) refuses to truncate a mismatched vector"
        )
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0 or nb == 0:
        return 0.0
    return dot / (na * nb)


def rank_indices(query_vec: list[float], doc_vecs: list[list[float]]) -> list[int]:
    """Doc indices ordered by descending cosine similarity to the query."""
    return sorted(range(len(doc_vecs)),
                  key=lambda i: cosine(query_vec, doc_vecs[i]), reverse=True)


def recall_at_k(rankings: list[list[int]], relevant: list[int], k: int = 1) -> float:
    """Fraction of queries whose relevant doc appears in the top-k ranked docs."""
    if k < 1:
        raise ValueError(f"recall_at_k requires k >= 1, got {k}")
    if len(rankings) != len(relevant):
        raise ValueError(
            f"recall_at_k: rankings ({len(rankings)}) and relevant ({len(relevant)}) "
            "lengths differ; zip(..., strict=True) refuses to drop queries"
        )
    if not rankings:
        return 0.0
    hits = sum(1 for ranked, rel in zip(rankings, relevant, strict=True) if rel in ranked[:k])
    return hits / len(rankings)


def run_embed_cell(
    client,
    model: str,
    target: str | None,
    box: str,
    context: int,
    corpus: list[str],
    queries: list[str],
    relevant: list[int],
    k: int = 1,
) -> Cell:
    """Embed corpus + queries, rank, score recall@k into an `embed` Cell. A transport
    failure yields an errored cell with quality None (never silently 0)."""
    def errored() -> Cell:
        return Cell(model=model, target=target, box=box, context=context,
                    capability="embed", quality=None, pass_rate=None,
                    cases=len(queries), errors=1)

    try:
        doc_vecs = client.embeddings(model=model, inputs=corpus)
        q_vecs = client.embeddings(model=model, inputs=queries)
    except errors.GauntletError:
        return errored()
    if len(doc_vecs) != len(corpus) or len(q_vecs) != len(queries):
        return errored()
    try:
        rankings = [rank_indices(q, doc_vecs) for q in q_vecs]
        recall = recall_at_k(rankings, relevant, k=k)
    except ValueError:
        return errored()
    return Cell(model=model, target=target, box=box, context=context,
                capability="embed", quality=recall, pass_rate=recall,
                cases=len(queries), errors=0)
