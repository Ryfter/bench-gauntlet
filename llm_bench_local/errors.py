"""Typed outcomes. Startup/config errors raise; per-cell runtime errors
(Unreachable, OOM, JudgeUnavailable, BoxBusy) are recorded, not raised —
they live here as marker classes the runner (Plan 3) converts to cell states."""
from __future__ import annotations


class LLMBenchError(Exception):
    """Base for all llm-bench-local errors."""


class ConfigNotFound(LLMBenchError):
    def __init__(self, path: str) -> None:
        super().__init__(f"No llm-bench-local config found at: {path}")
        self.path = str(path)


class ConfigInvalid(LLMBenchError):
    def __init__(self, path: str, detail: str) -> None:
        super().__init__(f"Invalid config {path}: {detail}")
        self.path = str(path)
        self.detail = detail


class BadBattery(LLMBenchError):
    def __init__(self, path: str, detail: str) -> None:
        super().__init__(f"Malformed battery {path}: {detail}")
        self.path = str(path)
        self.detail = detail


# Runtime cell-outcome markers (recorded by the runner, never abort a run).
class Unreachable(LLMBenchError):
    """Target endpoint could not be reached."""


class ModelLoadFailed(LLMBenchError):
    """Model failed to load / OOM."""


class JudgeUnavailable(LLMBenchError):
    """No eligible judge model available to score a case."""


class BoxBusy(LLMBenchError):
    """Box marked busy; cell deferred."""
