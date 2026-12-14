"""New job batteries + prompt-lab pairing. No live inference."""
from __future__ import annotations

from collections import defaultdict
from pathlib import Path

from llm_bench_local.battery import load_batteries
from llm_bench_local.scoring import score_case
from llm_bench_local.scoring.execute import code_execution_match

ROOT = Path(__file__).resolve().parents[1]

NEW = {
    "prompt-lab", "ocr-repair", "summarize-long", "synthesize",
    "write-formal", "write-personal", "write-scientific", "code-transform",
}


def _bats():
    return {b.capability: b for b in load_batteries(ROOT / "batteries")}


def test_new_job_batteries_load_with_cases():
    bats = _bats()
    assert NEW <= set(bats)
    for cap in NEW:
        assert bats[cap].cases, cap


def test_prompt_lab_is_eight_tasks_times_three_arms():
    pl = _bats()["prompt-lab"]
    assert len(pl.cases) == 24
    arms: dict[str, set[str]] = defaultdict(set)
    scoring: dict[str, str] = {}
    expects: dict[str, str | None] = {}
    schemas: dict[str, str | None] = {}
    for case in pl.cases:
        assert case.dimension, case.id
        arms[case.dimension].add(case.arm)
        scoring.setdefault(case.dimension, case.scoring)
        assert scoring[case.dimension] == case.scoring, case.id
        expects.setdefault(case.dimension, case.expect)
        assert expects[case.dimension] == case.expect, case.id
        schemas.setdefault(case.dimension, case.schema_file)
        assert schemas[case.dimension] == case.schema_file, case.id
        assert (ROOT / case.prompt_file).exists(), case.prompt_file
    assert len(arms) == 8
    assert all(v == {"raw", "prompt_scaffolded", "few_shot"} for v in arms.values())


def test_prompt_lab_few_shot_example_does_not_satisfy_the_real_contact_schema():
    cases = [c for c in _bats()["prompt-lab"].cases if c.dimension == "contact"]
    assert cases
    leaked = '{"name": "Jonah Hale", "email": "jhale@example.com", "phone": "+1 (415) 555-0100"}'
    real = '{"name": "Priya Raman", "email": "priya.raman@harborlane.example", "phone": "+1 (206) 555-0142"}'
    for case in cases:
        assert score_case(case, real, base_dir=ROOT).passed is True
        assert score_case(case, leaked, base_dir=ROOT).passed is False


def test_ocr_repair_expect_is_satisfiable():
    for case in _bats()["ocr-repair"].cases:
        assert case.expect
        assert score_case(case, case.expect, base_dir=ROOT).passed is True


def test_code_transform_hidden_tests_have_teeth():
    for cid in ("loop-to-comp", "join-chars", "guard-clause", "print-to-return"):
        tests = ROOT / f"cases/code-transform/tests/{cid}.py"
        ref = (ROOT / f"cases/code-transform/tests/reference/{cid}.ref.py").read_text(encoding="utf-8")
        wrong = (ROOT / f"cases/code-transform/tests/reference/{cid}.wrong.py").read_text(encoding="utf-8")
        ok = code_execution_match(ref, tests)
        bad = code_execution_match(wrong, tests)
        assert ok.score == 1.0, (cid, ok)
        assert bad.score is not None and bad.score < 1.0, (cid, bad)


def test_code_transform_regex_cases_pass_a_correct_rewrite():
    samples = {
        "is-none": "def label(value):\n    if value is None:\n        return 'missing'\n    if value is not None and value == '':\n        return 'empty'\n    return 'ok'\n",
        "typed-add": "def add(a: int, b: int) -> int:\n    return a + b\n",
        "dict-get": "def stock_of(table, sku):\n    return table.get(sku, 0)\n",
        "enumerate-index": "def first_space(text):\n    for i, ch in enumerate(text):\n        if ch == ' ':\n            return i\n    return -1\n",
        "unpack-swap": "def swap_pair(a, b):\n    a, b = b, a\n    return a, b\n",
        "f-string": 'def greet(name, n):\n    return f"hi {name}, you have {n} waiting"\n',
    }
    by_id = {c.id: c for c in _bats()["code-transform"].cases}
    for cid, text in samples.items():
        assert score_case(by_id[cid], text, base_dir=ROOT).passed is True, cid


def test_new_prompts_contain_no_endpoint_leak():
    import re
    leak = re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}\b|[a-zA-Z][a-zA-Z0-9+.-]*://")
    for cap in NEW:
        for case in _bats()[cap].cases:
            text = (ROOT / case.prompt_file).read_text(encoding="utf-8")
            assert leak.search(text) is None, case.prompt_file
