# llm-bench-local — agent guide

This is a **standalone** app: it autonomously benchmarks local LLMs and emits a
scorecard. Routers consume its scorecard, but it has **no
dependency on any other repo**. All design and decisions live in this repo — do not
reference or write to any external knowledge base.

Read **[AGENTS.md](../AGENTS.md)** for the full agent guide and invariants (privacy /
no committed IPs, the single `OpenAIClient` HTTP boundary, resource safety, scoring
honesty). Architecture decisions: **[docs/decisions.md](../docs/decisions.md)**.
Build history: **[CHANGELOG.md](../CHANGELOG.md)**.
