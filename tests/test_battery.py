from pathlib import Path

import pytest

from llm_bench_local import errors
from llm_bench_local.battery import Battery, load_batteries, load_battery

FIX = Path(__file__).parent / "fixtures" / "batteries"


def test_load_valid_battery():
    bat = load_battery(FIX / "extract-json.yaml")
    assert bat.capability == "extract-json"
    assert bat.context_floor == 4096
    assert bat.cases[0].id == "invoice-01"
    assert bat.cases[0].scoring == "json-schema"


def test_battery_weights_are_not_a_scoring_knob():
    """YAML may still carry weights: for compatibility, but they are not a
    scoring API until multiple components exist and are wired through."""
    bat = Battery.model_validate(
        {"capability": "g", "cases": [], "weights": {"quality": 0.0, "latency": 1.0}}
    )
    assert "weights" not in bat.model_dump()


def test_applies_to_respects_context_floor():
    bat = Battery(capability="c", context_floor=4096, cases=[])
    assert bat.applies_to(context=8192) is True
    assert bat.applies_to(context=2048) is False


def test_missing_capability_raises_bad_battery(tmp_path):
    bad = tmp_path / "broken.yaml"
    bad.write_text("context_floor: 4096\ncases: []\n", encoding="utf-8")
    with pytest.raises(errors.BadBattery) as exc:
        load_battery(bad)
    assert "broken.yaml" in str(exc.value)


def test_load_batteries_skips_and_reports_bad_ones(tmp_path, capsys):
    good = tmp_path / "good.yaml"
    good.write_text("capability: g\ncontext_floor: 0\ncases: []\n", encoding="utf-8")
    bad = tmp_path / "bad.yaml"
    bad.write_text("nonsense: true\n", encoding="utf-8")
    loaded = load_batteries(tmp_path)
    assert [b.capability for b in loaded] == ["g"]
    assert "bad.yaml" in capsys.readouterr().err
