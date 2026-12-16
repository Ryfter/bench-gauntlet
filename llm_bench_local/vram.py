"""Hand the GPU back when the run is done.

A loaded-but-idle model costs power for nothing, and on a desktop that is the
cost that matters most. LM Studio keeps a JIT-loaded model resident (with a TTL
measured in hours), so a finished run leaves tens of gigabytes of VRAM warm
unless we explicitly release it.

The rule is **snapshot-diff**: record what is loaded before the run, and
afterwards unload only models we ran that were not already there. Anything
resident when we arrived belongs to someone else's session, and evicting it
would be reaching into Kevin's own work.

Unloading shells out to the `lms` CLI rather than issuing HTTP, which keeps the
`OpenAIClient`-is-the-only-HTTP-component invariant intact.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess

from llm_bench_local import legacy

_TIMEOUT_S = 60
_LOAD_TIMEOUT_S = 600  # a 30B model off a cold cache is not quick

# `text=True` alone decodes with the locale codec, which on this box is cp1252,
# and `lms` writes UTF-8 progress output. The mismatch kills subprocess's reader
# thread mid-read: the command appears to run, returns nothing usable, and the
# model is never actually loaded. That silently voided 223 calls across the last
# two models of the 2026-07-26 fleet run. Decode explicitly, and never let an
# undecodable byte in a progress spinner take down a benchmark.
_TEXT = {"encoding": "utf-8", "errors": "replace"}
# Header and separator rows in `lms ps` output, which we must not read as models.
_SKIP_PREFIXES = ("IDENTIFIER", "---", "===")
# Column names we expect in a header-aware `lms ps` table.
_HEADER_COLS = ("IDENTIFIER", "MODEL", "STATUS", "SIZE", "CONTEXT",
                "PARALLEL", "DEVICE", "TTL")
# The only safe implicit device identity is LM Studio's generic local token.
# Linked-instance hostnames are private configuration and must be supplied at
# runtime via LLM_BENCH_LOCAL_LMS_DEVICE, never committed as source defaults.
_LOCAL_DEVICE_DEFAULTS = frozenset({"Local"})


def lms_available() -> bool:
    return shutil.which("lms") is not None


def is_local_device(device: str) -> bool:
    """Whether *device* is this bench box's GPU for unload purposes.

    When ``LLM_BENCH_LOCAL_LMS_DEVICE`` is set, only that exact private device name
    matches; otherwise only LM Studio's generic ``Local`` token is accepted.
    """
    target = legacy.env("LMS_DEVICE")
    if target:
        return device == target
    return device in _LOCAL_DEVICE_DEFAULTS


def _column_slices(header: str) -> dict[str, tuple[int, int | None]]:
    """Map column name to (start, end) slice positions in a fixed-width row."""
    positions: list[tuple[str, int]] = []
    for name in _HEADER_COLS:
        idx = header.find(name)
        if idx >= 0:
            positions.append((name, idx))
    positions.sort(key=lambda item: item[1])
    slices: dict[str, tuple[int, int | None]] = {}
    for i, (name, start) in enumerate(positions):
        end = positions[i + 1][1] if i + 1 < len(positions) else None
        slices[name] = (start, end)
    return slices


def _field(line: str, start: int, end: int | None) -> str:
    chunk = line[start:end] if end is not None else line[start:]
    return chunk.strip()


def parse_lms_ps_rows(output: str) -> list[tuple[str, str]]:
    """(identifier, device) for each loaded model.

    Header-aware: reads the DEVICE column when present. Falls back to scanning
    for a bare ``Local`` token in the row (older linked-instance output).
    """
    lines = output.splitlines()
    header = next((ln for ln in lines if ln.strip().startswith("IDENTIFIER")), "")
    cols = _column_slices(header) if header else {}
    has_device_col = "DEVICE" in cols
    id_slice = cols.get("IDENTIFIER")
    dev_slice = cols.get("DEVICE")

    rows: list[tuple[str, str]] = []
    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith(_SKIP_PREFIXES):
            continue
        if id_slice:
            identifier = _field(line, id_slice[0], id_slice[1])
        else:
            identifier = stripped.split()[0]
        if not identifier:
            continue

        if has_device_col and dev_slice:
            device = _field(line, dev_slice[0], dev_slice[1])
        else:
            fields = stripped.split()
            device = "Local" if "Local" in fields[1:] else ""
        rows.append((identifier, device))
    return rows


def local_loaded_models() -> list[str] | None:
    """Models resident on *this* machine's GPU, or None if we cannot tell.

    Filters by ``LLM_BENCH_LOCAL_LMS_DEVICE`` when set; otherwise keeps rows whose
    device is the generic ``Local`` token.
    """
    output = _lms_ps_output()
    if output is None:
        return None
    return [name for name, device in parse_lms_ps_rows(output)
            if is_local_device(device)]


def unload_all_local() -> list[str]:
    """Clear this machine's GPU before a run. Returns what was freed.

    Exclusive-VRAM mode: a benchmark measures a model badly when it is sharing
    the card, because layers spill to CPU and the number that comes out
    describes the contention rather than the model. Starting from an empty card
    makes every model in a run comparable to every other one.
    """
    resident = local_loaded_models() or []
    return [m for m in resident if unload(m)]


def parse_lms_ps(output: str) -> list[str]:
    """Identifiers of the currently-loaded models, from `lms ps` output.

    Whitespace-column format, so take the first field of each data row. An
    unrecognisable line is skipped rather than guessed at: over-reporting a
    loaded model would make us unload something that is not ours.
    """
    return [name for name, _device in parse_lms_ps_rows(output)]


def models_to_unload(*, before: list[str], ran: list[str]) -> list[str]:
    """Which models this run is responsible for releasing.

    `ran` minus `before`: we clean up after ourselves and nothing else. Sorted
    and deduplicated so the action is deterministic.
    """
    already = set(before)
    return sorted({m for m in ran if m not in already})


def _lms_ps_output() -> str | None:
    if not lms_available():
        return None
    try:
        proc = subprocess.run(["lms", "ps"], capture_output=True, **_TEXT,
                              timeout=_TIMEOUT_S, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    return proc.stdout if proc.returncode == 0 else None


def loaded_models() -> list[str] | None:
    """Currently-loaded models. `None` means we could not find out.

    The distinction matters and is not pedantic: `[]` says "nothing was loaded,
    so anything resident afterwards is ours to release", while `None` says "we
    have no idea what was already here". Collapsing the two would let a failed
    snapshot evict a model of Kevin's, because it would look identical to an
    empty machine. Same principle as unscored-is-not-zero: absence of knowledge
    is not knowledge of absence.
    """
    output = _lms_ps_output()
    return None if output is None else parse_lms_ps(output)


def loaded_models_by_device() -> list[tuple[str, str]] | None:
    """(model, device) pairs for every loaded model, or None if unqueryable."""
    output = _lms_ps_output()
    if output is None:
        return None
    return parse_lms_ps_rows(output)


# Ollama keeps its own models resident and `lms` cannot see them, so "one model
# at a time" needs both runtimes. llm-bench-local never loads an Ollama model itself:
# the first request does that. `host` is None for this machine.

def parse_ollama_ps(output: str) -> list[str]:
    """Names of the currently-loaded models, from `ollama ps` output."""
    return [line.split()[0] for line in output.splitlines()
            if line.strip() and not line.startswith("NAME")]


def _ollama(args: list[str], host: str | None) -> str | None:
    """Output of an `ollama` command, or None if it could not be run."""
    if shutil.which("ollama") is None:
        return None
    env = {**os.environ, "OLLAMA_HOST": host} if host else None
    try:
        proc = subprocess.run(["ollama", *args], capture_output=True, env=env,
                              **_TEXT, timeout=_TIMEOUT_S, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    return proc.stdout if proc.returncode == 0 else None


def ollama_loaded(host: str | None = None) -> list[str] | None:
    output = _ollama(["ps"], host)
    return None if output is None else parse_ollama_ps(output)


def ollama_stop(model: str, host: str | None = None) -> bool:
    return _ollama(["stop", model], host) is not None


def parse_link_status(output: str) -> list[str]:
    """Names of the machines LM Link is connected to, from
    `lms link status --json`. Unreadable output means none."""
    try:
        peers = json.loads(output).get("peers") or []
        return [p["deviceName"] for p in peers if p.get("status") == "connected"]
    except (ValueError, AttributeError, KeyError, TypeError):
        return []


def linked_devices() -> list[str]:
    """Other machines whose models this LM Studio can see and load.

    While any are connected, "load on localhost" may run on another card, and a
    model list cannot say which machine an entry belongs to.
    """
    if not lms_available():
        return []
    try:
        proc = subprocess.run(["lms", "link", "status", "--json"], capture_output=True,
                              **_TEXT, timeout=_TIMEOUT_S, check=False)
    except (OSError, subprocess.SubprocessError):
        return []
    return parse_link_status(proc.stdout) if proc.returncode == 0 else []


def _lms(args: list[str]) -> subprocess.CompletedProcess[str] | None:
    """Run `lms <args>`. None when `lms` is missing or the call cannot run.

    The one place link control touches the process layer, so tests replace it.
    """
    if not lms_available():
        return None
    try:
        return subprocess.run(["lms", *args], capture_output=True, **_TEXT,
                              timeout=_TIMEOUT_S, check=False)
    except (OSError, subprocess.SubprocessError):
        return None


def set_link(enabled: bool) -> tuple[bool, str]:
    """Turn LM Link on or off on this computer: (worked, a line to show)."""
    proc = _lms(["link", "enable" if enabled else "disable"])
    if proc is None:
        return False, "lms was not found on this computer"
    lines = [ln.strip() for ln in (proc.stdout or "").splitlines() if ln.strip()]
    errs = [ln.strip() for ln in (proc.stderr or "").splitlines() if ln.strip()]
    if proc.returncode == 0:
        return True, lines[0] if lines else "ok"
    return False, (errs or lines or [f"lms exited with code {proc.returncode}"])[0]


def release_after_run(before: list[str] | None, ran: list[str]) -> list[str]:
    """Unload what this run is responsible for, and report what was released.

    A `None` snapshot means we never learned what was already loaded, so we
    unload nothing -- leaving VRAM occupied is a wasted-power problem, but
    evicting Kevin's own model mid-session is a broken-work problem, and the
    second is worse.
    """
    if before is None:
        return []
    candidates = models_to_unload(before=before, ran=ran)
    # Only act on what is actually resident. `lms unload` exits 0 for a model
    # that was never loaded, so without this the report claims to have freed
    # models that were already gone -- and a tool whose entire job is reporting
    # machine state does not get to overstate what it did.
    resident = loaded_models()
    if resident is not None:
        candidates = [m for m in candidates if m in resident]
    return [m for m in candidates if unload(m)]


def load(model: str, *, context: int, ttl_s: int = 3600) -> bool:
    """Load a model at exactly the context llm-bench-local will use, one slot only.

    Left to itself LM Studio JIT-loads at *its* defaults, which on this box was
    24000 context x 4 parallel slots. llm-bench-local issues one request at a time at
    8192, so that allocated a KV cache for ~96k tokens to serve 8k -- about 12x
    the memory actually needed. It overflowed VRAM into system RAM and brought
    the machine to a crawl, and it also made the scorecard lie: cells recorded
    `context: 8192` while the model was really running at 24000.

    A TTL is set as a backstop so a hard-killed run cannot strand the model
    resident forever, since a SIGKILLed process never reaches its unload.
    """
    if not lms_available():
        return False
    try:
        proc = subprocess.run(
            ["lms", "load", model, "--context-length", str(context),
             "--parallel", "1", "--ttl", str(ttl_s), "--yes"],
            capture_output=True, **_TEXT, timeout=_LOAD_TIMEOUT_S, check=False)
    except (OSError, subprocess.SubprocessError):
        return False
    return proc.returncode == 0


def unload(model: str) -> bool:
    """Release one model. Returns whether it succeeded.

    Never raises: this runs after the scored work is complete, and failing to
    free VRAM must not lose a finished run's results.
    """
    if not lms_available():
        return False
    try:
        proc = subprocess.run(["lms", "unload", model], capture_output=True,
                              **_TEXT, timeout=_TIMEOUT_S, check=False)
    except (OSError, subprocess.SubprocessError):
        return False
    return proc.returncode == 0
