"""Serpulo campaign episodes (spec "Campaign mode").

The worker (``mdb.worker.campaign``) re-implements the client-only campaign code: sector saves, launching, research,
automatic unlocks, capture and loss. This module is the service side:

* :class:`CampaignEpisode` - an :class:`~mdb.episode.Episode` whose world is the whole campaign. It owns a data directory
  (``runs/<episode>/data``: ``settings.bin`` + ``saves/``), starts the worker in campaign mode, adds the campaign tools,
  logs every state-changing campaign call to ``campaign.jsonl`` (``mdb replay`` re-applies them in order) and scores the
  episode from the captured sectors and the researched tech nodes.
* checkpoints - a checkpoint is a copy of ``settings.bin`` + ``saves/*.msav``; restoring one means copying it into the data
  directory of a fresh worker JVM (:func:`copy_checkpoint`). Published chapter checkpoints live in ``scenarios/checkpoints``.
* scoring - the episode *passes* when every ladder sector the scenario names is captured (:func:`pass_names`); it then ends. The
  per-sector capture moments are reported as ``milestones``. :func:`score_campaign` keeps the weighted fractions (ladder, reach,
  tech) as secondary diagnostics; ties are broken by campaign game time used.

Hidden community presets (``sector-serpulo-<id>`` and three extra named ones) never count: they have no tech-tree node and
are not part of the ladder (docs/STATUS.md, 2026-11-05 campaign entry).
"""

from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path
from typing import Any

from .api_types import ApiError
from .episode import Episode, Slot
from .scenario import Scenario, ScenarioError

PLANETS = ("serpulo",)
SPEC_KEYS = {
    "planet",
    "checkpoint",
    "checkpoint_dir",
    "checkpoint_sha256",
    "ladder",
    "reach",
    "tech",
    "weights",
    "goal",
}
DEFAULT_WEIGHTS = {"ladder": 0.8, "tech": 0.2}
CHECKPOINT_META = "checkpoint.json"


# ---------------------------------------------------------------------- scenario spec


def parse_spec(spec: Any, where: str = "scenario.campaign") -> dict[str, Any]:
    """Validate the ``campaign:`` block of a scenario YAML and return it with defaults filled in."""
    if not isinstance(spec, dict):
        spec = {}
    for k in spec:
        if k not in SPEC_KEYS:
            raise ScenarioError(f"{where}: unknown key '{k}'; accepted: {', '.join(sorted(SPEC_KEYS))}")
    out = dict(spec)
    out.setdefault("planet", "serpulo")
    if out["planet"] not in PLANETS:
        raise ScenarioError(f"{where}.planet: '{out['planet']}' is not available; v1 is Serpulo only")
    out.setdefault("ladder", "all")
    out.setdefault("tech", "all")
    out.setdefault("reach", [])
    for key in ("ladder", "tech"):
        v = out[key]
        ok = v in ("all", "none") or (isinstance(v, list) and all(isinstance(x, str) for x in v))
        if not ok:
            raise ScenarioError(f"{where}.{key}: expected all, none or a list of names")
    if not isinstance(out["reach"], list) or not all(isinstance(x, str) for x in out["reach"]):
        raise ScenarioError(f"{where}.reach: expected a list of sector names")
    w = out.get("weights")
    if w is None:
        w = {}
        if out["ladder"] != "none":
            w["ladder"] = DEFAULT_WEIGHTS["ladder"]
        if out["tech"] != "none":
            w["tech"] = DEFAULT_WEIGHTS["tech"]
        if out["reach"]:
            w["reach"] = 0.0
    if (
        not isinstance(w, dict)
        or not set(w) <= {"ladder", "reach", "tech"}
        or not all(isinstance(x, (int, float)) and x >= 0 for x in w.values())
    ):
        raise ScenarioError(f"{where}.weights: expected {{ladder, reach, tech}} non-negative numbers")
    out["weights"] = {k: float(v) for k, v in w.items()}
    if sum(out["weights"].values()) <= 0:
        raise ScenarioError(f"{where}.weights: need at least one positive weight")
    return out


