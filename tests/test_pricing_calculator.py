from llm_bench_local.models import Cell
from llm_bench_local.pricing import (
    allocate_monthly_tokens,
    cloud_cost_usd,
    electricity_cost_usd,
    local_runtime_hours,
)


def test_allocate_monthly_tokens_proportional():
    cells = [
        Cell(model="a", target=None, box="b", context=4096, capability="c1",
             quality=1.0, pass_rate=1.0, prompt_tokens=100, completion_tokens=100),
        Cell(model="b", target=None, box="b", context=4096, capability="c2",
             quality=1.0, pass_rate=1.0, prompt_tokens=300, completion_tokens=300),
    ]
    alloc = allocate_monthly_tokens(cells, monthly_input_tokens=1_000_000, monthly_output_tokens=500_000)
    assert len(alloc) == 2
    assert alloc[0] == (250_000, 125_000)
    assert alloc[1] == (750_000, 375_000)


def test_local_runtime_and_electricity():
    hours = local_runtime_hours(360_000, tokens_per_s=100.0)
    assert hours is not None
    assert abs(hours - 1.0) < 1e-6
    cost = electricity_cost_usd(hours, total_watts=400.0, usd_per_kwh=0.25)
    assert abs(cost - 0.10) < 1e-6


def test_cloud_cost_known_frontier():
    c = cloud_cost_usd("claude-haiku-4-5", prompt_tokens=1_000_000, completion_tokens=1_000_000)
    assert c == 6.0
