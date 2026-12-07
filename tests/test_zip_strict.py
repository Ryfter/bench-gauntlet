"""Ruff B905, enforced here so it runs in the default pytest job.

``zip()`` without ``strict=True`` truncates the shorter input. The failure
names the fix: pass ``strict=True``.
"""
from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "gauntlet"


def test_zip_calls_pass_strict():
    problems: list[str] = []
    for path in sorted(ROOT.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            if not isinstance(node.func, ast.Name) or node.func.id != "zip":
                continue
            if any(keyword.arg == "strict" for keyword in node.keywords):
                continue
            rel = path.relative_to(ROOT.parent)
            problems.append(
                f"{rel}:{node.lineno}: zip() without strict= — "
                "pass strict=True so a length mismatch raises instead of truncating"
            )
    assert not problems, "\n".join(problems)
