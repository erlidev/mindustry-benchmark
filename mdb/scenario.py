"""Scenario YAML loader and validation (spec: "Game modes and scenario specification").

A scenario names a map, rule overrides, slots, budgets and a scoring rule. This module checks the structure and the
types; the ``rules`` block is validated against the v160.7 ``Rules`` schema by the worker at load time
(``invalid_rules`` with ``did_you_mean``).
"""

from __future__ import annotations

import difflib
import hashlib
import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
SCENARIO_DIR = REPO_ROOT / "scenarios"
# Environment variable naming extra scenario roots (os.pathsep separated) that are mounted at run time and never
# committed: the private pack (spec "Fairness": contamination). Same layout as scenarios/ (<family>/<name>.yaml,
# maps/, sets/, baselines.json). Ids must be unique across roots; the public root wins on a clash.
PRIVATE_ENV = "MDB_PRIVATE_SCENARIOS"

MODES = ("survival", "attack", "pvp", "sandbox", "campaign")
# waves_survived: survival; attack: win + speed, partial credit = enemy core health removed; item_rate: items delivered
# to the cores per game minute over the last window; power_rate: mean power produced over the last window.
METRICS = ("waves_survived", "attack", "item_rate", "power_rate", "campaign")
PACKS = ("dev", "private")
BASELINES_FILE = "baselines.json"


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
    """One agent seat. ``tools``: ``default`` (every tool of the mode) or an allowlist of tool names and/or tool groups
    (session, wait, status, observe, action, mlog, notes, reference, campaign); the session tools, ``wait``, ``get_status``,
    the notes tools and ``api_manual`` stay available either way. ``visibility`` and ``unfilled`` are reserved for
    multi-agent play (deferred): only ``full`` / ``forfeit`` are accepted."""

    team: str
    role: str = "commander"
    tools: str | tuple[str, ...] = "default"
    visibility: str = "full"
    unfilled: str = "forfeit"


@dataclass(frozen=True)
class Scoring:
    metric: str = "waves_survived"
    target: int = (
        15  # waves for survival; informational target rate (items or power per minute/second) for production
    )
    items: tuple[str, ...] = ()  # item_rate: the items whose deliveries are summed
    window_minutes: float = 5.0  # item_rate / power_rate: the last N game minutes before the episode ends
    # raw metric of the idle agent and of the scripted reference bot. Written by `mdb baseline generate` into the
    # root's baselines.json (not hand-typed); the YAML may override them for experiments.
    idle_baseline: float | None = None
    reference: float | None = None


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
    pack: str = "dev"  # "dev": the public development pack; "private": the operator's private pack
    map_file: str = ""  # absolute path of a custom .msav (map: maps/<name>.msav), resolved at load
    map_sha256: str = ""
    campaign: dict[str, Any] = field(default_factory=dict)  # mode "campaign": see mdb/campaign.py
    path: str = ""

    def to_json(self) -> dict[str, Any]:
        d = _jsonable(self)
        d.pop("path", None)
        return d


def pack_info(sc: Scenario) -> dict[str, Any]:
    """Which scenario pack and revision an episode was drawn from (``server_info``, ``episode.json``): the pack name
    (``dev`` public, ``private``), the benchmark revision it ships with, and digests of the scenario file and its map,
    so a changed scenario or map is visible in every log (spec "Version pinning": "scenario-pack version")."""
    from .pins import BENCHMARK_REVISION

    out: dict[str, Any] = {"pack": sc.pack, "revision": BENCHMARK_REVISION, "scenario": sc.id}
    if sc.path and Path(sc.path).is_file():
        out["scenario_sha256"] = hashlib.sha256(Path(sc.path).read_bytes()).hexdigest()
    if sc.map_sha256:
        out["map_sha256"] = sc.map_sha256
    return out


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


TOOL_GROUPS = ("session", "wait", "status", "observe", "action", "mlog", "notes", "reference", "campaign")


