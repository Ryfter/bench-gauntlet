import httpx
import pytest

from llm_bench_local import integrity
from llm_bench_local.battery import Battery, Case
from llm_bench_local.client import OpenAIClient
from llm_bench_local.runner import run_cell
from tests.helpers import sse


def _client(reply_text):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=sse(reply_text, completion_tokens=7))
    return OpenAIClient(base_url="http://w:1", transport=httpx.MockTransport(handler))


def test_run_cell_scores_deterministic_cases(tmp_path):
    (tmp_path / "p.txt").write_text("write a commit message", encoding="utf-8")
    battery = Battery(capability="commit-msg",
                      cases=[Case(id="c1", scoring="conventional-commit", prompt_file="p.txt")])
    cell = run_cell(_client("feat: add the thing"), model="gemma3:1b", target="box-b",
                    box="RTX 2070 Super laptop", context=4096, battery=battery, base_dir=tmp_path)
    assert cell.capability == "commit-msg"
    assert cell.quality == 1.0
    assert cell.pass_rate == 1.0
    assert cell.cases == 1
    assert cell.errors == 0
    assert cell.tokens_per_s is not None and cell.tokens_per_s > 0


def test_run_cell_rejects_hidden_code_exec_material_in_custom_prompt(tmp_path):
    leaked = "assert solve([3, 1, 2, 0]) == [0, 1, 2, 3]"
    (tmp_path / "p.txt").write_text(f"Write solve. Hint: {leaked}", encoding="utf-8")
    (tmp_path / "hidden.py").write_text(
        f"def check(ns):\n    {leaked}\n    return [True]\n", encoding="utf-8",
    )
    battery = Battery(capability="custom", cases=[Case(
        id="leaked", scoring="code-exec", prompt_file="p.txt", tests_file="hidden.py",
    )])
    with pytest.raises(integrity.IntegrityError, match="hidden test content"):
        run_cell(_client("def solve(x): return sorted(x)"), model="m", target="t",
                 box="b", context=4096, battery=battery, base_dir=tmp_path)


def test_run_cell_unreachable_marks_errored_cell(tmp_path):
    (tmp_path / "p.txt").write_text("hi", encoding="utf-8")
    def handler(request):
        raise httpx.ConnectError("refused")
    client = OpenAIClient(base_url="http://w:1", transport=httpx.MockTransport(handler))
    battery = Battery(capability="commit-msg",
                      cases=[Case(id="c1", scoring="exact", expect="x", prompt_file="p.txt")])
    cell = run_cell(client, model="gemma3:1b", target="box-b", box="laptop",
                    context=4096, battery=battery, base_dir=tmp_path)
    assert cell.errors == 1
    assert cell.quality is None          # nothing scored
    assert cell.cases == 1


def test_run_cell_records_tool_tainted_response_as_unscored(tmp_path):
    (tmp_path / "p.txt").write_text("answer", encoding="utf-8")
    def handler(request):
        body = ('data: {"choices":[{"delta":{"content":"x",'
                '"tool_calls":[{"id":"1"}]},"finish_reason":"tool_calls"}]}\n')
        return httpx.Response(200, text=body)
    client = OpenAIClient(base_url="http://w:1", transport=httpx.MockTransport(handler))
    battery = Battery(capability="classify", cases=[
        Case(id="c1", scoring="exact", expect="x", prompt_file="p.txt")])
    cell = run_cell(client, model="m", target="t", box="b", context=4096,
                    battery=battery, base_dir=tmp_path)
    assert cell.quality is None
    assert cell.integrity == {"tool_use": 1}


def test_run_cell_strips_think_tags_before_deterministic_scoring(tmp_path):
    (tmp_path / "p.txt").write_text("write a commit message", encoding="utf-8")
    battery = Battery(capability="commit-msg",
                      cases=[Case(id="c1", scoring="conventional-commit", prompt_file="p.txt")])
    # Thinking model wraps its answer in <think>…</think>; the scorer should see only the clean line.
    think_reply = "<think>Let me format this properly.</think>\nfeat: add the thing"
    cell = run_cell(_client(think_reply), model="qwen3:30b", target="box-a-ollama",
                    box="RTX 5090 desktop", context=8192, battery=battery, base_dir=tmp_path)
    assert cell.quality == 1.0
    assert cell.pass_rate == 1.0
    assert cell.errors == 0


