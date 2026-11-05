"""Scoring (spec: "Scoring and metrics"): raw metric, tie-breaks, normalization against idle and reference baselines."""

from __future__ import annotations

from typing import Any

from .scenario import Scenario


def survival_raw(*, wave: int, won: bool, lost: bool, target: int) -> int:
    """Waves survived, capped at the target.

    ``wave`` is the engine's wave counter (``state.wave``), which starts at 1 and is incremented when a wave spawns,
    so ``wave - 1`` waves have spawned. A win (the engine's ``winWave`` reached with no enemies left) counts as the
    target. When the core was destroyed, the wave that was attacking at the time was not survived.
    """
    if won:
        return target
    spawned = max(0, wave - 1)
    return min(target, max(0, spawned - 1) if lost else spawned)


def normalize(raw: float, idle: float | None, reference: float | None) -> dict[str, Any]:
    """``clamp((x - idle) / (ref - idle))``; the unclamped value above the reference is the superhuman margin."""
    out: dict[str, Any] = {"raw": raw, "idle_baseline": idle, "reference": reference}
    if idle is None or reference is None:
        out["normalized"] = None
        out["note"] = "scenario has no idle/reference baselines yet"
        return out
    if reference <= idle:
        out["normalized"] = 1.0 if raw >= reference else 0.0
        out["note"] = "reference is not above idle; normalization degenerate"
        return out
    unclamped = (raw - idle) / (reference - idle)
    out["normalized"] = max(0.0, min(1.0, unclamped))
    if unclamped > 1.0:
        out["superhuman_margin"] = unclamped - 1.0
    return out


def score_episode(scenario: Scenario, outcome: dict[str, Any]) -> dict[str, Any]:
    """``outcome``: wave, won, lost, core_hp (fraction), buildings_lost, ..."""
    target = scenario.scoring.target
    raw = survival_raw(wave=outcome["wave"], won=outcome["won"], lost=outcome["lost"], target=target)
    s = normalize(raw, scenario.scoring.idle_baseline, scenario.scoring.reference)
    s.update(
        metric=scenario.scoring.metric,
        target=target,
        tie_breaks={
            "core_hp": round(outcome.get("core_hp", 0.0), 3),
            "buildings_lost": outcome.get("buildings_lost", 0),
        },
    )
    return s
