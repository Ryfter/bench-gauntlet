"""Run orchestration. Owns a run directory (`scorecards/<run-id>/`) with an
append-only `cells.jsonl` (one completed Cell per line) + `meta.json`. Drives the
OpenAIClient through each cell's cases, scores with the `scoring` package, and
checkpoints immediately so `--resume` loses at most the in-flight cell. The run
NEVER aborts: unreachable / load-fail / busy become typed cell outcomes."""
from __future__ import annotations

import json
import os
import re
import statistics
import sys
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from llm_bench_local import errors, integrity, legacy, lms_http, persist, vram
from llm_bench_local.config import machine_of
from llm_bench_local.models import CaseRecord, CaseResult, Cell, RunMeta, Scorecard
from llm_bench_local.runstatus import RunStatus, clear_status, now_iso, write_status
from llm_bench_local.scorecard import aggregate_cell
from llm_bench_local.scoring import NEEDS_JUDGE, score_case
from llm_bench_local.scoring.judge import score_with_judge, select_judge
from llm_bench_local.sequencer import model_family as _model_family
from llm_bench_local.sequencer import plan_run

if TYPE_CHECKING:
    from llm_bench_local.battery import Battery, Case
    from llm_bench_local.client import ChatResult, OpenAIClient
    from llm_bench_local.config import LLMBenchConfig

_THINK_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
_REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
_SAFE_RUN_COMPONENT_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}\Z")


def _default_run_base() -> Path:
    if os.name == "nt":
        return Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support"
    return Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))


def private_run_root() -> Path:
    """OS-private home for raw target-bearing run ledgers.

    ``scorecards/`` remains an intentional export location, not a checkpoint
    store. Tests and managed deployments may override this root explicitly.
    """
    configured = legacy.env("PRIVATE_RUN_ROOT")
    if configured:
        return Path(configured).expanduser()
    return _default_run_base() / legacy.RUN_DIR / "runs"


def legacy_run_root() -> Path | None:
    """Where runs lived before 0.8.0. None when the run folder was chosen explicitly."""
    if legacy.env("PRIVATE_RUN_ROOT"):
        return None
    return _default_run_base() / legacy.OLD_RUN_DIR / "runs"


def validate_run_component(value: str) -> str:
    """Accept one portable, non-traversing run-path component."""
    if not isinstance(value, str) or not _SAFE_RUN_COMPONENT_RE.fullmatch(value):
        raise errors.LLMBenchError(
            "run identifiers must be a safe run id using only ASCII letters, "
            "digits, dot, underscore, or hyphen"
        )
    return value


class RunPaths:
    def __init__(self, root: str | Path, *, confinement_root: str | Path | None = None) -> None:
        self.root = Path(root)
        self._confinement_root = (Path(confinement_root)
                                  if confinement_root is not None else None)
        self.cells = self.root / "cells.jsonl"
        self.cases = self.root / "cases.jsonl"
        self.meta = self.root / "meta.json"

    @classmethod
    def for_run_id(
        cls,
        run_id: str,
        *,
        namespace: str | None = None,
        private_root: str | Path | None = None,
    ) -> RunPaths:
        run = validate_run_component(run_id)
        if private_root is not None:
            base = Path(private_root)
        else:
            base = globals()["private_run_root"]()
            old = globals()["legacy_run_root"]()
            # A run started before the rename resumes where it is.
            if old is not None and not (base / run).exists() and (old / run).is_dir():
                base = old
        root = base / run
        if namespace is not None:
            root = root / validate_run_component(namespace)
        return cls(root, confinement_root=base)

    def ensure(self) -> None:
        resolved = self.root.expanduser().resolve()
        if resolved == _REPOSITORY_ROOT or resolved.is_relative_to(_REPOSITORY_ROOT):
            raise errors.LLMBenchError(
                "refusing to store private run data inside the tracked repository"
            )
        if self._confinement_root is not None:
            boundary = self._confinement_root.expanduser().resolve()
            if resolved == boundary or not resolved.is_relative_to(boundary):
                raise errors.LLMBenchError(
                    "refusing a ledger path outside the dedicated private run root"
                )
        self.root = resolved
        self.cells = self.root / "cells.jsonl"
        self.cases = self.root / "cases.jsonl"
        self.meta = self.root / "meta.json"
        if self._confinement_root is not None:
            for ledger in (self.cells, self.cases, self.meta):
                if not ledger.resolve().is_relative_to(boundary):
                    raise errors.LLMBenchError(
                        "refusing a ledger path outside the dedicated private run root"
                    )
        self.root.mkdir(parents=True, exist_ok=True)