def test_run_cell_strips_think_tags_before_judge_scoring(tmp_path):
    (tmp_path / "p.txt").write_text("summarize this", encoding="utf-8")
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        body = request.content.decode()
        if "strict grader" in body:
            captured["judge_input"] = body
            return httpx.Response(200, text=sse('{"score":0.9,"passed":true}'))
        return httpx.Response(200, text=sse(
            "<think>Reasoning…</think>\nThe article discusses X.", completion_tokens=10
        ))

    client = OpenAIClient(base_url="http://w:1", transport=httpx.MockTransport(handler))
    battery = Battery(capability="summarize",
                      cases=[Case(id="c1", scoring="judge", rubric="grade it", prompt_file="p.txt")])
    cell = run_cell(client, model="qwen3:30b", target="box-a-ollama", box="RTX 5090 desktop",
                    context=8192, battery=battery, base_dir=tmp_path,
                    judge_pool=[("devstral:latest", "devstral")])
    assert "<think>" not in captured.get("judge_input", "")
    assert "The article discusses X." in captured.get("judge_input", "")
    assert cell.quality == 0.9


def test_run_cell_judge_uses_eligible_pool(tmp_path):
    (tmp_path / "p.txt").write_text("summarize", encoding="utf-8")
    # model under test is gemma3; judge pool offers a different family -> judged.
    def handler(request: httpx.Request) -> httpx.Response:
        body = request.content.decode()
        if "strict grader" in body:
            return httpx.Response(200, text=sse('{"score":0.8,"passed":true}'))
        return httpx.Response(200, text=sse("some summary", completion_tokens=5))
    client = OpenAIClient(base_url="http://w:1", transport=httpx.MockTransport(handler))
    battery = Battery(capability="summarize",
                      cases=[Case(id="c1", scoring="judge", rubric="grade it", prompt_file="p.txt")])
    cell = run_cell(client, model="gemma3:1b", target="box-b", box="laptop", context=4096,
                    battery=battery, base_dir=tmp_path, judge_pool=[("dolphin3:8b", "dolphin3")])
    assert cell.quality == 0.8
    assert cell.judge == "dolphin3:8b"


def test_run_cell_judge_transport_failure_is_unscored_not_raised(tmp_path):
    (tmp_path / "p.txt").write_text("summarize", encoding="utf-8")
    def handler(request: httpx.Request) -> httpx.Response:
        if "strict grader" in request.content.decode():
            raise httpx.ConnectError("judge unavailable", request=request)
        return httpx.Response(200, text=sse("summary"))
    client = OpenAIClient(base_url="http://w:1", transport=httpx.MockTransport(handler))
    battery = Battery(capability="summarize", cases=[
        Case(id="c1", scoring="judge", rubric="grade", prompt_file="p.txt")])
    cell = run_cell(client, model="subject", target="t", box="b", context=4096,
                    battery=battery, base_dir=tmp_path,
                    judge_pool=[("judge:1", "judge")])
    assert cell.quality is None
    assert cell.scored_coverage == 0.0
    assert cell.errors == 1


def test_run_cell_judge_tool_use_is_integrity_unscored_not_raised(tmp_path):
    (tmp_path / "p.txt").write_text("summarize", encoding="utf-8")

    def handler(request: httpx.Request) -> httpx.Response:
        if "strict grader" in request.content.decode():
            body = ('data: {"choices":[{"delta":{"content":"{}",'
                    '"tool_calls":[{"id":"1"}]},"finish_reason":"tool_calls"}]}\n')
            return httpx.Response(200, text=body)
        return httpx.Response(200, text=sse("summary"))

    client = OpenAIClient(base_url="http://w:1", transport=httpx.MockTransport(handler))
    battery = Battery(capability="summarize", cases=[
        Case(id="c1", scoring="judge", rubric="grade", prompt_file="p.txt",
             tier="T2", dimension="faithfulness")])
    cell = run_cell(client, model="subject", target="t", box="b", context=4096,
                    battery=battery, base_dir=tmp_path,
                    judge_pool=[("judge:1", "judge")])
    assert cell.quality is None
    assert cell.scored_coverage == 0.0
    assert cell.errors == 0
    assert cell.integrity == {"tool_use": 1}


def test_run_cell_no_eligible_judge_marks_unscored(tmp_path):
    (tmp_path / "p.txt").write_text("summarize", encoding="utf-8")
    battery = Battery(capability="summarize",
                      cases=[Case(id="c1", scoring="judge", rubric="grade it", prompt_file="p.txt")])
    cell = run_cell(_client("some summary"), model="gemma3:1b", target="box-b", box="laptop",
                    context=4096, battery=battery, base_dir=tmp_path,
                    judge_pool=[("gemma3:27b", "gemma3")])  # same family only
    assert cell.quality is None          # unscored, never silently 0
    assert cell.pass_rate is None
    assert cell.scored_coverage == 0.0
    assert cell.cases == 1
