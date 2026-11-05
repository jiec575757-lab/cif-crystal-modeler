"""Legacy bounded validator-feedback loop inspired by LapidaryEngine.

Generate several candidates, check them against structure facts, turn failed
checks into a new text prompt, and sample again. This is not the authors'
implementation. The complete strict eight-stage chain, including
Robocrystallographer text, LLM revision, Crystal CLIP/SMACT ranking, and
partial-noise continuation, is implemented in ``lapidary_full.py``.
"""
from __future__ import annotations

from typing import Any, Callable


def validation_feedback(rows: list[dict[str, Any]], request: dict[str, Any]) -> str:
    """Convert hard-validator evidence into concise next-round feedback."""
    failures: list[str] = []
    for row in rows:
        validation = row.get("validation") or {}
        for check in validation.get("checks", []):
            if check.get("match") is False:
                failures.append(f"{check.get('constraint')}: expected {check.get('expected')}, got {check.get('actual')}")
        geometry = row.get("geometry_sanity") or {}
        if not geometry.get("passed", True):
            failures.append("元素对距离存在过近原子")
    # Stable de-duplication keeps prompts short and reproducible.
    return "; ".join(dict.fromkeys(failures))[:1800]


def run_feedback_loop(request: dict[str, Any], output_dir, *, generate_once: Callable[..., tuple[list[dict[str, Any]], dict]],
                      evaluate: Callable[[dict[str, Any]], dict | None], rounds: int = 1,
                      count: int = 4, seed: int = 20261012, timeout_seconds: float | None = None,
                      is_accepted: Callable[[dict[str, Any]], bool] | None = None):
    """Run bounded generation/evaluation rounds and preserve per-round reports."""
    rounds = max(1, int(rounds))
    all_rows: list[dict[str, Any]] = []
    diagnostics: list[dict[str, Any]] = []
    sampled = 0
    feedback = None
    for round_index in range(rounds):
        rows, report = generate_once(output_dir, count=count, seed=seed + round_index,
                                     prompt_feedback=feedback, round_index=round_index,
                                     timeout_seconds=timeout_seconds)
        report=dict(report)
        diagnostics.append(report)
        sampled += len(rows)
        evaluated: list[dict[str, Any]] = []
        for row in rows:
            result = evaluate(row)
            if result is not None:
                evaluated.append(result)
                all_rows.append(result)
        accepted=[row for row in evaluated if (is_accepted(row) if is_accepted else
                                               (row.get("validation") or {}).get("accepted"))]
        report.update(evaluated=len(evaluated),accepted=len(accepted))
        if accepted:
            break
        if report.get('status') in {'unavailable', 'failed', 'skipped'}:
            break
        feedback = validation_feedback(evaluated, request)
        if rows and not evaluated:
            feedback = 'Previous candidates failed exact composition or minimum-distance checks.'
        elif evaluated and not feedback:
            feedback = 'Previous candidates did not pass the complete hard-admission checks.'
        elif not rows:
            feedback = 'The previous sampling round returned no convertible crystal structures.'
        if not feedback:
            break
    return all_rows, {"backend": "LapidaryEngine-compatible feedback loop",
                      "implementation": "paper workflow compatibility layer; original private code not bundled",
                      "status": diagnostics[-1].get('status') if diagnostics else 'skipped',
                      "rounds_requested": rounds, "rounds_run": len(diagnostics),
                      "runs": diagnostics, "last_feedback": feedback,
                      "generated": sampled, "evaluated": len(all_rows)}
