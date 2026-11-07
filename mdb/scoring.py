"""Scoring (owner decision 2026-11-06, supersedes the spec's idle/reference normalization): every scenario has a *pass condition*.

The primary result of an episode is ``passed`` (bool) plus the effort it took: ``tool_calls_to_pass``, ``turns_to_pass`` and
``ticks_to_pass`` (the counters at the moment the condition first held; null when it never did). The raw metric below is kept
as a secondary diagnostic (``score.raw``), with its tie-breaks.

Pass conditions (``scenario.scoring.metric``)

* ``waves_survived`` (survival): the target wave is reached with a core alive (the engine's win: ``winWave`` reached, no enemies left).
  Raw: waves survived before the core is destroyed, capped at the target. Tie-breaks: core health left, own building value lost.
* ``attack``: every enemy core is destroyed. Raw: the fraction of the enemy cores' health removed (0..1); a win is
  ``1 + (1 - ticks_used / max_ticks)`` (1..2). Tie-break: own building value lost.
* ``item_rate`` (production/lab): items of the scenario's target items delivered into the cores reach ``target`` per game minute over a full
  ``window_minutes`` window (default 5). Raw: that rate over the last window. Tie-breaks: build value spent, power surplus.
* ``power_rate`` (lab): mean power produced (units/s) over such a window reaches ``target``.
* ``campaign``: every ladder sector the scenario names is captured (``mdb/campaign.py``).

Building value is the sum of the item amounts in a block's build cost (``reference/content.jsonl``, ``cost``), each item
counted once per unit. It is a deliberately simple, public measure; it is only ever used as a tie-break.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

from .scenario import REPO_ROOT, Scenario

CONTENT = REPO_ROOT / "reference" / "content.jsonl"


@lru_cache(maxsize=1)
def block_costs() -> dict[str, dict[str, int]]:
    """block name -> {item: amount} build cost (reference/content.jsonl)."""
    out: dict[str, dict[str, int]] = {}
    try:
        for line in Path(CONTENT).read_text().splitlines():
            if '"type":"block"' not in line.replace(" ", "") or '"cost"' not in line:
                continue
            r = json.loads(line)
            if r.get("type") == "block" and r.get("cost"):
                out[r["name"]] = {k: int(v) for k, v in r["cost"].items()}
    except OSError:
        pass
    return out


@lru_cache(maxsize=1)
def block_values() -> dict[str, int]:
    """block name -> sum of its build cost amounts."""
    return {k: sum(v.values()) for k, v in block_costs().items()}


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


def attack_raw(*, won: bool, removed_fraction: float, ticks: int, max_ticks: int) -> float:
    if won:
        return round(1.0 + max(0.0, 1.0 - ticks / max(max_ticks, 1)), 4)
    return round(max(0.0, min(1.0, removed_fraction)), 4)


def production_stats(stats: dict[str, Any], items: tuple[str, ...], window_ticks: int) -> dict[str, Any]:
    """Rates over the last ``window_ticks`` from the worker's ``score_stats`` (cumulative deliveries sampled every
    ``period`` ticks from ``tick0``, power sampled the same way)."""
    period = int(stats.get("period", 60))
    tick0 = int(stats.get("tick0", 0))
    now = int(stats["tick"])
    start_idx = max(0, (now - tick0 - window_ticks) // period)
    t_start = tick0 + start_idx * period
    minutes = max(now - t_start, 1) / 3600.0
    delivered = stats.get("delivered") or {}
    now_counts = stats.get("delivered_now") or {}
    per_item: dict[str, float] = {}
    for it in items:
        series = delivered.get(it) or []
        base = series[min(start_idx, len(series) - 1)] if series else 0
        per_item[it] = round((now_counts.get(it, 0) - base) / minutes, 3)
    pw = stats.get("power") or {}
    produced = (pw.get("produced") or [])[start_idx:]
    needed = (pw.get("needed") or [])[start_idx:]
    surplus = [max(0.0, p - n) for p, n in zip(produced, needed, strict=False)]
    return {
        "window_ticks": now - t_start,
        "window_full": now - t_start >= window_ticks - period,
        "per_item": per_item,
        "item_rate": round(sum(per_item.values()), 3),
        "power_avg": round(sum(produced) / len(produced), 3) if produced else 0.0,
        "power_surplus_avg": round(sum(surplus) / len(surplus), 3) if surplus else 0.0,
        "delivered_total": {k: v for k, v in sorted(now_counts.items())},
    }


class OutcomeTracker:
    """Accumulates what the event stream says (own buildings destroyed and built, game over) and builds the outcome
    dict at the end. Used by the live episode and by ``mdb replay`` so both compute the score the same way."""

    def __init__(self) -> None:
        self.buildings_lost = 0
        self.lost_value = 0
        self.built_value = 0
        self.game_over: dict[str, Any] | None = None

    def absorb(self, events: list[dict[str, Any]]) -> None:
        values = block_values()
        for e in events:
            t = e.get("type")
            if t == "building_destroyed":
                n = int(e.get("n", 1))
                self.buildings_lost += n
                self.lost_value += n * values.get(str(e.get("block")), 0)
            elif t == "built":
                for name, n in (e.get("blocks") or {}).items():
                    self.built_value += int(n) * values.get(name, 0)
            elif t == "game_over":
                self.game_over = {
                    "winner": e.get("winner"),
                    "won": bool(e.get("won")),
                    "tick": e.get("tick"),
                }

    def outcome(
        self,
        scenario: Scenario,
        *,
        wave: int,
        core_hp: float,
        tick: int,
        stats: dict[str, Any] | None,
    ) -> dict[str, Any]:
        go = self.game_over
        out: dict[str, Any] = {
            "wave": wave,
            "won": bool(go and go.get("won")),
            "lost": bool(go and not go.get("won")),
            "core_hp": core_hp,
            "buildings_lost": self.buildings_lost,
            "lost_value": self.lost_value,
            "built_value": self.built_value,
            "tick": tick,
        }
        if go and go.get("tick") is not None:
            out["game_over_tick"] = int(go["tick"])
        sc = scenario.scoring
        if stats is not None:
            en = stats.get("enemy") or {}
            if en.get("initial_cores"):
                h0 = float(en.get("initial_health") or 0.0)
                out["enemy"] = {
                    "cores_initial": en["initial_cores"],
                    "cores_left": en.get("cores", 0),
                    "removed_fraction": round(max(0.0, 1.0 - float(en.get("health", 0.0)) / h0), 4)
                    if h0 > 0
                    else 0.0,
                }
            if sc.metric in ("item_rate", "power_rate"):
                out["production"] = production_stats(stats, sc.items, int(sc.window_minutes * 3600))
        return out


def needs_stats(scenario: Scenario) -> bool:
    return scenario.scoring.metric != "waves_survived" or scenario.mode == "attack"


def is_passed(scenario: Scenario, outcome: dict[str, Any]) -> bool:
    """Whether the scenario's pass condition holds in ``outcome`` (see the module docstring)."""
    sc = scenario.scoring
    if sc.metric == "waves_survived":
        if outcome.get("lost"):
            return False
        raw = survival_raw(wave=outcome["wave"], won=outcome["won"], lost=False, target=int(sc.target))
        return raw >= int(sc.target)
    if sc.metric == "attack":
        return bool(outcome.get("won"))
    if sc.metric in ("item_rate", "power_rate"):
        pr = outcome.get("production") or {}
        if not pr.get("window_full") or not sc.target:
            return False
        value = pr.get("item_rate" if sc.metric == "item_rate" else "power_avg", 0.0)
        return float(value) >= float(sc.target)
    return False