def checkpoint_sha256(path: Path) -> str:
    """Hash of the files that define a checkpoint (settings.bin and the sector saves, not backups or metadata)."""
    h = hashlib.sha256()
    for f in checkpoint_files(path):
        h.update(f.relative_to(path).as_posix().encode())
        h.update(f.read_bytes())
    return h.hexdigest()


def checkpoint_files(path: Path) -> list[Path]:
    files = []
    s = path / "settings.bin"
    if s.is_file():
        files.append(s)
    saves = path / "saves"
    if saves.is_dir():
        files += sorted(f for f in saves.glob("sector-*.msav") if "backup" not in f.name)
    return files


def copy_checkpoint(src: Path | None, dst: Path) -> None:
    """Restore a checkpoint: ``dst`` becomes a data directory holding exactly the checkpoint's settings and saves."""
    if dst.exists():
        shutil.rmtree(dst)
    dst.mkdir(parents=True)
    if src is None:
        return
    for f in checkpoint_files(src):
        target = dst / f.relative_to(src)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(f, target)


def make_checkpoint(data_dir: Path, out: Path, *, name: str, description: str = "", source: str = "") -> Path:
    """Publish ``data_dir`` (a finished or flushed campaign data directory) as checkpoint ``out``."""
    copy_checkpoint(data_dir, out)
    meta = {
        "name": name,
        "description": description,
        "source": source,
        "files": [f.relative_to(out).as_posix() for f in checkpoint_files(out)],
        "sha256": checkpoint_sha256(out),
    }
    (out / CHECKPOINT_META).write_text(json.dumps(meta, indent=1) + "\n")
    return out


# ---------------------------------------------------------------------- scoring


def _weight(difficulty: float) -> float:
    return max(1.0, float(difficulty))


def score_components(spec: dict[str, Any], cs: dict[str, Any]) -> dict[str, Any]:
    """Fractions in 0..1 per component from the worker's ``campaign_score`` result."""
    presets = {p["preset"]: p for p in cs.get("presets", [])}
    comp: dict[str, Any] = {}
    ladder = spec["ladder"]
    names = [] if ladder == "none" else (sorted(presets) if ladder == "all" else list(ladder))
    names = [n for n in names if n in presets]
    if names:
        tot = sum(_weight(presets[n]["difficulty"]) for n in names)
        got = sum(_weight(presets[n]["difficulty"]) for n in names if presets[n]["captured"])
        comp["ladder"] = {
            "frac": round(got / tot, 4),
            "captured": [n for n in names if presets[n]["captured"]],
            "of": len(names),
        }
    reach = [n for n in spec.get("reach", []) if n in presets]
    if reach:
        got_r = [n for n in reach if presets[n]["state"] in ("base", "captured")]
        comp["reach"] = {"frac": round(len(got_r) / len(reach), 4), "reached": got_r, "of": len(reach)}
    tech = spec["tech"]
    if tech == "all":
        total = max(1, int(cs.get("tech_total", 0)))
        comp["tech"] = {
            "frac": round(int(cs.get("tech_done", 0)) / total, 4),
            "done": cs.get("tech_done", 0),
            "of": total,
        }
    elif tech != "none":
        nodes = cs.get("nodes", {})
        done = [n for n in tech if nodes.get(n)]
        comp["tech"] = {"frac": round(len(done) / max(1, len(tech)), 4), "done": len(done), "of": len(tech)}
    return comp


def pass_names(spec: dict[str, Any], cs: dict[str, Any]) -> list[str]:
    """The sectors that must be captured to pass: the scenario's ladder (``all`` = every named sector the worker lists)."""
    presets = {p["preset"] for p in cs.get("presets", [])}
    ladder = spec["ladder"]
    names = [] if ladder == "none" else (sorted(presets) if ladder == "all" else list(ladder))
    return [n for n in names if n in presets]