def cell_key(cell: Cell) -> tuple[str | None, str, int, str]:
    return (cell.target, cell.model, cell.context, cell.capability)


def _cell_row_key(row: dict) -> tuple:
    return (row.get("target"), row.get("model"), row.get("context"), row.get("capability"))


def _case_row_key(row: dict) -> tuple:
    return (row.get("model"), row.get("target"), row.get("context"),
            row.get("capability"), row.get("case_id"))


def append_cell(paths: RunPaths, cell: Cell) -> None:
    persist.upsert_jsonl(paths.cells, [json.loads(cell.model_dump_json())], _cell_row_key)


# Failures that a mid-sentence cut is a sufficient explanation for. Anything
# else -- the code ran and was wrong, it hung, it reached for the answers --
# happened before the budget mattered and keeps its result.
_TRUNCATION_EXCUSES = frozenset({"no_code_emitted", "syntax_error", "no_recipe"})
_TRUNCATION_METHODS = frozenset({
    "exact", "regex", "json-schema", "conventional-commit", "compilable-code",
})


def attribute_truncation(result: CaseResult, *, truncated: bool) -> CaseResult:
    """Re-attribute a failure that the token budget, not the model, caused.

    A reasoning model can spend its entire budget thinking and be cut off before
    writing a line. Scored naively that is `no_code_emitted` at 0.0 -- the
    benchmark measuring its own configuration and reporting it as a property of
    the model. We cannot tell whether it could not do the task or was not
    allowed to finish, so the honest answer is `unscored` (scoring-honesty
    invariant: never silently 0).

    This does not soften a real failure: a model that emits prose *within* its
    budget genuinely failed, and a `wrong_answer` ran to completion, so the
    defect in it is real regardless of what was cut off afterwards.
    """
    if not truncated:
        return result
    if result.passed or result.score == 1.0:
        return result
    truncated_failure = (
        result.failure_mode in _TRUNCATION_EXCUSES
        or result.method in _TRUNCATION_METHODS
    )
    if not truncated_failure:
        return result
    prior = result.failure_mode or result.method
    return result.model_copy(update={
        "score": None,
        "passed": False,
        "failure_mode": "truncated",
        "detail": f"unscored: reply truncated by the token budget ({prior})",
    })


_DEAD_ENDPOINT_HINT = (
    "unscored: target not serving when the run reached it. If this is LM Studio, "
    "opening the desktop app stops its headless server (`lms server start`)."
)


def _unreachable_cell(*, model: str, target: str, box: str, context: int,
                      battery: Battery) -> Cell:
    """A cell for a target that was not serving, without calling it case by case.

    Recorded rather than skipped so the gap is visible in the scorecard, and
    `unscored` rather than 0.0 because a dead endpoint says nothing whatever
    about the model. Building it up front also avoids the failure mode this
    exists to prevent: hammering a refused port once per case and calling the
    result a measurement.
    """
    results = [CaseResult(case_id=case.id, method=case.scoring, score=None,
                          passed=False, detail=_DEAD_ENDPOINT_HINT)
               for case in battery.cases]
    return aggregate_cell(model=model, target=target, box=box, context=context,
                          capability=battery.capability, results=results,
                          errors=len(results))


