# Proposal: cost per *result*, not cost per token

**Status:** proposal · raised by Kevin 2026-08-30 · evidence from a live Baton
fleet sweep the same day.

## The gap

`gauntlet/pricing.py` exists but answers one question: *"running this locally
saved $X versus a frontier API."* It is a hardcoded `FRONTIER_PRICING` table
used for savings math. Two things it does not do:

1. **No live prices.** The table is hand-maintained and already drifting.
   OpenRouter publishes exact per-model pricing at `GET /api/v1/models`
   (`pricing.prompt` / `pricing.completion`, USD per token).
2. **No token-efficiency metric.** Quality is scored; *tokens spent reaching
   that quality* is not. A model that is half the price but burns 4x the tokens
   is more expensive, and today's scorecard cannot say so.

## The evidence

Identical trivial prompt ("Reply with exactly: OK-<name>") dispatched across
Baton's fleet, token counts from Baton's own footer:

| provider | model | tokens | wall |
|---|---|---:|---:|
| `grok-cli` | grok-4.5 | **12** | 6s |
| `lm-studio` | qwen3-coder-30b | 23 | 20s |
| `opencode-free` | nemotron-3.5-lightning | 24 | 5s |
| `lm-studio-small` | tulu-3.1-8b-supernova | 52 | 0s |
| `openrouter-free-large` | nemotron-3-ultra-550b | 206 | 8s |
| `openrouter-free` | nemotron-3.5-lightning | 223 | 5s |
| `ollama-local` | devstral:24b | **1154** | 60s |

**A ~96x token spread on identical work.** Most of the tail is reasoning models
spending their budget in `reasoning_content` before emitting four characters —
the same effect that makes them unfit as judges (see `exit-codes-lie.md` L5).
Price-per-token cannot see any of this. Price-per-*result* can.

## Why it matters now

Live OpenRouter pricing, USD per million tokens:

| model | input | output |
|---|---:|---:|
| `z-ai/glm-5.3-flash` | **0.07** | **0.25** |
| `z-ai/glm-5.3` | 1.40 | 4.40 |
| `anthropic/claude-sonnet-4.6` | 3.00 | 15.00 |
| `anthropic/claude-opus-4.8` | 5.00 | 25.00 |

GLM 5.3 Flash is **71x cheaper on input and 100x cheaper on output than Opus
4.8**. At a $10/week ceiling that is ~40M output tokens — far more than a
single operator can spend. The interesting question stops being "can I afford
it" and becomes **"which jobs does it actually match on quality"** — which is
precisely what a gauntlet battery answers.

But that comparison is only honest if it is per-result: if Flash needs 3x the
tokens to reach the same score, its real multiple is ~33x, not 100x.

## Proposed shape

1. **`gauntlet/pricing.py`** — add a live-fetch path for OpenRouter
   (`/api/v1/models`), cached to disk with a TTL, falling back to the static
   table when offline. Keep the existing table as the fallback, not the source.
2. **New scorecard columns** — `tokens_to_result` (completion tokens, minus
   stripped think-tags, per passing case) and `usd_per_passing_case`. Both fall
   out of data already collected; no new dispatches.
3. **Report `reasoning_tokens` separately** where the endpoint returns it, so a
   thinking model's overhead is visible rather than folded into output.
4. **Rank by `usd_per_passing_case`**, not price. That is the number that
   decides routing, and it is the one Baton should consume.

Nothing here needs a new battery — it is instrumentation over runs the harness
already performs.
