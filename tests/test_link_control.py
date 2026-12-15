"""`llm-bench-local link on|off|status`: LM Link without hand-typed lms commands."""
from __future__ import annotations

import os
import subprocess

import pytest
from typer.testing import CliRunner

from llm_bench_local import vram
from llm_bench_local.cli import app
from llm_bench_local.runner import private_run_root
from llm_bench_local.runstatus import RunStatus, marker_path, now_iso, write_status

runner = CliRunner()


@pytest.fixture
def calls(monkeypatch) -> list[list[str]]:
    seen: list[list[str]] = []

    def fake(args: list[str]):
        seen.append(list(args))
        return subprocess.CompletedProcess(args, 0, stdout="done\n", stderr="")

    monkeypatch.setattr(vram, "_lms", fake)
    monkeypatch.setattr(vram, "linked_devices", lambda: [])
    return seen


def _live_run() -> None:
    st = RunStatus(run_id="r", pid=os.getpid(), started_at=now_iso())
    write_status(marker_path("r"), st)


def test_set_link_off_runs_disable_and_on_runs_enable(calls):
    assert vram.set_link(False) == (True, "done")
    assert vram.set_link(True) == (True, "done")
    assert calls == [["link", "disable"], ["link", "enable"]]


def test_set_link_reports_a_failed_command(monkeypatch):
    monkeypatch.setattr(vram, "_lms", lambda args: subprocess.CompletedProcess(
        args, 1, stdout="", stderr="boom\n"))
    assert vram.set_link(False) == (False, "boom")


def test_set_link_without_lms_says_so(monkeypatch):
    monkeypatch.setattr(vram, "_lms", lambda args: None)
    assert vram.set_link(True) == (False, "lms was not found on this computer")


def test_link_off_command_turns_it_off_and_reports_who_is_still_connected(calls):
    result = runner.invoke(app, ["link", "off"])
    assert result.exit_code == 0, result.output
    assert calls == [["link", "disable"]]
    assert "no machines" in result.output.lower()


def test_link_off_is_refused_while_a_run_is_alive(calls):
    _live_run()
    result = runner.invoke(app, ["link", "off"])
    assert result.exit_code == 1
    assert calls == []
    assert "--force" in result.output and "r" in result.output


def test_link_off_force_goes_ahead_during_a_run(calls):
    _live_run()
    result = runner.invoke(app, ["link", "off", "--force"])
    assert result.exit_code == 0, result.output
    assert calls == [["link", "disable"]]


def test_link_on_is_never_refused(calls):
    _live_run()
    result = runner.invoke(app, ["link", "on"])
    assert result.exit_code == 0, result.output
    assert calls == [["link", "enable"]]


def test_link_status_lists_connected_machines(calls, monkeypatch):
    monkeypatch.setattr(vram, "linked_devices", lambda: ["box-b"])
    result = runner.invoke(app, ["link", "status"])
    assert result.exit_code == 0 and "box-b" in result.output
    assert calls == []


def test_link_failure_exits_1(monkeypatch):
    monkeypatch.setattr(vram, "_lms", lambda args: None)
    result = runner.invoke(app, ["link", "on"])
    assert result.exit_code == 1 and "not found" in result.output


def test_unknown_link_action_exits_2(calls):
    result = runner.invoke(app, ["link", "sideways"])
    assert result.exit_code == 2 and calls == []
    assert "on" in result.output and "off" in result.output


def test_link_output_is_not_written_anywhere(calls, monkeypatch, tmp_path):
    monkeypatch.setattr(vram, "linked_devices", lambda: ["box-b"])
    monkeypatch.chdir(tmp_path)
    runner.invoke(app, ["link", "status"])
    for root in (tmp_path, private_run_root()):
        for f in root.rglob("*"):
            assert not f.is_file() or "box-b" not in f.read_text(errors="ignore")