def _load_failed_cell(*, model: str, target: str, box: str, context: int,
                      battery: Battery) -> Cell:
    results = [CaseResult(
        case_id=case.id, method=case.scoring, score=None, passed=False,
        detail="unscored: requested model profile failed to load",
        failure_mode="load_error", tier=case.tier, dimension=case.dimension, arm=case.arm,
    ) for case in battery.cases]
    return aggregate_cell(model=model, target=target, box=box, context=context,
                          capability=battery.capability, results=results,
                          errors=len(results))


def _case_heartbeat(status_path, status: RunStatus | None):
    """A per-case tick for the run indicator, or None when nothing is watching.

    Cheap by design -- one small file rewrite per case -- because the
    alternative is an indicator that sits unchanged for the hours a single
    108-case cell can take, which is indistinguishable from a hung run.
    """
    if not status_path or status is None:
        return None

    def tick(done: int, total: int) -> None:
        status.cases_done = done
        status.cases_total = total
        write_status(status_path, status)

    return tick


def append_case_record(
    paths: RunPaths,
    *,
    model: str,
    target: str | None,
    context: int,
    capability: str,
    record: CaseRecord,
) -> None:
    """Save one finished case the moment it finishes.

    A cell is a summary, and a summary can only answer the questions it was
    designed for; a full fleet run costs hours of GPU time, so the per-case
    detail is kept, reply text included. `cases.jsonl` is private to the run
    folder. Rows are appended, never rewritten: the latest row for a case wins
    when read. `score` stays `None` for unscored cases; it must never reach
    disk as 0.0.
    """
    r = record.result
    persist.append_jsonl(paths.cases, {
        "model": model, "target": target, "context": context,
        "capability": capability, "case_id": r.case_id,
        "tier": r.tier, "dimension": r.dimension, "arm": r.arm,
        "score": r.score, "passed": r.passed,
        "failure_mode": r.failure_mode,
        # Only twin-prompt cases carry `pair`; other rows keep their old shape.
        **({"pair": r.pair} if r.pair else {}),
        "method": r.method, "detail": r.detail,
        "integrity_violations": r.integrity_violations,
        "constraint_violations": r.constraint_violations,
        "reply": record.reply, "truncated": record.truncated,
        "retried": record.retried,
        "prompt_tokens": record.prompt_tokens,
        "completion_tokens": record.completion_tokens,
        "latency_s": record.latency_s, "ttft_s": record.ttft_s,
        "judge": record.judge, "finished": record.finished,
    })


def read_case_records(
    paths: RunPaths,
    *,
    model: str,
    target: str | None,
    context: int,
    capability: str,
) -> dict[str, CaseRecord]:
    """The finished cases already saved for one profile and battery, by case id.

    Rows from before per-case saving have no `finished` field and no reply or
    timing, so they are ignored; a torn last line is skipped by the reader.
    """
    rows = [row for row in persist.read_jsonl_objects(paths.cases)
            if (row.get("model"), row.get("target"), row.get("context"),
                row.get("capability")) == (model, target, context, capability)]
    out: dict[str, CaseRecord] = {}
    for row in persist.latest_by_key(rows, lambda row: row.get("case_id")):
        if row.get("finished") is not True:
            continue
        try:
            result = CaseResult(
                case_id=row["case_id"], method=row.get("method") or "exact",
                score=row.get("score"), passed=bool(row.get("passed")),
                detail=row.get("detail") or "", failure_mode=row.get("failure_mode"),
                tier=row.get("tier"), dimension=row.get("dimension"),
                arm=row.get("arm") or "raw", pair=row.get("pair"),
                integrity_violations=row.get("integrity_violations") or [],
                constraint_violations=row.get("constraint_violations") or [],
            )
            out[result.case_id] = CaseRecord(
                result=result, reply=row.get("reply") or "",
                truncated=bool(row.get("truncated")), retried=bool(row.get("retried")),
                prompt_tokens=row.get("prompt_tokens"),
                completion_tokens=row.get("completion_tokens"),
                latency_s=row.get("latency_s"), ttft_s=row.get("ttft_s"),
                judge=row.get("judge"),
            )
        except (KeyError, ValueError, TypeError):
            continue
    return out