def _tool_allowlist(where: str, v: Any) -> str | tuple[str, ...]:
    """``default`` or a list of tool names / groups (checked against the registry, with did-you-mean)."""
    if v == "default":
        return "default"
    if not isinstance(v, list) or not v or not all(isinstance(x, str) for x in v):
        raise ScenarioError(f"{where}: expected 'default' or a non-empty list of tool names / groups")
    from .tools import TOOL_BY_NAME

    known = sorted(set(TOOL_BY_NAME) | set(TOOL_GROUPS))
    for x in v:
        if x not in known:
            near = difflib.get_close_matches(x, known, n=3)
            raise ScenarioError(
                f"{where}: unknown tool or group '{x}'"
                + (f"; did you mean {', '.join(near)}?" if near else "")
            )
    return tuple(v)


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
            "knowledge",
            "knowledge_tools",
            "show_objectives",
            "pack",
            "map_file",
            "map_sha256",
            "campaign",
        },
    )
    for req in ("id", "map"):
        if not isinstance(data.get(req), str) or not data[req]:
            raise ScenarioError(f"scenario: '{req}' is required (string)")
    mode = data.get("mode", "survival")
    if mode == "mlog":
        raise ScenarioError(
            "scenario.mode: 'mlog' is reserved for the mlog-only track (deferred); "
            f"use one of {', '.join(MODES)} (processors work in any mode)"
        )
    if mode not in MODES:
        raise ScenarioError(f"scenario.mode: '{mode}' is not one of {', '.join(MODES)}")
    rules = data.get("rules") or {}
    if not isinstance(rules, dict):
        raise ScenarioError("scenario.rules: expected a mapping of Rules fields")
    if rules.get("fog") is True:
        raise ScenarioError("scenario.rules.fog: fog is deferred; leave it false")
    # Reserved names of deferred features (spec "v1 scope"): accepted by the parser so scenarios written for later versions
    # fail with an explanation instead of "unknown key", and rejected until the feature exists.
    if data.get("knowledge", "on") != "on":
        raise ScenarioError(
            f"scenario.knowledge: '{data['knowledge']}' is reserved for the closed-book and open-book variants (deferred); "
            "v1 always runs with the reference on (leave it out, or 'on')"
        )
    if data.get("knowledge_tools", True) is not True:
        raise ScenarioError(
            "scenario.knowledge_tools: false would switch the knowledge tools off (the closed-book variant, deferred); "
            "v1 always runs with the reference on"
        )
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
        _check_keys(f"scenario.slots[{i}]", s, {"team", "role", "tools", "visibility", "unfilled"})
        if not isinstance(s.get("team"), str):
            raise ScenarioError(f"scenario.slots[{i}].team: required (team name, e.g. sharded)")
        if s.get("visibility", "full") != "full":
            raise ScenarioError(
                f"scenario.slots[{i}].visibility: '{s['visibility']}' is reserved (fog of war and per-slot visibility are deferred); use 'full'"
            )
        if s.get("unfilled", "forfeit") != "forfeit":
            raise ScenarioError(
                f"scenario.slots[{i}].unfilled: '{s['unfilled']}' is reserved for multi-agent play (deferred); "
                "v1 forfeits a slot that never joins"
            )
        slots.append(
            SlotSpec(
                team=s["team"],
                role=str(s.get("role", "commander")),
                tools=_tool_allowlist(f"scenario.slots[{i}].tools", s.get("tools", "default")),
            )
        )
    if len(slots) > 1:
        raise ScenarioError(
            "scenario.slots: only one slot is supported in v1 (multi-agent teams and PvP are deferred; "
            "slot roles and tool allowlists are already part of the format)"
        )

    t = data.get("timing") or {}
    if not isinstance(t, dict):
        raise ScenarioError("scenario.timing: expected a mapping")
    tf = set(Timing.__dataclass_fields__)
    _check_keys("scenario.timing", t, tf | {"ticks_per_1k_output_tokens"})
    if t.get("mode", "lockstep") != "lockstep":
        mode_name = t.get("mode")
        why = {
            "token_clock": "the token-clock mode (game ticks charged per output token) is deferred",
            "real_time": "the real-time mode (exhibition only, never scored) is deferred",
        }.get(str(mode_name), "")
        raise ScenarioError(
            f"scenario.timing.mode: '{mode_name}' is not available; only 'lockstep' is implemented in v1"
            + (f" ({why}; the name is reserved)" if why else " (reserved: token_clock, real_time)")
        )
    if "ticks_per_1k_output_tokens" in t:
        raise ScenarioError(
            "scenario.timing.ticks_per_1k_output_tokens: reserved for timing.mode token_clock (deferred); lockstep has no token charge"
        )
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
    _check_keys(
        "scenario.scoring",
        sc,
        {"metric", "target", "items", "window_minutes", "idle_baseline", "reference"},
    )
    metric = sc.get("metric", "waves_survived")
    if metric == "mlog":
        raise ScenarioError(
            "scenario.scoring.metric: 'mlog' (fraction of hidden test cases a program passes) is reserved for the "
            f"mlog-only track (deferred); use one of {', '.join(METRICS)}"
        )
    if metric not in METRICS:
        raise ScenarioError(
            f"scenario.scoring.metric: '{metric}' is not implemented; use one of {', '.join(METRICS)}"
        )
    default_target = rules.get("winWave", 15) if metric == "waves_survived" else 0
    target = _num("scoring.target", sc.get("target", default_target), 0, 1e9, integer=False)
    target = int(target) if float(target).is_integer() else target
    items = sc.get("items", [])
    if isinstance(items, str):
        items = [items]
    if not isinstance(items, list) or not all(isinstance(i, str) for i in items):
        raise ScenarioError("scenario.scoring.items: expected a list of item names")
    if metric == "item_rate" and not items:
        raise ScenarioError("scenario.scoring.items: item_rate needs at least one item (e.g. [copper])")
    idle = sc.get("idle_baseline")
    ref = sc.get("reference")
    pack = data.get("pack", "dev")
    if pack not in PACKS:
        raise ScenarioError(f"scenario.pack: '{pack}' is not one of {', '.join(PACKS)}")
    scoring = Scoring(
        metric=metric,
        target=target,
        items=tuple(items),
        window_minutes=_num("scoring.window_minutes", sc.get("window_minutes", 5.0), 0.5, 600, integer=False),
        idle_baseline=None if idle is None else _num("scoring.idle_baseline", idle, 0, 1e9, integer=False),
        reference=None if ref is None else _num("scoring.reference", ref, 0, 1e9, integer=False),
    )

    campaign: dict[str, Any] = {}
    if mode == "campaign":
        from .campaign import parse_spec

        if metric != "campaign":
            raise ScenarioError("scenario.scoring.metric: campaign scenarios use metric: campaign")
        campaign = parse_spec(data.get("campaign"))
    elif metric == "campaign" or data.get("campaign"):
        raise ScenarioError("scenario.campaign / metric campaign need mode: campaign")

    map_name = data["map"]
    if not map_name.endswith(".msav"):
        map_name = map_name.split("/")[
            -1
        ]  # "serpulo/groundZero" -> "groundZero"; custom maps keep "maps/<name>.msav"
    return Scenario(
        id=data["id"],
        map=map_name,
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
        pack=pack,
        map_file=str(data.get("map_file", "")),
        map_sha256=str(data.get("map_sha256", "")),
        campaign=campaign,
        path=path,
    )


