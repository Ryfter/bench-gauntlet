import tomllib
from pathlib import Path

import llm_bench_local


def test_version_exposed():
    assert isinstance(llm_bench_local.__version__, str)
    assert llm_bench_local.__version__.count(".") >= 1


def test_distribution_and_command_names():
    project = tomllib.loads(Path("pyproject.toml").read_text(encoding="utf-8"))["project"]
    assert project["name"] == "llm-bench-local"
    assert project["scripts"] == {
        "llm-bench-local": "llm_bench_local.cli:app",
        "gauntlet": "llm_bench_local.cli:app",
    }
    assert llm_bench_local.__version__ == "0.8.0"