def captured_names(cs: dict[str, Any]) -> list[str]:
    return [p["preset"] for p in cs.get("presets", []) if p.get("captured")]


def campaign_passed(spec: dict[str, Any], cs: dict[str, Any]) -> bool:
    need = pass_names(spec, cs)
    return bool(need) and set(need) <= set(captured_names(cs))


def score_campaign(scenario: Scenario, cs: dict[str, Any], ticks: int) -> dict[str, Any]:
    """The episode score: ``passed`` (every ladder sector captured) and, as diagnostics, ``raw`` (0..1, the weighted fractions of
    the ladder, reached sectors and tech nodes) with its ``components``. Tie-break: campaign game ticks used (fewer is better)."""
    spec = scenario.campaign
    comp = score_components(spec, cs)
    w = spec["weights"]
    used = {k: w.get(k, 0.0) for k in comp}
    tot = sum(used.values())
    raw = round(sum(used[k] * comp[k]["frac"] for k in comp) / tot, 4) if tot > 0 else 0.0
    s: dict[str, Any] = {
        "passed": campaign_passed(spec, cs),
        "raw": raw,
        "metric": "campaign",
        "target": 1.0,
        "components": {k: v for k, v in comp.items()},
        "tie_breaks": {"ticks_used": ticks},
    }
    need = pass_names(spec, cs)
    s["pass_sectors"] = {"needed": len(need), "captured": len([n for n in need if n in captured_names(cs)])}
    if cs.get("lost"):
        s["sectors_lost"] = cs["lost"]
    return s


def required_nodes(spec: dict[str, Any]) -> list[str]:
    return list(spec["tech"]) if isinstance(spec["tech"], list) else []


def objective_text(scenario: Scenario) -> str:
    spec = scenario.campaign
    what = "every named Serpulo sector" if spec["ladder"] == "all" else ", ".join(spec["ladder"])
    extra = []
    if spec.get("reach"):
        extra.append(f"a base in {', '.join(spec['reach'])}")
    if spec["tech"] == "all":
        extra.append("research")
    elif spec["tech"] != "none":
        extra.append(f"researching {', '.join(spec['tech'])}")
    h = scenario.timing.max_ticks / 3600 / 60
    return (
        f"Play the Serpulo campaign. Pass: capture {what}"
        + (
            " (the episode ends when the last one falls; each capture is reported with the effort it took)"
            if spec["ladder"] == "all"
            else " (the episode ends when it is captured)"
        )
        + ". A sector is captured when its waves are survived (or its enemy cores destroyed); a destroyed core loses the sector. "
        + (f"{' and '.join(extra).capitalize()} help but are not required. " if extra else "")
        + f"Budget: {scenario.timing.max_ticks / 3600:.0f} game minutes ({h:.1f} h) of campaign time, plus turn and tool limits. "
        "The result is pass or fail plus the tool calls, turns and game time you needed."
    )


# ---------------------------------------------------------------------- the episode


