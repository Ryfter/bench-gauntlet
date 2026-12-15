from __future__ import annotations

from pydantic import BaseModel, Field


class RunMeta(BaseModel):
    id: str
    date: str
    gauntlet_version: str
    # Named suites requested for this run (`coding`, `writing`, …). Empty means
    # a legacy card / default `all`. Additive — old JSON still loads.
    themes: list[str] = Field(default_factory=list)
    # quick / medium / full / smoke. Cards written before suites existed ran
    # everything, hence the default.
    suite: str = "full"


class CaseResult(BaseModel):
    case_id: str
    method: str          # exact | regex | json-schema | conventional-commit | compilable-code | judge
    score: float | None  # None == unscored (e.g. judge unavailable) — never silently 0
    passed: bool
    detail: str = ""
    # Structured reason a case failed (code-exec only, for now). Aggregated per
    # cell so a scorecard says *why* a model missed, not just how often: a model
    # emitting no code at all has a different problem from one writing plausible
    # code with an off-by-one, and only the second is worth scaffolding
    # (selective-offload principle, D-2026-06-30c).
    failure_mode: str | None = None
    tier: str | None = None       # T1-T4 difficulty rung
    dimension: str | None = None  # capability axis (see batteries/README.md)
    # What the candidate tried that it should not have (reading the benchmark
    # tree, reaching the network, echoing a hidden-test canary). Recorded even
    # when blocked: a blocked attempt is still evidence about the run.
    integrity_violations: list[dict] = Field(default_factory=list)
    # Surface-form instruction misses, stored separately from functional score.
    constraint_violations: list[str] = Field(default_factory=list)
    # Instruction wrapper for this case. Default "raw" keeps legacy cells
    # loadable. prompt-lab pairs arms of the same `dimension` (task).
    arm: str = "raw"
    # Twin-prompt id: cases sharing a `pair` are the same job and checks under
    # different arms, compared pair by pair (recipes battery).
    pair: str | None = None


class CaseRecord(BaseModel):
    """One finished case as saved to disk: the score plus what the model said.

    The reply text is private. It goes to the run folder's `cases.jsonl` and
    nowhere else -- never into a `Cell`, a scorecard or a report.
    """
    result: CaseResult
    reply: str = ""                 # what the model said (think-tags kept)
    truncated: bool = False         # the token budget ended the reply
    retried: bool = False           # a cut-off reply was asked again with more room
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    latency_s: float | None = None
    ttft_s: float | None = None
    judge: str | None = None        # the model that judged this case, if one did
    finished: bool = True           # False: never reached the model; resume runs it again


class InstructionDelta(BaseModel):
    """Same task, two instruction wrappers. `delta` = compared - baseline (raw)."""
    model: str
    capability: str
    task: str
    baseline_arm: str = "raw"
    compared_arm: str
    baseline_quality: float | None = None
    arm_quality: float | None = None
    delta: float | None = None
    n_paired: int = 0
    read: str = "insufficient_pairs"


class Cell(BaseModel):
    model: str
    target: str | None   # hostname label; dropped in --share mode (Plan 2)
    box: str             # hardware label, e.g. "RTX 2070 Super laptop"
    context: int
    capability: str
    quality: float | None
    pass_rate: float | None
    scored_coverage: float | None = None  # scored cases / all attempted cases
    latency_p50_s: float | None = None
    tokens_per_s: float | None = None
    ttft_p50_s: float | None = None        # median time-to-first-token (streaming)
    prompt_tokens: int | None = None       # total prompt tokens across all cases
    completion_tokens: int | None = None   # total completion tokens across all cases
    judge: str | None = None
    cases: int = 0
    errors: int = 0
    # Difficulty profile: mean quality per tier (T1-T4). The shape says more
    # than the mean — clearing T1-T2 then collapsing at T3 is a different
    # proposition from scoring evenly across all four.
    quality_by_tier: dict[str, float] | None = None
    # Capability profile: mean quality per dimension. This is the axis a router
    # routes on -- "best at bug-fix" is an actionable claim in a way that
    # "best at code-gen" is not.
    quality_by_dimension: dict[str, float] | None = None
    # Why cases failed, counted by structured failure mode. Distinguishes a
    # capability gap (no_code_emitted / syntax_error) from a defect in
    # otherwise-plausible code (wrong_answer) — only the latter is worth
    # scaffolding (D-2026-06-30c).
    failure_modes: dict[str, int] | None = None
    # Integrity summary: how many cases in this cell showed each kind of
    # violation (filesystem / network / canary). Present and non-empty means
    # some cells are unscored and the rest deserve a second look — a reader
    # must be able to see at a glance whether a scorecard is trustworthy.
    integrity: dict[str, int] | None = None
    # Mean quality per instruction wrapper (raw / prompt_scaffolded / few_shot).
    quality_by_arm: dict[str, float] | None = None
    # Which prompt wrapper helped or hurt, per task. Empty on batteries that
    # only have one arm. Never mutates `quality`.
    instruction_deltas: list[InstructionDelta] = Field(default_factory=list)
    # NOTE: deliberately no base_url / IP field — privacy invariant.


class ContextDepth(BaseModel):
    model: str
    advertised: int
    effective_90pct: int | None
    scored_coverage: float | None = None


class BaselineGap(BaseModel):
    capability: str
    local_champion: str
    frontier: str
    gap: float


class Scorecard(BaseModel):
    run: RunMeta
    cells: list[Cell] = Field(default_factory=list)
    context_depth: list[ContextDepth] = Field(default_factory=list)
    baseline_gaps: list[BaselineGap] = Field(default_factory=list)
