from llm_bench_local.battery import Battery, Case
from llm_bench_local.smoke import SMOKE_CAPABILITIES, batteries_for_smoke


def _bat(cap: str, n: int) -> Battery:
    return Battery(
        capability=cap,
        cases=[Case(id=f"c{i}", scoring="exact", expect="x") for i in range(n)],
    )


def test_smoke_picks_known_capabilities_with_one_case_each():
    bats = [_bat("commit-msg", 5), _bat("extract-json", 4), _bat("reasoning", 10)]
    out = batteries_for_smoke(bats)
    assert [b.capability for b in out] == list(SMOKE_CAPABILITIES)
    assert all(len(b.cases) == 1 for b in out)


def test_smoke_fallback_when_no_known_batteries():
    out = batteries_for_smoke([_bat("reasoning", 3)])
    assert len(out) == 1
    assert out[0].capability == "reasoning"
    assert len(out[0].cases) == 1
