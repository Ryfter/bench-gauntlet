# Decision: VRAM contention mitigation via box split

**Date:** 2026-06-30  
**Context:** First real scorecard run on a 32GB desktop GPU  
**Problem:** The box runs two serving stacks on the same GPU: LM Studio (port 1234) and Ollama (port 11434). Using `gauntlet orchestrate` (parallel multi-target runner) would load models on both servers simultaneously, risking OOM on 32GB VRAM.

**Decision:** Split the single box into two independent box IDs (`box-a-lms` and `box-a-oll`), both labeled `RTX 5090 desktop`, with `box-a-oll` marked `busy: true`.

**Rationale:**
- `busy: true` defers all cells for a box, allowing clean single-server inference per run
- Box splitting preserves the hardware label (public metadata) while enabling per-server scheduling
- Exclusive loading (one model at a time per server) respects the VRAM budget under load

**Alternative considered:** Mark both boxes non-busy and hope the sequential runner avoids overlap. Rejected: orchestrate parallelizes across targets, guaranteeing simultaneous loads.

**Outcome:** A smoke test (4 models) and a full battery (9 models) both succeeded with the Ollama box deferred and the LM Studio box running exclusively. VRAM safety confirmed.

**Impact:** Unblocks multi-target scorecard runs on systems with shared-GPU serving stacks.