def scenario_roots(root: Path | None = None) -> list[tuple[Path, str]]:
    """``[(root, pack)]``: the given root alone, or the public ``scenarios/`` plus every ``$MDB_PRIVATE_SCENARIOS`` root."""
    if root is not None:
        return [(root, "dev")]
    roots = [(SCENARIO_DIR, "dev")]
    for p in os.environ.get(PRIVATE_ENV, "").split(os.pathsep):
        if p.strip():
            roots.append((Path(p.strip()).expanduser(), "private"))
    return roots


def list_scenarios(root: Path | None = None) -> list[str]:
    out: list[str] = []
    for r, _pack in scenario_roots(root):
        # sets/ holds scenario-set lists (see mdb/run.py), not scenarios; deprecated/ keeps retired YAMLs as a record
        out += [
            str(p.relative_to(r).with_suffix(""))
            for p in r.glob("**/*.yaml")
            if p.relative_to(r).parts[0] not in ("sets", "maps", "deprecated")
        ]
    return sorted(set(out))


def load_baselines(root: Path) -> dict[str, Any]:
    f = root / BASELINES_FILE
    if not f.is_file():
        return {}
    try:
        return json.loads(f.read_text())
    except json.JSONDecodeError as e:
        raise ScenarioError(f"{f}: invalid JSON: {e}") from e


