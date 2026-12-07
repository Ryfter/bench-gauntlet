"""LLM-judge scoring. The judge must be a non-reasoning strict-JSON model, and a
judge never grades its own model family (select_judge enforces this). A verdict
that cannot be parsed is recorded as unscored — never silently 0 (design G.5)."""
from __future__ import annotations

import json
import math
import re

from pydantic import BaseModel, ConfigDict, ValidationError, field_validator

from gauntlet import errors
from gauntlet.client import OpenAIClient
from gauntlet.models import CaseResult
from gauntlet.scoring import _extract_json

_THINK_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)

_PASS_THRESHOLD = 0.5


class Verdict(BaseModel):
    """Strict judge verdict. Booleans, nulls, and non-finite scores stay unscored."""

    model_config = ConfigDict(extra="ignore")
    score: float
    passed: bool | None = None

    @field_validator("score", mode="before")
    @classmethod
    def _finite_number(cls, value: object) -> float:
        if isinstance(value, bool) or not isinstance(value, (int, float, str)):
            raise ValueError(
                "judge score must be a finite number in 0..1; "
                f"got {type(value).__name__}. Mark the case unscored instead of coercing it"
            )
        try:
            number = float(value)
        except ValueError as exc:
            raise ValueError(
                "judge score must be a finite number in 0..1; "
                "mark the case unscored instead of coercing it"
            ) from exc
        if not math.isfinite(number):
            raise ValueError(
                f"judge score must be finite, got {value!r}; "
                "mark the case unscored instead of clamping NaN or infinity to 1"
            )
        return number


JUDGE_PROMPT = (
    "You are a strict grader. Apply the rubric to the answer and respond with "
    'ONLY a JSON object: {{"score": <0..1 float>, "passed": <bool>}}.\n\n'
    "Rubric: {rubric}\n\nAnswer:\n{output}\n"
)


def parse_verdict(text: str) -> tuple[float, bool]:
    """Return (score in 0..1, passed). Raises ValueError if no usable verdict."""
    text = _THINK_RE.sub("", text).strip()
    try:
        data = _extract_json(text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"unparseable judge verdict: {text!r}") from exc
    if not isinstance(data, dict) or "score" not in data:
        raise ValueError(f"verdict missing 'score': {data!r}")
    try:
        verdict = Verdict.model_validate(data)
    except ValidationError as exc:
        raise ValueError(f"unusable judge verdict: {exc}") from exc
    score = max(0.0, min(1.0, verdict.score))
    passed = verdict.passed if verdict.passed is not None else score >= _PASS_THRESHOLD
    return score, passed


def select_judge(candidates: list[tuple[str, str]], target_family: str) -> str | None:
    """Pick the first (model_id, family) whose family differs from the model under
    test. Returns None if no different-family judge is available."""
    for model_id, family in candidates:
        if family != target_family:
            return model_id
    return None


def score_with_judge(client: OpenAIClient, judge_model: str, rubric: str,
                     output: str, case_id: str) -> CaseResult:
    prompt = JUDGE_PROMPT.format(rubric=rubric, output=output)
    try:
        reply = client.chat(model=judge_model, prompt=prompt, max_tokens=200)
    except errors.GauntletError as exc:
        return CaseResult(case_id=case_id, method="judge", score=None, passed=False,
                          detail=f"unscored: {exc}")
    try:
        score, passed = parse_verdict(reply.text)
    except ValueError as exc:
        return CaseResult(case_id=case_id, method="judge", score=None, passed=False,
                          detail=f"unscored: {exc}")
    return CaseResult(case_id=case_id, method="judge", score=score, passed=passed,
                      detail=f"judge={judge_model}")
