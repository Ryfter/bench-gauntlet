# ToC adapter wire — 2026-08-23

**Branch:** `WT-bg-toc-wire` (from `feat/codegen-execution-scorer`)
**Files:** `gauntlet/toc_adapter.py`, `gauntlet/runner.py` (`planner=`), `gauntlet/cli.py` (`--planner`)

---

## Decision — opt-in ToC planner, affinity pinned to configured box

| | |
|---|---|
| **Choice** | Hide ToC behind `--planner toc`; default stays `sequencer`. Adapter maps `Box`/`PlannedCell` → ToC types and maps `TocBatch` back to `LoadGroup` so `execute_plan`'s loop does not change. Cells keep configured-box affinity. |
| **Why** | A model profile is bound to a target. Sending it to another box's endpoint is not a schedule, it is a wrong host. Packing, busy-deferral, and critical-first ordering still apply *within* that pin. Cross-box reassignment is the later firefly + wraith2 validation, not this wire. |
| **Rejected** | Making ToC the default (no multi-box wall-clock evidence yet). Dropping affinity so critical cells hop to the strongest box (would call a target that does not serve that model). Emitting `sequence_hints.json` in this slice (contract §2c sidecar is optional; quality must stay untouched). |

**Critical until pipeline economics (#4) supplies weights:** `code-gen` at the run's highest context, or repeatable `--critical-model <id>`.

**Privacy:** adapter tests use box ids (`box-a`/`box-b`) and dummy URLs (`http://a:1`). No IPs, no hostnames. No live firefly run.
