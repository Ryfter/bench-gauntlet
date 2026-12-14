"""Names from before 0.8.0, when the tool was called bench-gauntlet (command `gauntlet`).

Everything saved or exported under the old name keeps working. New names win.
"""
from __future__ import annotations

import os

ENV_PREFIX = "LLM_BENCH_LOCAL_"
OLD_ENV_PREFIX = "GAUNTLET_"
CONFIG_DIR = "llm-bench-local"
OLD_CONFIG_DIR = "gauntlet"
RUN_DIR = "llm-bench-local"
OLD_RUN_DIR = "bench-gauntlet"


def env(name: str) -> str | None:
    """`LLM_BENCH_LOCAL_<name>`, else `GAUNTLET_<name>`. Empty counts as unset."""
    return os.environ.get(ENV_PREFIX + name) or os.environ.get(OLD_ENV_PREFIX + name) or None