def read_completed(paths: RunPaths) -> set[tuple]:
    done: set[tuple] = set()
    for row in persist.read_jsonl_objects(paths.cells):
        try:
            done.add(cell_key(Cell.model_validate(row)))
        except (ValueError, TypeError):
            continue
    return done


def write_meta(paths: RunPaths, run: RunMeta) -> None:
    persist.atomic_write_text(paths.meta, run.model_dump_json(indent=2))


def load_prompt(case: Case, base_dir) -> str:
    """Read the case prompt from disk. A case with no prompt_file has an empty prompt."""
    if not case.prompt_file:
        return ""
    return (Path(base_dir) / case.prompt_file).read_text(encoding="utf-8")


def run_cell(
    client: OpenAIClient,
    model: str,
    target: str | None,
    box: str,
    context: int,
    battery: Battery,
    base_dir,
    judge_pool: list[tuple[str, str]] | None = None,
    case_sink: Callable[[CaseRecord], None] | None = None,
    on_case: Callable[[int, int], None] | None = None,
    resumed: dict[str, CaseRecord] | None = None,
) -> Cell:
    """Fire every case of one battery against one loaded profile, score, and
    aggregate into a Cell. Per-case transport failures are counted as errors and
    never raised — the run must continue (design error taxonomy)."""
    results: list[CaseResult] = []
    latencies: list[float] = []
    ttfts: list[float] = []
    total_prompt_tokens = 0
    total_completion_tokens = 0
    error_count = 0
    judge_used: str | None = None
    resumed = resumed or {}

    def take(record: CaseRecord, *, fresh: bool) -> None:
        """Count one finished case in the cell; save it if it is new."""
        nonlocal total_prompt_tokens, total_completion_tokens, judge_used
        results.append(record.result)
        if record.latency_s is not None:
            latencies.append(record.latency_s)
        if record.ttft_s is not None:
            ttfts.append(record.ttft_s)
        total_prompt_tokens += record.prompt_tokens or 0
        total_completion_tokens += record.completion_tokens or 0
        judge_used = record.judge or judge_used
        if fresh and case_sink is not None:
            case_sink(record)

    def unscored(case: Case, detail: str, *, method: str | None = None,
                 failure_mode: str | None = None,
                 integrity: list[dict] | None = None) -> CaseResult:
        return CaseResult(
            case_id=case.id, method=method or case.scoring, score=None, passed=False,
            detail=detail, failure_mode=failure_mode, tier=case.tier,
            dimension=case.dimension, arm=case.arm,
            integrity_violations=integrity or [])

    total_cases = len(battery.cases)
    for index, case in enumerate(battery.cases):
        if on_case is not None:
            on_case(index, total_cases)
        if case.id in resumed:
            take(resumed[case.id], fresh=False)
            continue
        prompt = load_prompt(case, base_dir)
        hidden_file = (case.tests_file if case.scoring == "code-exec"
                       else case.checks_file if case.scoring == "recipe-checks"
                       else None)
        if hidden_file:
            hidden_path = Path(base_dir) / hidden_file
            try:
                hidden_material = hidden_path.read_text(encoding="utf-8")
            except OSError:
                hidden_material = None
            if hidden_material is not None:
                integrity.assert_no_prompt_leak(
                    prompt, hidden_material, case_id=case.id,
                    dimension=case.dimension,
                )
        try:
            reply = client.chat(model=model, prompt=prompt,
                                max_tokens=battery.max_tokens)
        except integrity.IntegrityError:
            take(CaseRecord(result=unscored(
                case, "unscored: response used server-side tools",
                failure_mode="integrity_violation",
                integrity=[{"kind": "tool_use", "detail": "response"}])), fresh=True)
            continue
        except errors.LLMBenchError as exc:
            # Transport/load failure: count the error AND record the case as an
            # unscored failure so it still counts toward `cases` (never silently 0).
            # Not `finished`: a resume asks the model again.
            error_count += 1
            take(CaseRecord(result=unscored(case, f"errored: {exc}"),
                            finished=False), fresh=True)
            continue

        def record_of(result: CaseResult, *, judge: str | None = None,
                      reply: ChatResult = reply, retried: bool = False) -> CaseRecord:
            return CaseRecord(
                result=result, reply=reply.text, truncated=reply.truncated,
                retried=retried,
                prompt_tokens=reply.prompt_tokens or None,
                completion_tokens=reply.completion_tokens or None,
                latency_s=reply.latency_s, ttft_s=reply.ttft_s, judge=judge)

        # Strip think-tags so deterministic scorers see only the final answer.
        # Thinking models wrap chain-of-thought in <think>…</think>; leaving it
        # in causes compilation failures, commit-format mismatches, and bad JSON parses.
        scored_text = _THINK_RE.sub("", reply.text).strip()

        result = score_case(case, scored_text, base_dir=base_dir)
        if result is NEEDS_JUDGE:
            judge = select_judge(judge_pool or [], target_family=_model_family(model))
            if judge is None:
                take(record_of(unscored(case, "unscored: no eligible judge",
                                        method="judge")), fresh=True)
                continue
            try:
                judged = score_with_judge(client, judge_model=judge,
                                          rubric=case.rubric or "", output=scored_text,
                                          case_id=case.id)
            except integrity.IntegrityError:
                judged = unscored(
                    case, "unscored: judge response used server-side tools",
                    method="judge", failure_mode="integrity_violation",
                    integrity=[{"kind": "tool_use", "detail": "judge response"}])
            except errors.LLMBenchError:
                error_count += 1
                judged = unscored(case, "unscored: judge transport or load failure",
                                  method="judge", failure_mode="transport_error")
            take(record_of(judged, judge=judge), fresh=True)
        else:
            result.case_id = case.id
            outcome = attribute_truncation(result, truncated=reply.truncated)
            retried = False
            if reply.truncated and outcome is not result:
                # The budget, not the model, may have caused this failure. Ask
                # once more with twice the room before leaving it unscored.
                try:
                    second = client.chat(model=model, prompt=prompt,
                                         max_tokens=battery.max_tokens * 2)
                except (integrity.IntegrityError, errors.LLMBenchError):
                    second = None  # keep the first outcome: unscored, counted
                if second is not None:
                    retried = True
                    again = score_case(case, _THINK_RE.sub("", second.text).strip(),
                                       base_dir=base_dir)
                    assert again is not NEEDS_JUDGE  # same case, same scoring method
                    again.case_id = case.id
                    outcome = attribute_truncation(again, truncated=second.truncated)
                    reply = second.model_copy(update={
                        "latency_s": reply.latency_s + second.latency_s,
                        "prompt_tokens": ((reply.prompt_tokens or 0)
                                          + (second.prompt_tokens or 0)) or None,
                        "completion_tokens": ((reply.completion_tokens or 0)
                                              + (second.completion_tokens or 0)) or None,
                    })
            take(record_of(outcome, reply=reply, retried=retried), fresh=True)

    p50 = statistics.median(latencies) if latencies else None
    ttft_p50 = statistics.median(ttfts) if ttfts else None
    total_latency = sum(latencies)
    tps = (total_completion_tokens / total_latency) if total_completion_tokens and total_latency else None

    cell = aggregate_cell(model=model, target=target, box=box, context=context,
                          capability=battery.capability, results=results,
                          latency_p50_s=p50, tokens_per_s=tps,
                          ttft_p50_s=ttft_p50,
                          prompt_tokens=total_prompt_tokens or None,
                          completion_tokens=total_completion_tokens or None,
                          errors=error_count)
    cell.judge = judge_used
    return cell


