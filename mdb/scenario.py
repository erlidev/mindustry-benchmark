"""Scenario YAML loader and validation (spec: "Game modes and scenario specification").

A scenario names a map, rule overrides, slots, budgets and a scoring rule. This module checks the structure and the
types; the ``rules`` block is validated against the v160.7 ``Rules`` schema by the worker at load time
(``invalid_rules`` with ``did_you_mean``).
"""

from __future__ import annotations

import difflib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
SCENARIO_DIR = REPO_ROOT / "scenarios"

MODES = ("survival", "attack", "pvp", "sandbox")
METRICS = ("waves_survived",)


class ScenarioError(ValueError):
    """The scenario file is malformed. The message says which key and what is accepted."""


@dataclass(frozen=True)
class Timing:
    mode: str = "lockstep"
    max_ticks: int = 108_000
    max_turns: int = 400
    max_tool_calls: int = 4000
    min_advance_ticks: int = 30
    action_cost_ticks: int = 5
    max_actions_per_call: int = 64
    max_calls_per_turn: int = 50
    max_wait_ticks: int = 3600
    default_wait_ticks: int = 300
    turn_deadline_seconds: float = 600.0
    join_timeout_seconds: float = 300.0
    # harness hint, not a game rule: cap on the output tokens of one model response in the reference harness
    max_output_tokens_per_turn: int = 16_384


@dataclass(frozen=True)
class SlotSpec:
    team: str
    role: str = "commander"
    tools: str = "default"


@dataclass(frozen=True)
class Scoring:
    metric: str = "waves_survived"
    target: int = 15
    idle_baseline: float | None = None  # raw metric of the idle agent (fill in after running the baselines)
    reference: float | None = None  # raw metric of the scripted reference bot


@dataclass(frozen=True)
class Scenario:
    id: str
    map: str
    mode: str = "survival"
    title: str = ""
    briefing: str = ""
    rules: dict[str, Any] = field(default_factory=dict)
    team_rules: dict[str, Any] = field(default_factory=dict)
    slots: tuple[SlotSpec, ...] = (SlotSpec(team="sharded"),)
    timing: Timing = field(default_factory=Timing)
    scoring: Scoring = field(default_factory=Scoring)
    knowledge_tools: bool = True
    show_objectives: bool = True  # map-maker objectives (tutorial text) in the status digest
    path: str = ""

    def to_json(self) -> dict[str, Any]:
        d = _jsonable(self)
        d.pop("path", None)
        return d


def _jsonable(o: Any) -> Any:
    if hasattr(o, "__dataclass_fields__"):
        return {k: _jsonable(getattr(o, k)) for k in o.__dataclass_fields__}
    if isinstance(o, (list, tuple)):
        return [_jsonable(x) for x in o]
    if isinstance(o, dict):
        return {k: _jsonable(v) for k, v in o.items()}
    return o


def _check_keys(where: str, d: dict[str, Any], allowed: set[str]) -> None:
    for k in d:
        if k not in allowed:
            near = difflib.get_close_matches(k, sorted(allowed), n=3)
            hint = (
                f"; did you mean {', '.join(near)}?" if near else f"; accepted: {', '.join(sorted(allowed))}"
            )
            raise ScenarioError(f"{where}: unknown key '{k}'{hint}")


def _num(where: str, v: Any, lo: float, hi: float, integer: bool = True) -> Any:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or (integer and int(v) != v):
        raise ScenarioError(f"{where}: expected {'an integer' if integer else 'a number'}, got {v!r}")
    if not lo <= v <= hi:
        raise ScenarioError(f"{where}: must be between {lo} and {hi}, got {v}")
    return int(v) if integer else float(v)


