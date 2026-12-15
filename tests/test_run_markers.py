"""One marker per run: `status` must see every run, wherever it was started."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

from llm_bench_local import telemetry, vram
from llm_bench_local.cli import app
from llm_bench_local.runner import private_run_root
from llm_bench_local.runstatus import (
    RunStatus,
    clear_status,
    current_status,
    list_statuses,
    marker_dir,
    marker_path,
    now_iso,
    write_status,
)

runner = CliRunner()


def _dead_pid() -> int:
    proc = subprocess.Popen([sys.executable, "-c", "pass"])
    proc.wait()
    return proc.pid


def _live(run_id: str) -> RunStatus:
    return RunStatus(run_id=run_id, pid=os.getpid(), started_at=now_iso())


def _dead(run_id: str, **extra) -> RunStatus:
    return RunStatus(run_id=run_id, pid=_dead_pid(), started_at=now_iso(), **extra)


@pytest.fixture(autouse=True)
def _quiet_machine(monkeypatch):
    monkeypatch.setattr(telemetry, "gpu_load", lambda: None)
    monkeypatch.setattr(telemetry, "system_memory", lambda: None)
    monkeypatch.setattr(vram, "loaded_models_by_device", lambda: [])


def test_each_run_has_its_own_marker():
    write_status(marker_path("a"), _live("a"))
    write_status(marker_path("b"), _live("b"))
    clear_status(marker_path("a"))
    assert [s.run_id for s in list_statuses()] == ["b"]


def test_markers_do_not_depend_on_the_working_folder(tmp_path, monkeypatch):
    (tmp_path / "one").mkdir()
    (tmp_path / "two").mkdir()
    monkeypatch.chdir(tmp_path / "one")
    first = marker_path("r")
    monkeypatch.chdir(tmp_path / "two")
    assert marker_path("r") == first
    assert first.parent == private_run_root() / ".running"
    assert marker_dir() == first.parent


def test_a_run_id_cannot_escape_the_marker_folder():
    path = marker_path("../../x/y")
    assert path.parent == marker_dir()
    assert ".." not in path.name and "/" not in path.name and "\\" not in path.name
    assert not marker_path(".hidden").name.startswith(".")


def test_current_status_skips_dead_runs():
    write_status(marker_path("live"), _live("live"))
    write_status(marker_path("dead"), _dead("dead"))
    # The dead run was written last, so it is the newest.
    assert current_status().run_id == "live"
    clear_status(marker_path("live"))
    assert current_status() is None


def test_missing_marker_folder_is_idle(tmp_path):
    assert list_statuses(tmp_path / "nowhere") == []
    assert current_status(tmp_path / "nowhere") is None


def test_corrupt_marker_files_are_skipped():
    write_status(marker_path("good"), _live("good"))
    (marker_dir() / "garbage.json").write_text("{not json", encoding="utf-8")
    assert [s.run_id for s in list_statuses()] == ["good"]


def test_status_command_shows_every_live_run():
    write_status(marker_path("run-one"), _live("run-one"))
    write_status(marker_path("run-two"), _live("run-two"))
    out = runner.invoke(app, ["status"]).output
    assert out.count("RUNNING") == 2
    assert "run-one" in out and "run-two" in out


def test_status_command_says_idle_with_no_markers():
    result = runner.invoke(app, ["status"])
    assert result.exit_code == 0
    assert "idle" in result.output and "RUNNING" not in result.output


def test_status_command_reports_a_stale_marker_beside_a_live_one():
    write_status(marker_path("alive-run"), _live("alive-run"))
    write_status(marker_path("dead-run"), _dead("dead-run"))
    out = runner.invoke(app, ["status"]).output
    assert "RUNNING" in out and "alive-run" in out
    assert "dead-run" in out and "stale" in out


def test_release_clears_only_dead_runs(monkeypatch):
    monkeypatch.setattr(vram, "release_after_run", lambda *a, **k: [])
    write_status(marker_path("alive-run"), _live("alive-run"))
    write_status(marker_path("dead-run"), _dead("dead-run", vram_before=[]))
    result = runner.invoke(app, ["release"])
    assert result.exit_code == 0, result.output
    assert marker_path("alive-run").exists()
    assert not marker_path("dead-run").exists()


def test_release_names_one_run(monkeypatch):
    monkeypatch.setattr(vram, "release_after_run", lambda *a, **k: [])
    write_status(marker_path("dead-a"), _dead("dead-a", vram_before=[]))
    write_status(marker_path("dead-b"), _dead("dead-b", vram_before=[]))
    result = runner.invoke(app, ["release", "dead-a"])
    assert result.exit_code == 0, result.output
    assert not marker_path("dead-a").exists() and marker_path("dead-b").exists()


def test_release_refuses_a_run_that_is_still_going():
    write_status(marker_path("alive-run"), _live("alive-run"))
    result = runner.invoke(app, ["release", "alive-run"])
    assert result.exit_code == 1
    assert marker_path("alive-run").exists()


def test_release_with_nothing_to_do_says_so():
    result = runner.invoke(app, ["release"])
    assert result.exit_code == 0 and "Nothing to release" in result.output


def test_marker_folder_is_a_path():
    assert isinstance(marker_dir(), Path)