def _judge_pool_for(config: LLMBenchConfig, target_name: str) -> list[tuple[str, str]]:
    """Other models configured on the same target, as (model_id, family) — the
    candidate judges for a cell on that target (cross-target judging is future work)."""
    return [(p.id, _model_family(p.id)) for p in config.models
            if p.target == target_name and p.judge]


_PLANNERS = frozenset({"sequencer", "toc"})


def _manager(config: LLMBenchConfig, target_name: str) -> str | None:
    """How models are loaded and unloaded for a target.

    `ollama`: the server loads on first request; stopped with the ollama CLI.
    `lms`: LM Studio on this machine, through the `lms` CLI.
    `lms-http`: LM Studio on another machine, through its own API.
    None: another machine of unknown type, which is left alone.
    """
    target = config.target_by_name(target_name)
    if target is None:
        return None
    if target.enrich == "ollama":
        return "ollama"
    if machine_of(target.base_url) == "localhost":
        return "lms"
    return "lms-http" if target.enrich == "lmstudio" else None


def _ollama_host(config: LLMBenchConfig, target_name: str) -> str | None:
    """None for an Ollama server on this machine, else its URL."""
    target = config.target_by_name(target_name)
    assert target is not None
    if machine_of(target.base_url) == "localhost":
        return None
    parts = urlsplit(target.base_url)
    return f"{parts.scheme}://{parts.netloc}"