def parse_scenario(data: Any, path: str = "") -> Scenario:
    if not isinstance(data, dict):
        raise ScenarioError("scenario must be a YAML mapping")
    _check_keys(
        "scenario",
        data,
        {
            "id",
            "map",
            "mode",
            "title",
            "briefing",
            "rules",
            "team_rules",
            "slots",
            "timing",
            "scoring",
            "knowledge_tools",
            "show_objectives",
        },
    )
    for req in ("id", "map"):
        if not isinstance(data.get(req), str) or not data[req]:
            raise ScenarioError(f"scenario: '{req}' is required (string)")
    mode = data.get("mode", "survival")
    if mode not in MODES:
        raise ScenarioError(f"scenario.mode: '{mode}' is not one of {', '.join(MODES)}")
    rules = data.get("rules") or {}
    if not isinstance(rules, dict):
        raise ScenarioError("scenario.rules: expected a mapping of Rules fields")
    if rules.get("fog") is True:
        raise ScenarioError("scenario.rules.fog: fog is deferred; leave it false")
    team_rules = data.get("team_rules") or {}
    if not isinstance(team_rules, dict):
        raise ScenarioError("scenario.team_rules: expected {team: {field: value}}")

    slots_raw = data.get("slots") or [{"team": "sharded"}]
    if not isinstance(slots_raw, list) or not slots_raw:
        raise ScenarioError("scenario.slots: expected a non-empty list")
    slots = []
    for i, s in enumerate(slots_raw):
        if not isinstance(s, dict):
            raise ScenarioError(f"scenario.slots[{i}]: expected a mapping")
        _check_keys(f"scenario.slots[{i}]", s, {"team", "role", "tools"})
        if not isinstance(s.get("team"), str):
            raise ScenarioError(f"scenario.slots[{i}].team: required (team name, e.g. sharded)")
        slots.append(
            SlotSpec(
                team=s["team"], role=str(s.get("role", "commander")), tools=str(s.get("tools", "default"))
            )
        )
    if len(slots) > 1:
        raise ScenarioError("scenario.slots: only one slot is supported in v1 (multi-agent is deferred)")

    t = data.get("timing") or {}
    if not isinstance(t, dict):
        raise ScenarioError("scenario.timing: expected a mapping")
    tf = set(Timing.__dataclass_fields__)
    _check_keys("scenario.timing", t, tf)
    if t.get("mode", "lockstep") != "lockstep":
        raise ScenarioError("scenario.timing.mode: only 'lockstep' is implemented in v1")
    d = Timing()
    timing = Timing(
        mode="lockstep",
        max_ticks=_num("timing.max_ticks", t.get("max_ticks", d.max_ticks), 60, 10_000_000),
        max_turns=_num("timing.max_turns", t.get("max_turns", d.max_turns), 1, 100_000),
        max_tool_calls=_num("timing.max_tool_calls", t.get("max_tool_calls", d.max_tool_calls), 1, 1_000_000),
        min_advance_ticks=_num(
            "timing.min_advance_ticks", t.get("min_advance_ticks", d.min_advance_ticks), 1, 3600
        ),
        action_cost_ticks=_num(
            "timing.action_cost_ticks", t.get("action_cost_ticks", d.action_cost_ticks), 0, 600
        ),
        max_actions_per_call=_num(
            "timing.max_actions_per_call", t.get("max_actions_per_call", d.max_actions_per_call), 1, 1000
        ),
        max_calls_per_turn=_num(
            "timing.max_calls_per_turn", t.get("max_calls_per_turn", d.max_calls_per_turn), 1, 10_000
        ),
        max_wait_ticks=_num("timing.max_wait_ticks", t.get("max_wait_ticks", d.max_wait_ticks), 30, 100_000),
        default_wait_ticks=_num(
            "timing.default_wait_ticks", t.get("default_wait_ticks", d.default_wait_ticks), 1, 100_000
        ),
        turn_deadline_seconds=_num(
            "timing.turn_deadline_seconds",
            t.get("turn_deadline_seconds", d.turn_deadline_seconds),
            0.05,
            86_400,
            integer=False,
        ),
        max_output_tokens_per_turn=_num(
            "timing.max_output_tokens_per_turn",
            t.get("max_output_tokens_per_turn", d.max_output_tokens_per_turn),
            256,
            200_000,
        ),
        join_timeout_seconds=_num(
            "timing.join_timeout_seconds",
            t.get("join_timeout_seconds", d.join_timeout_seconds),
            0.05,
            86_400,
            integer=False,
        ),
    )

    sc = data.get("scoring") or {}
    if not isinstance(sc, dict):
        raise ScenarioError("scenario.scoring: expected a mapping")
    _check_keys("scenario.scoring", sc, {"metric", "target", "idle_baseline", "reference"})
    metric = sc.get("metric", "waves_survived")
    if metric not in METRICS:
        raise ScenarioError(
            f"scenario.scoring.metric: '{metric}' is not implemented; use one of {', '.join(METRICS)}"
        )
    target = _num("scoring.target", sc.get("target", rules.get("winWave", 15)), 1, 10_000)
    idle = sc.get("idle_baseline")
    ref = sc.get("reference")
    scoring = Scoring(
        metric=metric,
        target=target,
        idle_baseline=None if idle is None else _num("scoring.idle_baseline", idle, 0, 1e9, integer=False),
        reference=None if ref is None else _num("scoring.reference", ref, 0, 1e9, integer=False),
    )

    return Scenario(
        id=data["id"],
        map=data["map"].split("/")[
            -1
        ],  # "serpulo/groundZero" -> "groundZero"; paths ending .msav keep their name
        mode=mode,
        title=str(data.get("title", "")),
        briefing=str(data.get("briefing", "")).strip(),
        rules=rules,
        team_rules=team_rules,
        slots=tuple(slots),
        timing=timing,
        scoring=scoring,
        knowledge_tools=bool(data.get("knowledge_tools", True)),
        show_objectives=bool(data.get("show_objectives", True)),
        path=path,
    )


def list_scenarios(root: Path | None = None) -> list[str]:
    root = root or SCENARIO_DIR
    # scenarios/sets/ holds scenario-set lists (see mdb/run.py), not scenarios
    return sorted(
        str(p.relative_to(root).with_suffix(""))
        for p in root.glob("**/*.yaml")
        if p.relative_to(root).parts[0] != "sets"
    )


def load_scenario(ref: str | Path, root: Path | None = None) -> Scenario:
    """Load by id (``survival/ground-zero-15``) from ``scenarios/`` or by file path."""
    root = root or SCENARIO_DIR
    p = Path(ref)
    if not (p.suffix in (".yaml", ".yml") and p.is_file()):
        p = root / f"{ref}.yaml"
        if not p.is_file():
            near = difflib.get_close_matches(str(ref), list_scenarios(root), n=3)
            raise ScenarioError(
                f"scenario '{ref}' not found under {root}"
                + (f"; did you mean {', '.join(near)}?" if near else "")
            )
    try:
        data = yaml.safe_load(p.read_text())
    except yaml.YAMLError as e:
        raise ScenarioError(f"{p}: invalid YAML: {e}") from e
    return parse_scenario(data, str(p))