def _find(ref: str | Path, root: Path | None) -> tuple[Path, Path, str] | None:
    """(yaml path, root it belongs to, pack) for a scenario id or a file path."""
    p = Path(ref)
    if p.suffix in (".yaml", ".yml") and p.is_file():
        for r, pack in scenario_roots(root):
            try:
                p.resolve().relative_to(r.resolve())
                return p, r, pack
            except ValueError:
                continue
        return p, p.parent.parent, "dev"
    for r, pack in scenario_roots(root):
        q = r / f"{ref}.yaml"
        if q.is_file():
            return q, r, pack
    return None


def load_scenario(ref: str | Path, root: Path | None = None) -> Scenario:
    """Load by id (``survival/ground-zero-15``) from ``scenarios/`` (then the private roots) or by file path.

    Baselines come from the root's ``baselines.json`` unless the YAML sets them; a custom map (``map: maps/x.msav``)
    is resolved against the root and hashed.
    """
    found = _find(ref, root)
    if found is None:
        known = list_scenarios(root)
        near = difflib.get_close_matches(str(ref), known, n=3)
        raise ScenarioError(
            f"scenario '{ref}' not found under {', '.join(str(r) for r, _ in scenario_roots(root))}"
            + (f"; did you mean {', '.join(near)}?" if near else "")
        )
    p, base, pack = found
    try:
        data = yaml.safe_load(p.read_text())
    except yaml.YAMLError as e:
        raise ScenarioError(f"{p}: invalid YAML: {e}") from e
    if isinstance(data, dict):
        data.setdefault("pack", pack)
        if isinstance(data.get("map"), str) and data["map"].endswith(".msav"):
            mf = (base / data["map"]).resolve()
            if not mf.is_file():
                raise ScenarioError(
                    f"{p}: map file {data['map']} not found under {base} (generate maps with `mdb mapgen`)"
                )
            data["map_file"] = str(mf)
            data["map_sha256"] = hashlib.sha256(mf.read_bytes()).hexdigest()
        sc = data.setdefault("scoring", {}) or {}
        if isinstance(sc, dict) and isinstance(data.get("id"), str):
            b = load_baselines(base).get(data["id"]) or {}
            if "idle_baseline" not in sc and b.get("idle"):
                sc["idle_baseline"] = b["idle"]["mean"]
            if "reference" not in sc and b.get("reference"):
                sc["reference"] = b["reference"]["mean"]
            data["scoring"] = sc
        camp = data.get("campaign")
        if data.get("mode") == "campaign" and isinstance(camp, dict) and camp.get("checkpoint"):
            from .campaign import checkpoint_sha256

            cp = (base / str(camp["checkpoint"])).resolve()
            if not cp.is_dir():
                raise ScenarioError(f"{p}: campaign.checkpoint {camp['checkpoint']} not found under {base}")
            camp = {**camp, "checkpoint_dir": str(cp), "checkpoint_sha256": checkpoint_sha256(cp)}
            data["campaign"] = camp
    return parse_scenario(data, str(p))