def _clear_cards(config: LLMBenchConfig, target_names: list[str],
                 client_for: Callable[[str], Any]) -> None:
    """Empty the card on every machine this plan will use, through every server
    configured there, and touch no other machine."""
    machines = set()
    for name in target_names:
        target = config.target_by_name(name)
        if target is not None:
            machines.add(machine_of(target.base_url))
    ollama_hosts: set[str | None] = set()
    if "localhost" in machines:
        vram.unload_all_local()
        ollama_hosts.add(None)   # Ollama may be holding a model beside LM Studio
    for target in config.targets:
        if machine_of(target.base_url) not in machines:
            continue
        manager = _manager(config, target.name)
        if manager == "ollama":
            ollama_hosts.add(_ollama_host(config, target.name))
        elif manager == "lms-http":
            client = client_for(target.name)
            for instance in lms_http.loaded(client):
                lms_http.unload(client, instance)
    for host in sorted(ollama_hosts, key=str):
        for model in vram.ollama_loaded(host) or []:
            vram.ollama_stop(model, host)


def execute_plan(
    config: LLMBenchConfig,
    batteries,
    paths: RunPaths,
    base_dir,
    client_factory,
    footprints: dict[str, int] | None = None,
    only_models: list[str] | None = None,
    resume: bool = False,
    status_path: str | Path | None = None,
    release_gpu: bool = True,
    exclusive_vram: bool = True,
    is_busy: Callable[[str], bool] | None = None,
    planner: str = "sequencer",
    critical_models: list[str] | None = None,
) -> list[Cell]:
    """Drive the sequenced plan to completion. Opens one client per target (lazily,
    via client_factory), runs each cell, and appends it to cells.jsonl immediately.
    Deferred (busy) cells are skipped; nothing aborts the run.

    `planner` is `sequencer` (default, profile-outer) or `toc` (ToC placement).
    ToC is opt-in until multi-box wall-clock validation; it does not change
    Cell.quality.
    """
    if planner not in _PLANNERS:
        raise ValueError(
            f"Unknown planner {planner!r}. Choose 'sequencer' (default) or 'toc'."
        )
    paths.ensure()
    done = read_completed(paths) if resume else set()
    if planner == "toc":
        from llm_bench_local.toc_adapter import plan_toc_run
        plan = plan_toc_run(
            config, batteries, footprints=footprints, only_models=only_models,
            critical_models=critical_models,
        )
    else:
        plan = plan_run(config, batteries, footprints=footprints, only_models=only_models)
    battery_by_cap = {b.capability: b for b in batteries}

    total_cells = sum(len(g.cells) for g in plan.groups)
    if total_cells == 0:
        return []
    # Count cells finished by an earlier attempt too. A resumed run reporting
    # 0/63 when 23 are on disk understates progress at exactly the moment
    # someone is looking at it to decide whether to wait.
    #
    # Only those inside *this* plan, though. `done` holds every cell in the run
    # directory, so when a resume narrows the model list -- rerunning two models
    # out of nine -- counting all of them reports 51/14, which is worse than no
    # number at all.
    planned = {(c.target, c.model, c.context, c.capability)
               for g in plan.groups for c in g.cells}
    resumed_cells = len(done & planned)
    # Exclusive-VRAM: start from an empty card. A model sharing VRAM spills
    # layers to CPU, and the number that comes out then describes the
    # contention rather than the model -- which is not a benchmark result. One
    # model resident at a time also keeps power draw to what the work needs.
    # Before anything is unloaded or measured.
    if any(_manager(config, t) in ("lms", "lms-http")
           for g in plan.groups for t, _m, _c in g.profiles):
        linked = vram.linked_devices()
        if linked:
            raise errors.LLMBenchError(
                f"LM Link is connected to {', '.join(linked)}. LM Studio results could "
                "come from another machine, and unloading could reach it. Disconnect "
                "with `llm-bench-local link off` and run again.")

    clients: dict[str, Any] = {}  # whatever client_factory returns

    def client_for(name: str) -> Any:
        if name not in clients:
            tgt = config.target_by_name(name)
            assert tgt is not None  # config validation resolves model targets
            clients[name] = client_factory(tgt.base_url)
        return clients[name]

    if exclusive_vram:
        _clear_cards(config, [t for g in plan.groups for t, _m, _c in g.profiles],
                     client_for)
    # Snapshot after clearing, so the diff still only ever claims our own loads.
    vram_before = vram.loaded_models() if release_gpu else None
    ran_models: list[str] = []
    status = RunStatus(run_id=paths.root.name, pid=os.getpid(),
                       started_at=now_iso(), cells_total=total_cells,
                       cells_done=resumed_cells, vram_before=vram_before)
    if status_path:
        write_status(status_path, status)

    pinged: set[str] = set()
    remote_loaded: dict[tuple[str, str, int], str] = {}  # profile -> instance id
    skipped_profiles: set[tuple[str, str, int]] = set()
    dead_targets: set[str] = set()
    attempted_profiles: set[tuple[str, str, int]] = set()
    failed_profiles: set[tuple[str, str, int]] = set()
    produced: list[Cell] = []

    def connect(name: str) -> Any:
        client = client_for(name)
        # Check the endpoint is serving before committing a model's worth of
        # work to it. A dead server refuses every request instantly, so without
        # this a whole battery burns through in seconds and lands as cells that
        # look measured. The run still continues -- an unreachable target is a
        # cell outcome, never an abort.
        if name not in pinged:
            pinged.add(name)
            if not client.ping():
                dead_targets.add(name)
        return client

    try:
        for group in plan.groups:
            for (target, model, context) in group.profiles:
                for cell_plan in group.cells:
                    if (cell_plan.target, cell_plan.model, cell_plan.context) != (target, model, context):
                        continue
                    key = (target, model, context, cell_plan.capability)
                    if key in done:
                        continue
                    if status_path:
                        status.model = model
                        status.capability = cell_plan.capability
                        write_status(status_path, status)
                    profile = (target, model, context)
                    if profile in skipped_profiles:
                        continue
                    if profile not in attempted_profiles:
                        attempted_profiles.add(profile)
                        box = config.box_for_target(target)
                        if is_busy is not None and box is not None and is_busy(box.id):
                            # Not recorded as cells, so --resume picks them up.
                            skipped_profiles.add(profile)
                            print(f"box {box.id} is now busy: skipping {model}",
                                  file=sys.stderr)
                            continue
                        if model not in ran_models:
                            ran_models.append(model)
                        # Load explicitly at the context we actually use.
                        # Otherwise LM Studio JIT-loads at its own defaults and
                        # sizes the KV cache for many times the work in hand.
                        if exclusive_vram:
                            manager = _manager(config, target)
                            if manager == "lms":
                                if not vram.load(model, context=context):
                                    failed_profiles.add(profile)
                            elif manager == "lms-http":
                                connect(target)
                                if target not in dead_targets:
                                    instance = lms_http.load(
                                        client_for(target), model, context=context)
                                    if instance is None:
                                        failed_profiles.add(profile)
                                    else:
                                        remote_loaded[profile] = instance
                        if status_path:
                            status.models_ran = list(ran_models)
                            write_status(status_path, status)
                    if profile in failed_profiles:
                        battery = battery_by_cap[cell_plan.capability]
                        cell = _load_failed_cell(
                            model=model, target=target, box=cell_plan.box_hardware,
                            context=context, battery=battery)
                        append_cell(paths, cell)
                        done.add(key)
                        produced.append(cell)
                        continue
                    client = connect(target)
                    if target in dead_targets:
                        battery = battery_by_cap[cell_plan.capability]
                        cell = _unreachable_cell(
                            model=model, target=target, box=cell_plan.box_hardware,
                            context=context, battery=battery)
                        append_cell(paths, cell)
                        done.add(key)
                        produced.append(cell)
                        continue
                    cell = run_cell(client, model=model, target=target,
                                    box=cell_plan.box_hardware, context=context,
                                    battery=battery_by_cap[cell_plan.capability], base_dir=base_dir,
                                    judge_pool=_judge_pool_for(config, target),
                                    case_sink=lambda record, _t=target, _m=model, _c=context,  # type: ignore[misc]
                                                     _cap=cell_plan.capability: append_case_record(
                                        paths, model=_m, target=_t, context=_c,
                                        capability=_cap, record=record),
                                    resumed=(read_case_records(
                                        paths, model=model, target=target, context=context,
                                        capability=cell_plan.capability) if resume else None),
                                    on_case=_case_heartbeat(status_path, status))
                    append_cell(paths, cell)
                    done.add(key)
                    produced.append(cell)
                    if status_path:
                        status.cells_done = resumed_cells + len(produced)
                        write_status(status_path, status)
                # Every battery for this model is done; free it before the next
                # one loads rather than holding it for the rest of the run.
                profile = (target, model, context)
                if exclusive_vram and profile not in skipped_profiles:
                    manager = _manager(config, target)
                    if manager == "ollama":
                        vram.ollama_stop(model, _ollama_host(config, target))
                    elif manager == "lms":
                        vram.unload(model)
                    elif profile in remote_loaded:
                        lms_http.unload(client_for(target), remote_loaded.pop(profile))
    finally:
        # An interrupted run must not leave a model resident on another machine.
        for (name, _model, _context), instance in remote_loaded.items():
            lms_http.unload(client_for(name), instance)
        for client in clients.values():
            client.close()
        # Hand the GPU back. A loaded-but-idle model costs power for nothing,
        # and this runs on a desktop. Only models we caused to load are freed.
        if release_gpu:
            vram.release_after_run(vram_before, ran_models)
        if status_path:
            clear_status(status_path)
    return produced


def assemble_scorecard(run: RunMeta, paths: RunPaths) -> Scorecard:
    """Build the final Scorecard from the append-only cells.jsonl. context_depth and
    baseline_gaps stay empty until Plan 4 fills them."""
    cells: list[Cell] = []
    for row in persist.read_jsonl_objects(paths.cells):
        try:
            cells.append(Cell.model_validate(row))
        except (ValueError, TypeError):
            continue
    return Scorecard(run=run, cells=cells)