class CampaignEpisode(Episode):
    def __init__(self, *a: Any, **kw: Any):
        super().__init__(*a, **kw)
        self._camp_seq = 0
        self.milestones: list[
            dict[str, Any]
        ] = []  # captures during this run: sector + effort counters at the capture
        self._captured_now = False
        self.campaign_final: dict[str, Any] | None = None
        spec = self.scenario.campaign
        self.extra_info = {
            **self.extra_info,
            "campaign": {
                k: spec.get(k)
                for k in ("planet", "checkpoint", "checkpoint_sha256", "ladder", "tech", "reach", "weights")
            },
        }

    # ---- lifecycle

    def start(self) -> None:
        with self.lock:
            self.phase = "loading"
            try:
                data = self.run_dir / "data"
                src = self.scenario.campaign.get("checkpoint_dir")
                copy_checkpoint(Path(src) if src else None, data)
                # replay starts from this copy, so a published checkpoint can change without breaking old logs
                copy_checkpoint(data, self.run_dir / "campaign-start")
                self.worker = self._factory(data)
                if hasattr(self.worker, "campaign"):
                    self.worker.campaign = True
                self.worker_info = self.worker.start() or {}
                self.load_info = self.worker.call("campaign_start", {"seed": self.seed})
                for s in self.slots:
                    self.worker.call("add_player", {"slot": s.index, "team": s.team, "name": s.name})
                self.map_info = self.worker.call("map_info")
                snap = self.worker.snapshot()
                self.runlog.write_bytes("initial.msav", snap["save"])
                self.runlog.write_json("initial.extras.json", snap.get("extras") or {})
                self.initial_state_hash = (self.worker.state_hash() or {}).get("state_hash")
            except Exception as e:
                self.error = f"{type(e).__name__}: {e}"
                self._abort_worker()
                self.phase = "recycled"
                self.finish_reason = "engine_error"
                raise
            self.tick = int(self.load_info.get("tick", 0))
            now = self.clock()
            for s in self.slots:
                s.turn_started = now
            self.phase = "waiting_for_agents"
            self.t_created = now
            self._write_episode_json()

    def _ends_on_game_over(self) -> bool:
        return False  # losing a sector is not the end of the campaign; the agent launches somewhere else

    def _finish(self, reason: str) -> None:
        if self.finished:
            return
        self._cs_final: dict[str, Any] = {"presets": [], "tech_done": 0, "tech_total": 1}
        if self.worker is not None and reason != "engine_error":
            try:
                self.worker.call("campaign_flush")
                self._cs_final = self._campaign_score()
            except Exception as e:  # noqa: BLE001
                self.error = self.error or f"campaign score failed: {e}"
        super()._finish(reason)
        if self.result is not None:
            self.campaign_final = self._cs_final
            self.result["milestones"] = self.milestones
            self.runlog.write_json("metrics.json", self.result)

    def _final_score(self, outcome: dict[str, Any]) -> dict[str, Any]:
        outcome["campaign"] = self._cs_final
        return score_campaign(self.scenario, self._cs_final, self.tick)

    def _absorb_events(self, events: list[dict[str, Any]]) -> None:
        super()._absorb_events(events)
        for e in events:
            if e.get("type") == "sector_captured":
                self._captured_now = True
                if all(m["sector"] != e.get("sector") for m in self.milestones):
                    m = self._pass_marker()  # called inside the wait: this turn is not counted yet
                    self.milestones.append({"sector": e.get("sector"), **m, "turns": m["turns"] + 1})

    def _pass_holds_now(self) -> bool:
        if not self._captured_now:  # the pass condition only changes when a sector is captured
            return False
        self._captured_now = False
        try:
            return campaign_passed(self.scenario.campaign, self._campaign_score())
        except Exception:  # noqa: BLE001
            return False

    # ---- scoring

    def _campaign_score(self) -> dict[str, Any]:
        nodes = required_nodes(self.scenario.campaign)
        return self.worker.call("campaign_score", {"nodes": nodes} if nodes else {})

    def _score_so_far(self) -> dict[str, Any]:
        if self.result is not None:
            return {
                "metric": "campaign",
                "passed": self.result["passed"],
                "so_far": self.result["score"]["raw"],
                "target": 1.0,
            }
        try:
            s = score_campaign(self.scenario, self._campaign_score(), self.tick)
        except Exception:  # noqa: BLE001
            return {"metric": "campaign", "so_far": 0.0, "target": 1.0}
        return {
            "metric": "campaign",
            "passed": s["passed"],
            "so_far": s["raw"],
            "target": 1.0,
            "sectors": s["pass_sectors"],
            "parts": {k: v["frac"] for k, v in s["components"].items()},
        }

    # ---- briefing, digest

    def _t_get_briefing(self, slot: Slot, args: dict[str, Any]) -> dict[str, Any]:
        d = super()._t_get_briefing(slot, args)
        d["briefing"] = (
            d.get("briefing", "")
            + "\nCampaign rules: difficulty normal, no invasions. Blocks you have not researched cannot be built (not_unlocked); tech_tree shows what is researchable. "
            "Research is paid from the items of all your bases pooled; a base you leave keeps producing. mine(x,y) mines ore by hand. "
            "wait(until={research_affordable:true}) stops when a node becomes affordable. A destroyed core loses the sector (groundZero can always be re-entered)."
        ).strip()
        return d

    def _digest(self, slot: Slot, **kw: Any) -> dict[str, Any]:
        out = super()._digest(slot, **kw)
        ms = self.worker.call("mine_status", {"slot": slot.index})
        if ms.get("mining"):
            out.setdefault("me", {})["mining"] = f"{ms.get('item')} at {ms.get('x')},{ms.get('y')}"
        if out.get("game_over"):
            out["sector_lost"] = (
                "your core was destroyed; launch(<sector>) to continue (groundZero can always be re-entered)"
            )
        return out

    # ---- campaign tools

    def _log_op(self, op: str, args: dict[str, Any], result: dict[str, Any]) -> None:
        self._camp_seq += 1
        self.runlog.append(
            "campaign.jsonl",
            {
                "seq": self._camp_seq,
                "after_turn": self.turns_done,
                "tick": self.tick,
                "op": op,
                "args": args,
                "result": result,
            },
        )

    def _t_campaign_overview(self, slot: Slot, a: dict[str, Any]) -> dict[str, Any]:
        return self.worker.call("campaign_overview")

    def _t_sector_info(self, slot: Slot, a: dict[str, Any]) -> dict[str, Any]:
        return self.worker.call("sector_info", {"sector": a["sector"]})

    def _t_tech_tree(self, slot: Slot, a: dict[str, Any]) -> dict[str, Any]:
        p = {k: v for k, v in a.items() if v is not None}
        return self.worker.call("tech_tree", p)

    def _t_research(self, slot: Slot, a: dict[str, Any]) -> dict[str, Any]:
        r = self.worker.call("research", {"node": a["node"]})
        self._log_op(
            "research", {"node": a["node"]}, {"unlocked": r.get("unlocked"), "spent": r.get("spent")}
        )
        return r

    def _t_launch(self, slot: Slot, a: dict[str, Any]) -> dict[str, Any]:
        p = {k: v for k, v in a.items() if v is not None}
        r = self.worker.call("launch", p)
        self._log_op(
            "launch", p, {"sector": r.get("sector"), "from_save": r.get("from_save"), "tick": r.get("tick")}
        )
        for s in self.slots:  # queued plans belong to the sector we left
            s.pending.clear()
            s.prev_items = None
            s.prev_delivered = None  # the new sector counts deliveries from zero
            s.sections.clear()
            s.rates = {}
            s.income = {}
        self.tick = int(r.get("tick", self.tick))
        self.load_info = {**self.load_info, "rules": r.get("rules", {})}
        self.map_info = self.worker.call("map_info")
        self.wave = int(r.get("wave", 1))
        r.pop("rules", None)
        r["next"] = "Call get_status / get_map_info; the game stays paused until your next wait()."
        return r

    def _t_mine(self, slot: Slot, a: dict[str, Any]) -> dict[str, Any]:
        p: dict[str, Any] = {"slot": slot.index}
        if "x" in a and "y" in a:
            p.update(x=a["x"], y=a["y"])
        elif "x" in a or "y" in a:
            raise ApiError("invalid_params", "mine needs both x and y (or neither to stop)")
        r = self.worker.call("mine", p)
        self._log_op("mine", p, {"mining": r.get("mining"), "item": r.get("item")})
        return r

    def _t_travel_to_planet(self, slot: Slot, a: dict[str, Any]) -> dict[str, Any]:
        raise ApiError(
            "not_permitted",
            f"travel_to_planet('{a['planet']}') is not available: this benchmark version plays Serpulo only (Erekir is deferred)",
            planet=a["planet"],
        )

    # ---- reference tools: unlocked / researchable flags

    def _reference_tool(self, name: str) -> Any:
        base = super()._reference_tool(name)
        if name not in ("lookup", "list_content"):
            return base

        def run(slot: Slot, args: dict[str, Any]) -> dict[str, Any]:
            if name == "list_content":
                from . import reference

                rules = self.load_info.get("rules", {}) if isinstance(self.load_info, dict) else {}
                flags = self.worker.call("tech_flags")
                ctx = reference.Ctx(rules=rules, campaign=True)
                ctx.unlocked = set(flags["unlocked"])
                return reference.call(name, args, ctx)
            out = base(slot, args)
            self._add_flags(out)
            return out

        return run

    def _add_flags(self, rec: dict[str, Any]) -> None:
        from . import reference

        n = rec.get("name")
        nodes = {x["name"] for x in reference.load().tech["nodes"]}
        if n not in nodes:
            return
        flags = self.worker.call("tech_flags")
        rec["unlocked"] = n in flags["unlocked"]
        rec["researchable"] = n in flags["researchable"]
        state = (
            "unlocked"
            if rec["unlocked"]
            else "researchable now"
            if rec["researchable"]
            else "locked (see tech_tree)"
        )
        if "text" in rec:
            rec["text"] += f"\ncampaign: {state}"