def score_episode(scenario: Scenario, outcome: dict[str, Any]) -> dict[str, Any]:
    """``outcome``: see :meth:`OutcomeTracker.outcome`. Returns ``passed`` and the raw metric with its tie-breaks."""
    sc = scenario.scoring
    base: dict[str, Any] = {"core_hp": round(outcome.get("core_hp", 0.0), 3)}
    lost = {
        "building_value_lost": outcome.get("lost_value", 0),
        "buildings_lost": outcome.get("buildings_lost", 0),
    }
    if sc.metric == "waves_survived":
        raw: float = survival_raw(
            wave=outcome["wave"], won=outcome["won"], lost=outcome["lost"], target=int(sc.target)
        )
        ties = {**base, **lost}
    elif sc.metric == "attack":
        en = outcome.get("enemy") or {}
        ticks = int(outcome.get("game_over_tick", outcome.get("tick", 0)))
        raw = attack_raw(
            won=outcome["won"],
            removed_fraction=float(en.get("removed_fraction", 0.0)),
            ticks=ticks,
            max_ticks=scenario.timing.max_ticks,
        )
        ties = {
            **lost,
            "enemy_cores_left": en.get("cores_left"),
            "removed_fraction": en.get("removed_fraction"),
        }
    else:
        pr = outcome.get("production") or {}
        raw = float(pr.get("item_rate" if sc.metric == "item_rate" else "power_avg", 0.0))
        ties = {"build_value_spent": outcome.get("built_value", 0)}
        if sc.metric == "item_rate":
            ties["power_surplus_avg"] = pr.get("power_surplus_avg", 0.0)
    s: dict[str, Any] = {
        "passed": is_passed(scenario, outcome),
        "raw": raw,
        "metric": sc.metric,
        "target": sc.target,
        "tie_breaks": ties,
    }
    if sc.metric == "item_rate" and outcome.get("production"):
        s["per_item"] = outcome["production"].get("per_item", {})
    return s


