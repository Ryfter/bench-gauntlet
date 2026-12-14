"""Settings and runs saved under the old name (bench-gauntlet) keep working."""
from __future__ import annotations

import pytest

from llm_bench_local import config, legacy, runner


@pytest.mark.parametrize(
    ("new", "old", "expected"),
    [("n", None, "n"), (None, "o", "o"), ("n", "o", "n"), ("", "o", "o"), (None, None, None)],
)
def test_env_prefers_the_new_name(monkeypatch, new, old, expected):
    for var, value in (("LLM_BENCH_LOCAL_API_KEY", new), ("GAUNTLET_API_KEY", old)):
        if value is None:
            monkeypatch.delenv(var, raising=False)
        else:
            monkeypatch.setenv(var, value)
    assert legacy.env("API_KEY") == expected


@pytest.fixture
def two_roots(tmp_path, monkeypatch):
    new, old = tmp_path / "new", tmp_path / "old"
    monkeypatch.setattr(runner, "private_run_root", lambda: new)
    monkeypatch.setattr(runner, "legacy_run_root", lambda: old)
    return new, old


def test_old_run_resumes_in_place(two_roots):
    _, old = two_roots
    (old / "r1").mkdir(parents=True)
    paths = runner.RunPaths.for_run_id("r1")
    assert paths.root == old / "r1"
    paths.ensure()  # confinement follows the old folder


def test_new_run_uses_the_new_folder(two_roots):
    new, _ = two_roots
    assert runner.RunPaths.for_run_id("r2").root == new / "r2"


def test_new_folder_wins_when_both_have_the_run(two_roots):
    new, old = two_roots
    (old / "r3").mkdir(parents=True)
    (new / "r3").mkdir(parents=True)
    assert runner.RunPaths.for_run_id("r3").root == new / "r3"


def test_default_run_folders(monkeypatch):
    monkeypatch.delenv("LLM_BENCH_LOCAL_PRIVATE_RUN_ROOT", raising=False)
    monkeypatch.delenv("GAUNTLET_PRIVATE_RUN_ROOT", raising=False)
    assert runner.private_run_root().parts[-2:] == ("llm-bench-local", "runs")  # computed, not created
    assert runner.legacy_run_root().parts[-2:] == ("bench-gauntlet", "runs")


def test_explicit_run_folder_disables_the_fallback(tmp_path, monkeypatch):
    monkeypatch.delenv("LLM_BENCH_LOCAL_PRIVATE_RUN_ROOT", raising=False)
    monkeypatch.setenv("GAUNTLET_PRIVATE_RUN_ROOT", str(tmp_path))
    assert runner.legacy_run_root() is None


def test_old_settings_file_is_found(tmp_path, monkeypatch):
    monkeypatch.delenv("LLM_BENCH_LOCAL_CONFIG", raising=False)
    monkeypatch.delenv("GAUNTLET_CONFIG", raising=False)
    monkeypatch.setattr(config, "_user_config_dir",
                        lambda name="llm-bench-local": tmp_path / name)
    old = tmp_path / "gauntlet" / "targets.yaml"
    old.parent.mkdir()
    old.write_text("", encoding="utf-8")
    assert config.config_path() == old
    new = tmp_path / "llm-bench-local" / "targets.yaml"
    new.parent.mkdir()
    new.write_text("", encoding="utf-8")
    assert config.config_path() == new