def fingerprint_extra(scenario: Scenario) -> str:
    """Baseline fingerprint of everything campaign-specific: the worker's campaign package, this module family and the
    checkpoint the scenario starts from (``mdb baseline`` marks a baseline stale when any of it changes)."""
    from .baselines import _code, _sha
    from .scenario import REPO_ROOT

    parts = [
        f.name.encode() + f.read_bytes()
        for f in sorted((REPO_ROOT / "worker/src/main/java/mdb/worker/campaign").glob("*.java"))
        if f.name != "PresetDump.java"
    ]
    for name in ("campaign.py", "campaign_tools.py", "campaign_bots.py"):
        parts.append(_code((Path(__file__).parent / name).read_bytes()))
    parts.append(str(scenario.campaign.get("checkpoint_sha256", "")).encode())
    return _sha(*parts)


# ---------------------------------------------------------------------- CLI


def cmd_campaign(args: Any) -> int:
    import subprocess
    import sys

    from .replay import resolve_run_dir
    from .scenario import REPO_ROOT, SCENARIO_DIR
    from .worker_client import ENGINE_ASSETS, ENGINE_JAR, WORKER_JAR, find_java

    if args.campaign_cmd == "presets":
        cp = ":".join([str(WORKER_JAR), str(ENGINE_JAR), str(ENGINE_ASSETS)])
        return subprocess.call(
            [
                find_java(),
                "-XX:+UseSerialGC",
                "-Xmx512m",
                "-cp",
                cp,
                "mdb.worker.campaign.PresetDump",
                "--out",
                str(REPO_ROOT / "reference" / "campaign_presets.json"),
            ]
        )
    try:
        run_dir = resolve_run_dir(args.episode, args.runs)
    except FileNotFoundError as e:
        sys.exit(str(e))
    ep = json.loads((run_dir / "episode.json").read_text())
    if ep.get("scenario", {}).get("mode") != "campaign":
        sys.exit(f"{run_dir.name} is not a campaign episode")
    if not (run_dir / "metrics.json").is_file():
        sys.exit(
            "the episode has not finished (its data directory is only complete after the final save); abort or finish it first"
        )
    root = Path(args.out_root) if args.out_root else SCENARIO_DIR / "checkpoints"
    out = make_checkpoint(
        run_dir / "data",
        root / args.name,
        name=args.name,
        description=args.description,
        source=f"{ep['scenario']['id']} seed {ep['seed']} ({run_dir.name})",
    )
    print(f"checkpoint {out} ({len(checkpoint_files(out))} files, sha256 {checkpoint_sha256(out)[:16]})")
    return 0