def passes_live(scenario: Scenario) -> bool:
    """Whether the pass condition can first hold in the middle of an episode, not only at its end (production targets
    and campaign sectors; survival and attack pass at the engine's game over)."""
    return scenario.scoring.metric in ("item_rate", "power_rate", "campaign")


def objective_text(scenario: Scenario) -> str:
    """One-paragraph statement of the goal and how it is judged, shown in ``get_briefing`` (rules enforced by the API, not here)."""
    sc = scenario.scoring
    if sc.metric == "campaign":
        from .campaign import objective_text as campaign_objective

        return campaign_objective(scenario)
    effort = " The result is pass or fail; the number of tool calls (and turns and game time) you needed to pass is reported too."
    if sc.metric == "waves_survived":
        t = int(sc.target)
        return (
            f"Pass: survive {t} waves, i.e. the wave counter reaches {t} with no enemies left while your core stands. "
            f"You fail if your core is destroyed or the budget runs out first.{effort}"
        )
    if sc.metric == "attack":
        return (
            "Pass: destroy every enemy core. You fail if your core is destroyed or the budget runs out first. "
            f"Progress is the fraction of the enemy cores' health removed.{effort}"
        )
    mins = f"{sc.window_minutes:g}"
    if sc.metric == "item_rate":
        what = " + ".join(sc.items)
        return (
            f"Pass: deliver {what} into your core at {sc.target:g} per game minute or more, averaged over {mins} full game "
            "minutes (items count when they enter the core by conveyor or drill; taking items out of the core and putting them "
            f"back does not count). There are no enemies. The episode ends when you reach it.{effort}"
        )
    return (
        f"Pass: your generators produce {sc.target:g} power units per second or more on average over {mins} full game minutes. "
        f"There are no enemies. The episode ends when you reach it.{effort}"
    )


def progress(scenario: Scenario, outcome: dict[str, Any]) -> dict[str, Any]:
    """Live state from a provisional outcome (``episode_status``): whether the pass condition holds, and the raw diagnostic."""
    sc = scenario.scoring
    s = score_episode(scenario, outcome)
    return {"metric": sc.metric, "passed": s["passed"], "so_far": s["raw"], "target": sc.target}
