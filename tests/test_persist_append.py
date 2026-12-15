"""Append-only JSON lines: one finished case on disk at a time."""
from __future__ import annotations

from llm_bench_local import persist


def test_append_adds_one_line_per_row(tmp_path):
    path = tmp_path / "rows.jsonl"
    persist.append_jsonl(path, {"a": 1})
    persist.append_jsonl(path, {"a": 2})
    assert path.read_text(encoding="utf-8").splitlines() == ['{"a": 1}', '{"a": 2}']


def test_append_creates_the_folder(tmp_path):
    path = tmp_path / "deep" / "er" / "rows.jsonl"
    persist.append_jsonl(path, {"a": 1})
    assert persist.read_jsonl_objects(path) == [{"a": 1}]


def test_append_after_a_torn_tail_starts_a_new_line(tmp_path):
    path = tmp_path / "rows.jsonl"
    path.write_bytes(b'{"a": 1}\n{"b"')
    persist.append_jsonl(path, {"c": 3})
    assert persist.read_jsonl_objects(path) == [{"a": 1}, {"c": 3}]


def test_unicode_survives(tmp_path):
    path = tmp_path / "rows.jsonl"
    persist.append_jsonl(path, {"reply": "½ cup at 165°F"})
    assert persist.read_jsonl_objects(path) == [{"reply": "½ cup at 165°F"}]


def test_latest_by_key_last_one_wins_in_first_seen_order():
    rows = [{"k": 1, "v": "a"}, {"k": 2, "v": "b"}, {"k": 1, "v": "c"}]
    assert persist.latest_by_key(rows, lambda r: r["k"]) == [
        {"k": 1, "v": "c"}, {"k": 2, "v": "b"}]
