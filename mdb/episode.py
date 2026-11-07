"""One episode of the game API service: worker process, slots, turn/budget logic, scoring and logs.

This module owns all game rules of the service layer (spec: "Sessions and episode lifecycle", "Timing model"). The MCP
adapter only translates; the worker owns the engine rules. Calls are synchronous and serialized per episode by a lock;
async callers run them in a thread.
"""

from __future__ import annotations

import base64
import difflib
import json
import logging
import re
import secrets
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import jsonschema

from . import manual, reference, render
from .api_types import ApiError, ToolResult, cap_untrusted, mark_text_config
from .pins import BENCHMARK_REVISION, PINNED_ARC_HASH, PINNED_ENGINE_COMMIT, engine_problems
from .runlog import RunLog
from .scenario import Scenario, pack_info
from .scoring import (
    OutcomeTracker,
    is_passed,
    needs_stats,
    objective_text,
    passes_live,
    progress,
    score_episode,
)
from .tools import POST_FINISH_OK, PRE_JOIN_OK, TOOL_BY_NAME
from .worker_client import WorkerClient, WorkerCrashed, WorkerError, WorkerTimeout

log = logging.getLogger("mdb.episode")

API_VERSION = "mdb-api/1"
# worker heap cap (AGENTS.md "Host limits"); MDB_WORKER_JVM_ARGS overrides
SERVICE_JVM_ARGS = ("-XX:+UseSerialGC", "-Xmx512m", "-Xss4m")
NOTES_LIMIT = 8192
NOTES_IN_DIGEST = 1200
KEYFRAME_EVERY_TURNS = 10
HAND_TRANSFER_RULE = (
    "transfer_items is the human hand-carry: you must be within 27 tiles of the building, carry one item type (alpha: 30 items), "
    "take and give are separate actions, and deposits are spaced by the engine's deposit cooldown (0.5 s, up to 2 s for some turrets); queued transfers run at that pace during the wait"
)
TRANSFER_EXTENSION_MAX_TICKS = 1800  # a wait is stretched at most this far to finish queued hand transfers
MAX_EVENTS = 12
PHASES = ("created", "loading", "waiting_for_agents", "running", "finished", "recycled")

BUILD_TOOLS = frozenset({"build", "build_line", "build_schematic"})
_VALIDATORS: dict[str, jsonschema.Draft202012Validator] = {}


def _validator(tool: str) -> jsonschema.Draft202012Validator:
    v = _VALIDATORS.get(tool)
    if v is None:
        v = _VALIDATORS[tool] = jsonschema.Draft202012Validator(TOOL_BY_NAME[tool].input_schema)
    return v


def _pt(v: Any) -> dict[str, int]:
    """Normalise {x,y} / [x,y] to {x,y}."""
    if isinstance(v, dict) and "x" in v and "y" in v:
        return {"x": v["x"], "y": v["y"]}
    if isinstance(v, (list, tuple)) and len(v) == 2:
        return {"x": v[0], "y": v[1]}
    raise ApiError("invalid_params", f"expected a tile as {{x,y}} or [x,y], got {v!r}")


def id_ranges(ids: list[int], prefix: str = "p") -> str:
    """[3,4,5,9] -> 'p3-p5,p9'."""
    out, i = [], 0
    ids = sorted(ids)
    while i < len(ids):
        j = i
        while j + 1 < len(ids) and ids[j + 1] == ids[j] + 1:
            j += 1
        out.append(f"{prefix}{ids[i]}" if i == j else f"{prefix}{ids[i]}-{prefix}{ids[j]}")
        i = j + 1
    return ",".join(out)


@dataclass
class Pending:
    id: int
    tool: str
    action: dict[str, Any]
    desc: str
    turn: int


@dataclass
class Slot:
    index: int
    token: str
    team: str
    role: str
    name: str = "agent"
    joined: bool = False
    resigned: bool = False
    pending: list[Pending] = field(default_factory=list)
    next_pid: int = 1
    notes: str = ""
    turn_calls: int = 0  # read+write calls since the last wait (free tools excluded)
    turn_action_calls: int = 0  # action calls that queued something since the last wait
    total_calls: int = 0
    tool_counts: dict[str, int] = field(
        default_factory=dict
    )  # calls per tool name (reference-tool usage report)
    turn_started: float = 0.0
    deadline_hit: bool = False
    mcp_versions: list[str] = field(
        default_factory=list
    )  # MCP revisions this slot's client used (docs/STATUS.md)
    notices: list[str] = field(default_factory=list)
    # digest state (changes since the last turn)
    prev_items: dict[str, int] | None = None
    prev_tick: int = 0
    rates: dict[str, int] = field(default_factory=dict)
    rate_paused: bool = False
    prev_delivered: dict[str, int] | None = None  # cumulative items blocks delivered into the core (income)
    income: dict[str, int] = field(default_factory=dict)  # per minute over the last wait
    sections: dict[str, str] = field(default_factory=dict)
    msg_since: int = 0
    msg_seen: set[str] = field(default_factory=set)
    # stats
    attempted: int = 0
    rejected: int = 0
    dropped: int = 0
    applied: int = 0
    mutating_calls: int = 0


class Episode:
    def __init__(
        self,
        episode_id: str,
        scenario: Scenario,
        seed: int,
        run_dir: Path,
        *,
        worker_factory: Callable[[Path], Any] | None = None,
        clock: Callable[[], float] = time.monotonic,
        extra_info: dict[str, Any] | None = None,
    ):
        self.id = episode_id
        self.scenario = scenario
        self.t = scenario.timing
        self.seed = seed
        self.run_dir = run_dir
        self.runlog = RunLog(run_dir)
        self._factory = worker_factory or (lambda d: WorkerClient(d, jvm_args=SERVICE_JVM_ARGS))
        self.clock = clock
        self.lock = threading.RLock()
        self.phase = "created"
        self.worker: Any = None
        self.worker_info: dict[str, Any] = {}
        self.load_info: dict[str, Any] = {}
        self.map_info: dict[str, Any] = {}
        self.tick = 0
        self.turns_done = 0
        self.wave = 1
        self.core_hp = 1.0
        self.slots: list[Slot] = []
        self.finish_reason: str | None = None
        self.result: dict[str, Any] | None = None
        self.tracker = OutcomeTracker()
        self.t_created = clock()
        self.t_wall0 = time.time()
        self.t_started: float | None = None
        self.t_finished: float | None = None
        self.forced_turns = 0
        self.passed_at: dict[str, int] | None = (
            None  # counters when the pass condition first held (scoring.py)
        )
        self.extra_info = extra_info or {}
        self.keyframes: list[dict[str, Any]] = []
        self.initial_state_hash: str | None = None
        self._submitted: list[dict[str, Any]] = []
        self.output_tokens = 0  # reported by the harness through the operator API (report_tokens)
        self.input_tokens = 0
        self._lookup_cache: dict[str, dict[str, Any]] = {}
        self.error: str | None = None
        self.mcp_mode = "pinned"  # MCP protocol mode of the service (mdb.mcp_protocol); set by the manager
        for i, spec in enumerate(scenario.slots):
            self.slots.append(
                Slot(
                    index=i, token=secrets.token_urlsafe(24), team=spec.team, role=spec.role, name=f"agent{i}"
                )
            )

    # ------------------------------------------------------------------ lifecycle

    def start(self) -> None:
        """Boot the worker, load the map, add the players. Leaves the episode in waiting_for_agents (game paused at tick 0)."""
        with self.lock:
            self.phase = "loading"
            try:
                self.worker = self._factory(self.run_dir / "data")
                self.worker_info = self.worker.start() or {}
                bad = engine_problems(self.worker_info.get("engine", {}))
                if bad:
                    raise RuntimeError("engine does not match the pinned build: " + "; ".join(bad))
                sc = self.scenario
                self.load_info = self.worker.load(
                    sc.map_file or sc.map, sc.mode, sc.rules or None, self.seed, sc.team_rules or None
                )
                for s in self.slots:
                    self.worker.call("add_player", {"slot": s.index, "team": s.team, "name": s.name})
                self.map_info = self.worker.call("map_info", {"overview": False})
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

    def _abort_worker(self) -> None:
        shots, self._shots = getattr(self, "_shots", None), None
        if shots is not None:
            shots.close()
        w, self.worker = self.worker, None
        if w is not None:
            try:
                w.close()
            except Exception:  # noqa: BLE001
                try:
                    w.kill()
                except Exception:  # noqa: BLE001
                    pass

    @property
    def finished(self) -> bool:
        return self.phase in ("finished", "recycled")

    def slot_by_token(self, token: str) -> Slot | None:
        for s in self.slots:
            if secrets.compare_digest(s.token, token):
                return s
        return None

    def mcp_protocol_info(self) -> dict[str, Any]:
        """Protocol mode plus the revision(s) each slot's client actually used (episode.json, metrics.json, server_info)."""
        from .mcp_protocol import describe

        d = describe(self.mcp_mode)
        d["negotiated"] = {str(s.index): list(s.mcp_versions) for s in self.slots if s.mcp_versions}
        return d

    def note_mcp_protocol(self, slot: Slot, version: str, mode: str | None = None) -> None:
        if version in slot.mcp_versions:
            return
        with self.lock:
            slot.mcp_versions.append(version)
            if self.finished and self.result is not None:
                self.result["mcp_protocol"] = self.mcp_protocol_info()
                self.runlog.write_json("metrics.json", self.result)
            if self.load_info:
                self._write_episode_json()

    def _write_episode_json(self) -> None:
        info = self.worker_info.get("engine", {}) if isinstance(self.worker_info, dict) else {}
        self.runlog.write_json(
            "episode.json",
            {
                "id": self.id,
                "api": API_VERSION,
                "scenario": self.scenario.to_json(),
                "seed": self.seed,
                "created_at": self.t_wall0,
                "engine": {**info, **self._pins()},
                "reference": reference.reference_identity(),
                "scenario_pack": pack_info(self.scenario),
                "worker": self.worker_info.get("worker", {}) if isinstance(self.worker_info, dict) else {},
                "map": {k: self.load_info.get(k) for k in ("map", "width", "height", "mode")},
                "slots": [{"index": s.index, "team": s.team, "role": s.role} for s in self.slots],
                "budgets": self._budgets(),
                "mcp_protocol": self.mcp_protocol_info(),
                "initial_state_hash": self.initial_state_hash,
                "load": self.load_info.get("rules"),
                **self.extra_info,
            },
        )

    def _reference_usage(self) -> dict[str, Any]:
        """Game-reference tool calls (lookup, read_manual, search_reference, ...): spec "Logged": reports show lookup use."""
        by_tool: dict[str, int] = {}
        for sl in self.slots:
            for name, n in sl.tool_counts.items():
                if name in reference.TOOL_NAMES:
                    by_tool[name] = by_tool.get(name, 0) + n
        return {"reference_calls": sum(by_tool.values()), "reference_by_tool": dict(sorted(by_tool.items()))}

    def _budgets(self) -> dict[str, Any]:
        t = self.t
        return {
            "max_ticks": t.max_ticks,
            "max_turns": t.max_turns,
            "max_tool_calls": t.max_tool_calls,
            "min_advance_ticks": t.min_advance_ticks,
            "action_cost_ticks": t.action_cost_ticks,
            "max_actions_per_call": t.max_actions_per_call,
            "max_calls_per_turn": t.max_calls_per_turn,
            "max_wait_ticks": t.max_wait_ticks,
            "turn_deadline_seconds": t.turn_deadline_seconds,
        }

    # ------------------------------------------------------------------ tool dispatch

    def call_tool(self, slot: Slot, name: str, args: dict[str, Any] | None) -> ToolResult:
        """Run one tool call for a slot. Never raises: errors come back as ``is_error`` results with stable codes."""
        args = args or {}
        wall0 = time.time()
        with self.lock:
            tick0 = self.tick
            try:
                data, image = self._dispatch(slot, name, args)
                data = cap_untrusted(
                    data
                )  # whatever a handler forgot: untrusted_text never exceeds 500 characters
                res = ToolResult(data=data, text=render.render(name, data), image_png=image)
            except ApiError as e:
                res = self._error_result(e)
            except WorkerError as e:
                res = self._error_result(ApiError(e.name, e.message))
            except (WorkerCrashed, WorkerTimeout) as e:
                log.error("episode %s: worker failed: %s", self.id, e)
                self.error = f"{type(e).__name__}: {e}"
                self._finish("engine_error")
                res = self._error_result(
                    ApiError(
                        "engine_error", "the game engine failed; the episode was ended", detail=str(e)[:300]
                    )
                )
            except Exception as e:  # noqa: BLE001 - a tool bug must not kill the service
                log.exception("episode %s: tool %s crashed", self.id, name)
                res = self._error_result(ApiError("internal_error", f"{type(e).__name__}: {e}"))
            if slot.notices and not res.is_error:
                res.data["notice"] = " ".join(slot.notices)
                res.text += "\nNOTICE: " + res.data["notice"]
                slot.notices.clear()
            self.runlog.append(
                "transcript.jsonl",
                {
                    "ts": round(wall0, 3),
                    "dt": round(time.time() - wall0, 4),
                    "tick": tick0,
                    "tick_after": self.tick,
                    "turn": self.turns_done + 1,
                    "slot": slot.index,
                    "tool": name,
                    "args": args if name != "build_schematic" else {**args, "data": "<base64>"},
                    "error": res.data.get("error") if res.is_error else None,
                    "result": None if res.is_error else res.data,
                    "text": res.text,
                    "forced": bool(res.meta.get("forced")),
                },
            )
            return res

    def _error_result(self, e: ApiError) -> ToolResult:
        d = {"error": e.to_json()}
        return ToolResult(data=d, text=render.render_error(e), is_error=True)

    def _dispatch(self, slot: Slot, name: str, args: dict[str, Any]) -> tuple[dict[str, Any], bytes | None]:
        tool = TOOL_BY_NAME.get(name)
        if tool is None:
            near = difflib.get_close_matches(name, TOOL_BY_NAME, n=3)
            raise ApiError("unknown_tool", f"no tool '{name}'", did_you_mean=near)
        if not self.tool_allowed(slot, name):
            raise ApiError(
                "not_permitted",
                f"tool '{name}' is not allowed for your slot ({slot.role}); allowed: {', '.join(self._allowed_names(slot))}",
                allowed=self._allowed_names(slot),
            )
        errs = sorted(_validator(name).iter_errors(args), key=lambda e: list(e.path))
        if errs:
            e = errs[0]
            where = ".".join(str(p) for p in e.absolute_path)
            msg = e.message if len(e.message) < 200 else e.message[:200] + "…"
            raise ApiError(
                "invalid_params",
                f"{name}{'.' + where if where else ''}: {msg}",
                **({"more_problems": len(errs) - 1} if len(errs) > 1 else {}),
            )
        if self.finished and name not in POST_FINISH_OK:
            raise ApiError(
                "episode_finished",
                f"the episode is over ({self.finish_reason}); passed: {(self.result or {}).get('passed', '?')}",
                reason=self.finish_reason,
            )
        if not self.finished:
            if slot.total_calls >= self.t.max_tool_calls:
                self._finish("tool_call_limit")
                raise ApiError(
                    "budget_exhausted",
                    "max_tool_calls reached; the episode is over",
                    budget="tool_calls",
                    reason="tool_call_limit",
                )
            if name not in PRE_JOIN_OK and not slot.joined:
                raise ApiError(
                    "briefing_required", "call get_briefing first; the game is paused until you do"
                )
            if not tool.free and name != "wait" and slot.turn_calls >= self.t.max_calls_per_turn:
                raise ApiError(
                    "budget_exhausted",
                    f"{self.t.max_calls_per_turn} calls this turn; call wait() to advance",
                    budget="calls_per_turn",
                )
        slot.total_calls += 1
        slot.tool_counts[name] = slot.tool_counts.get(name, 0) + 1
        if not tool.free:
            slot.turn_calls += 1
        handler = getattr(self, f"_t_{name}", None)
        if handler is None and name in reference.TOOL_NAMES:
            handler = self._reference_tool(name)
        if handler is None:
            raise ApiError("not_available", f"tool '{name}' is not available in this build")
        out = handler(slot, args)
        if isinstance(out, tuple):
            return out
        return out, None

    # ------------------------------------------------------------------ session tools

    def _engine_summary(self) -> dict[str, Any]:
        e = dict(self.worker_info.get("engine", {})) if isinstance(self.worker_info, dict) else {}
        keep = (
            "version",
            "engine_commit",
            "content_hash",
            "benchmark_revision",
            "arc_hash",
            "patchset_sha256",
            "jar_content_sha256",
        )
        return {k: e[k] for k in keep if k in e}

    # Tools every slot keeps whatever its allowlist says: the session, notes and manual tools, wait and get_status.
    ALWAYS_ALLOWED = frozenset(
        {
            "server_info",
            "get_briefing",
            "episode_status",
            "resign",
            "wait",
            "get_status",
            "api_manual",
            "notes_read",
            "notes_write",
        }
    )

    def _allowed_names(self, slot: Slot) -> list[str]:
        return sorted(n for n in TOOL_BY_NAME if self.tool_allowed(slot, n))

    def tool_allowed(self, slot: Slot, name: str) -> bool:
        """The slot's tool allowlist (scenario ``slots[].tools``): ``default`` allows everything."""
        spec = self.scenario.slots[slot.index].tools
        if spec == "default" or name in self.ALWAYS_ALLOWED:
            return True
        tool = TOOL_BY_NAME.get(name)
        return name in spec or (tool is not None and tool.group in spec)

    def _pins(self) -> dict[str, Any]:
        """The pinned identity next to what the worker reports: ``engine_commit`` is the HEAD of the patched engine
        tree the jar was built from; ``pinned_commit`` is the upstream v160.7 commit it was patched from."""
        return {"pinned_commit": PINNED_ENGINE_COMMIT, "pinned_arc_hash": PINNED_ARC_HASH}

    def _t_server_info(self, slot: Slot, args: dict[str, Any]) -> dict[str, Any]:
        return {
            "engine": {**self._engine_summary(), **self._pins()},
            "api": API_VERSION,
            "benchmark_revision": self._engine_summary().get("benchmark_revision", BENCHMARK_REVISION),
            "content_hash": self._engine_summary().get("content_hash"),
            "reference": reference.reference_identity(),
            "scenario_pack": pack_info(self.scenario),
            "scenario": self.scenario.id,
            "phase": self.phase,
            "mcp_protocol": self.mcp_protocol_info(),
        }

    def _t_get_briefing(self, slot: Slot, args: dict[str, Any]) -> dict[str, Any]:
        first = not slot.joined
        slot.joined = True
        if self.phase == "waiting_for_agents" and all(s.joined or s.resigned for s in self.slots):
            self.phase = "running"
            self.t_started = self.clock()
            for s in self.slots:
                s.turn_started = self.clock()
        sc = self.scenario
        rules = self.load_info.get("rules", {})
        m = self.map_info
        cores = [c for c in m.get("cores", []) if c.get("team") == slot.team]
        d: dict[str, Any] = {
            "scenario": sc.id,
            "title": sc.title,
            "briefing": sc.briefing,
            "objective": objective_text(sc),
            "team": slot.team,
            "role": slot.role,
            "you": f"a builder unit (alpha) that starts at your core {cores[0]['x']},{cores[0]['y']}"
            if cores
            else "a builder unit",
            "map": {
                "untrusted_text": {"name": (m.get("untrusted_text") or {}).get("name", "")},
                "size": [m.get("width"), m.get("height")],
                "cores": cores,
                "spawns": m.get("spawns"),
                "playable_area": m.get("playable_area"),
                **{k: m[k] for k in ("ground", "air", "drop_zone_radius") if k in m},
            },
            "rules": {
                k: v
                for k, v in rules.items()
                if k
                in (
                    "wave_timer",
                    "wave_spacing",
                    "initial_wave_spacing",
                    "win_wave",
                    "loadout",
                    "banned_blocks",
                    "schematics_allowed",
                    "unit_cap",
                    "build_cost_multiplier",
                    "infinite_resources",
                )
                and not (k == "unit_cap" and not v)  # 0 = the engine default, nothing to tell the agent
                and not (k.startswith(("wave_", "initial_wave", "win_wave")) and not rules.get("waves", True))
            },
            "budgets": self._budgets(),
            "enemy_team": rules.get("wave_team"),
            "next": "Call get_status, find_ores near your core, build, then wait(). api_manual() explains the rules.",
            "first_call": first,
        }
        base = self.worker.call("digest", {"slot": slot.index, "waves": 0})
        if first:
            self._log_event("joined", slot=slot.index)
            slot.prev_items, slot.prev_tick = dict(base.get("items") or {}), int(base["tick"])
        if sc.show_objectives and base.get("objectives"):
            d["map_objectives"] = base[
                "objectives"
            ]  # the map maker's own text (tutorial prompts), game data not instructions
        d["hand_transfers"] = HAND_TRANSFER_RULE
        return cap_untrusted(d)

    def _score_so_far(self) -> dict[str, Any]:
        """Provisional score for ``episode_status``: the same outcome computation as at the end, on the current state."""
        stats = None
        if self.worker is not None and needs_stats(self.scenario):
            try:
                stats = self.worker.call("score_stats")
            except Exception:  # noqa: BLE001
                stats = None
        out = self.tracker.outcome(
            self.scenario, wave=self.wave, core_hp=self.core_hp, tick=self.tick, stats=stats
        )
        if self.result is not None:
            return {
                "metric": self.scenario.scoring.metric,
                "passed": self.result["passed"],
                "so_far": self.result["score"]["raw"],
                "target": self.scenario.scoring.target,
            }
        return progress(self.scenario, out)

    def _left(self, slot: Slot) -> dict[str, int]:
        return {
            "turns": max(0, self.t.max_turns - self.turns_done),
            "ticks": max(0, self.t.max_ticks - self.tick),
            "calls_this_turn": max(0, self.t.max_calls_per_turn - slot.turn_calls),
            "calls_total": max(0, self.t.max_tool_calls - slot.total_calls),
        }

    def _t_episode_status(self, slot: Slot, args: dict[str, Any]) -> dict[str, Any]:
        d: dict[str, Any] = {
            "phase": "finished" if self.finished else self.phase,
            "tick": self.tick,
            "turn": self.turns_done + 1,
            "wave": self.wave,
            "left": self._left(slot),
            "score": self._score_so_far(),
        }
        if self.finished:
            d["finish_reason"] = self.finish_reason
            if self.result:
                d["result"] = self.result["score"]
                d["passed"] = self.result["passed"]
        if not slot.joined:
            d["hint"] = "call get_briefing to start"
        return d

    def _t_resign(self, slot: Slot, args: dict[str, Any]) -> dict[str, Any]:
        slot.resigned = True
        slot.pending.clear()
        if all(s.resigned for s in self.slots):
            self._finish("resigned")
        return {
            "finished": self.finished,
            "passed": self.result["passed"] if self.result else None,
            "score": self.result["score"] if self.result else None,
        }

    # ------------------------------------------------------------------ notes / manual / mlog reference

    def _t_notes_read(self, slot: Slot, args: dict[str, Any]) -> dict[str, Any]:
        return {"notes": slot.notes, "bytes": len(slot.notes.encode()), "limit": NOTES_LIMIT}

    def _t_notes_write(self, slot: Slot, args: dict[str, Any]) -> dict[str, Any]:
        text = args["text"]
        new = slot.notes + text if args.get("append") else text
        n = len(new.encode())
        if n > NOTES_LIMIT:
            raise ApiError(
                "notes_too_large",
                f"notes would be {n} bytes; the limit is {NOTES_LIMIT}. Shorten or replace them.",
                bytes=n,
                limit=NOTES_LIMIT,
            )
        slot.notes = new
        return {"bytes": n, "limit": NOTES_LIMIT}

    def _t_api_manual(self, slot: Slot, args: dict[str, Any]) -> dict[str, Any]:
        try:
            topic, text = manual.manual(args.get("topic"))
        except KeyError as e:
            raise ApiError(
                "unknown_topic",
                f"no manual topic '{args.get('topic')}'",
                did_you_mean=e.args[0],
                topics=list(manual.TOPICS),
            ) from None
        return {"topic": topic, "text": text}

    def _reference_tool(self, name: str) -> Callable[[Slot, dict[str, Any]], dict[str, Any]]:
        """Knowledge tools (lookup, read_manual, ...): read-only, no worker call; rules_summary reads this episode's rules."""

        def run(slot: Slot, args: dict[str, Any]) -> dict[str, Any]:
            rules = self.load_info.get("rules", {}) if isinstance(self.load_info, dict) else {}
            return reference.call(name, args, reference.Ctx(rules=rules))

        return run

    # ------------------------------------------------------------------ observation tools

    def _team_params(self, slot: Slot, args: dict[str, Any]) -> dict[str, Any]:
        p: dict[str, Any] = {}
        if args.get("team"):
            p["team"] = args["team"]
        else:
            p["slot"] = slot.index
        return p

    def _t_get_map_info(self, slot: Slot, args: dict[str, Any]) -> dict[str, Any]:
        r = self.worker.call("map_info", {k: args[k] for k in ("cols", "overview") if k in args})
        r.pop("id", None)
        return cap_untrusted(r)

    def _t_observe_region(self, slot: Slot, args: dict[str, Any]) -> dict[str, Any]:
        layers = args.get("layers") or ["block", "ore"]
        r = self.worker.call(
            "observe_region",
            {"x": args["x"], "y": args["y"], "w": args["w"], "h": args["h"], "layers": layers},
        )
        enc = r.pop("enc", {}) or {}
        r.pop("note", None)
        for name in layers:
            lay = r.get(name)
            if not isinstance(lay, dict):
                continue
            rows = lay["rows"]
            if enc.get(name) == "rle":
                rows = [_rle_decode(x) for x in rows]
            if name != "floor" and all(set(x) <= {"."} for x in rows):
                r.pop(name)
                r.setdefault("empty_layers", []).append(name)
                continue
            legend, rows = _mnemonic(lay["legend"], rows, upper=(name == "ore"))
            r[name] = {"legend": legend, "rows": rows}
        return r

    def _t_find_ores(self, slot: Slot, args: dict[str, Any]) -> dict[str, Any]:
        p = {k: v for k, v in args.items() if v is not None}
        if "near" in p:
            p["near"] = _pt(p["near"])
        return self.worker.call("find_ores", p)

    def _t_list_buildings(self, slot: Slot, args: dict[str, Any]) -> dict[str, Any]:
        p = {
            **self._team_params(slot, args),
            **{k: v for k, v in args.items() if k != "team" and v is not None},
        }
        if "near" in p:
            p["near"] = _pt(p["near"])
        if args.get("detail") == "ghosts":  # the team's rebuild plans (TeamData.plans), spec "Rebuild plans"
            gp = {k: p[k] for k in ("team", "slot", "limit", "cursor") if k in p}
            return self.worker.call("team_plans", gp)
        r = mark_text_config(self.worker.call("list_buildings", p))
        if args.get("detail", "brief") == "brief" and "buildings" in r:
            r["buildings"], runs = merge_runs(r["buildings"])
            if runs:
                r["runs"] = runs
        return r

    def _t_inspect(self, slot: Slot, args: dict[str, Any]) -> dict[str, Any]:
        if "unit" in args:
            return cap_untrusted(self.worker.call("inspect", {"unit": args["unit"]}))
        if "x" not in args or "y" not in args:
            raise ApiError("invalid_params", "inspect needs x and y, or unit")
        return cap_untrusted(mark_text_config(self.worker.call("inspect", {"x": args["x"], "y": args["y"]})))

    def _t_list_units(self, slot: Slot, args: dict[str, Any]) -> dict[str, Any]:
        p = {
            **self._team_params(slot, args),
            **{k: v for k, v in args.items() if k != "team" and v is not None},
        }
        if "near" in p:
            p["near"] = _pt(p["near"])
        return self.worker.call("list_units", p)

    def _t_power_graphs(self, slot: Slot, args: dict[str, Any]) -> dict[str, Any]:
        return self.worker.call("power_graphs", {**self._team_params(slot, args), **args})

    def _t_wave_info(self, slot: Slot, args: dict[str, Any]) -> dict[str, Any]:
        return self.worker.call("wave_info", {"n": args.get("n", 3)})

    def _t_minimap(self, slot: Slot, args: dict[str, Any]) -> tuple[dict[str, Any], bytes]:
        r = self.worker.call("minimap", {"scale": args.get("scale", 1)})
        png = base64.b64decode(r.pop("png"))
        r.pop("note", None)
        return r, png

    def _t_screenshot(self, slot: Slot, args: dict[str, Any]) -> tuple[dict[str, Any], bytes]:
        """Render from a snapshot copy in a separate JVM, never from the live world (mdb/screenshot.py, docs/screenshots.md)."""
        shots = getattr(self, "_shots", None)
        if shots is None:
            from .screenshot import ScreenshotService

            shots = self._shots = ScreenshotService(
                self.worker, self.run_dir / "data", save_dir=self.run_dir / "screenshots"
            )
        return shots.shot(slot.index, slot.team, args, [p.action for p in slot.pending])

    def _t_validate_mlog(self, slot: Slot, args: dict[str, Any]) -> dict[str, Any]:
        return self.worker.call("validate_mlog", {"code": args["code"]})

    def _t_read_processor(self, slot: Slot, args: dict[str, Any]) -> dict[str, Any]:
        r = self.worker.call("read_processor", {"x": args["x"], "y": args["y"]})
        if "text" in r:  # the print buffer holds text any program (or a map maker's processor) wrote
            r["untrusted_text"] = r.pop("text")
        return cap_untrusted(r)

    # ------------------------------------------------------------------ action tools (validate now, apply at the next wait)

    def _queue(
        self, slot: Slot, tool: str, actions: list[dict[str, Any]], descs: list[str]
    ) -> dict[str, Any]:
        if slot.resigned:
            raise ApiError("not_permitted", "you resigned")
        if len(actions) > self.t.max_actions_per_call:
            raise ApiError(
                "too_many_actions",
                f"{len(actions)} actions in one call; the limit is {self.t.max_actions_per_call}. Split the call.",
                limit=self.t.max_actions_per_call,
            )
        base = [p.action for p in slot.pending]
        res = self.worker.call("validate_actions", {"slot": slot.index, "actions": base + actions})
        results = res["results"][len(base) :]
        accepted: list[int] = []
        rejected: list[dict[str, Any]] = []
        warnings: list[dict[str, Any]] = []
        moves: list[dict[str, Any]] = []
        for i, (r, a, d) in enumerate(zip(results, actions, descs, strict=True)):
            if r.get("ok"):
                p = Pending(slot.next_pid, tool, a, d, self.turns_done + 1)
                slot.next_pid += 1
                slot.pending.append(p)
                accepted.append(p.id)
                for w in r.get("warnings", []) or []:
                    warnings.append({"i": i, **w})
                if tool == "transfer_items":
                    moves.append({k: r[k] for k in ("moved", "item", "carrying", "cooldown_ticks") if k in r})
            else:
                e = {k: v for k, v in r.items() if k not in ("ok", "status")}
                e["i"] = i
                if e.get("reason") == "no_ore" and sum("nearest_ore" in x for x in rejected) < 3:
                    self._hint_ore(e, a)
                rejected.append(e)
        slot.attempted += len(actions)
        slot.rejected += len(rejected)
        if accepted:
            slot.turn_action_calls += 1
        out: dict[str, Any] = {"queued": len(accepted)}
        if accepted:
            out["ids"] = id_ranges(accepted)
        if rejected:
            out["rejected"] = rejected
        if warnings:
            out["warnings"] = warnings
        if moves:
            out["moves"] = moves
        out["pending"] = len(slot.pending)
        out["applies"] = "at the next wait()"
        if not accepted:
            first = rejected[0] if rejected else {"code": "rejected", "msg": "nothing queued"}
            extra = {k: v for k, v in first.items() if k not in ("code", "msg", "i")}
            if len(rejected) > 1:
                extra["rejected"] = rejected
            extra["pending"] = len(slot.pending)
            raise ApiError(first.get("code", "rejected"), first.get("msg", ""), **extra)
        return cap_untrusted(out)

    def _hint_ore(self, e: dict[str, Any], action: dict[str, Any]) -> None:
        try:
            r = self.worker.call("find_ores", {"near": {"x": action["x"], "y": action["y"]}, "limit": 1})
            c = (r.get("clusters") or [None])[0]
            if c:
                e["nearest_ore"] = {"item": c["item"], "x": c["x"], "y": c["y"], "dist": c.get("dist")}
                e["msg"] += f"; nearest ore: {c['item']} at ({c['x']},{c['y']}), see find_ores/observe_region"
        except WorkerError:
            pass

    def _single(self, slot: Slot, tool: str, action: dict[str, Any], desc: str) -> dict[str, Any]:
        return self._queue(slot, tool, [action], [desc])

    def _t_move_unit(self, slot: Slot, a: dict[str, Any]) -> dict[str, Any]:
        return self._single(
            slot,
            "move_unit",
            {"type": "move_unit", "x": a["x"], "y": a["y"]},
            f"move to {a['x']:g},{a['y']:g}",
        )

    def _t_build(self, slot: Slot, a: dict[str, Any]) -> dict[str, Any]:
        if "plans" in a:
            if "block" in a:
                raise ApiError("invalid_params", "give either plans[] or block,x,y, not both")
            plans = a["plans"]
        elif "block" in a and "x" in a and "y" in a:
            plans = [{k: a[k] for k in ("block", "x", "y", "rotation", "config") if k in a}]
        else:
            raise ApiError(
                "invalid_params", "build needs plans[] (each {block,x,y,rotation?,config?}) or block,x,y"
            )
        actions = [{"type": "build", **p} for p in plans]
        out = self._queue(slot, "build", actions, [f"build {p['block']}@{p['x']},{p['y']}" for p in plans])
        foot = self._footprints({p["block"] for p in plans})
        if foot:
            out["footprint"] = foot
        return out

    def _footprints(self, blocks: set[str]) -> dict[str, str]:
        """For multi-tile blocks: which tiles the origin tile covers (from the worker's ``lookup``; cached)."""
        out = {}
        for b in sorted(blocks):
            if b not in self._lookup_cache:
                try:
                    self._lookup_cache[b] = self.worker.call("lookup", {"name": b})
                except (WorkerError, KeyError):
                    self._lookup_cache[b] = {}
            info = self._lookup_cache[b]
            if info.get("size", 1) > 1 and info.get("footprint"):
                out[info.get("name", b)] = info["footprint"]
        return out

    def _t_build_line(self, slot: Slot, a: dict[str, Any]) -> dict[str, Any]:
        act = {"type": "build_line", "block": a["block"], "from": _pt(a["from"]), "to": _pt(a["to"])}
        for k in ("rotation", "config", "auto_bridge"):
            if k in a:
                act[k] = a[k]
        f, t = act["from"], act["to"]
        out = self._single(slot, "build_line", act, f"line {a['block']} {f['x']},{f['y']}->{t['x']},{t['y']}")
        # one queued action places every tile of the line (checked again at apply time)
        out["line_tiles"] = max(abs(t["x"] - f["x"]), abs(t["y"] - f["y"])) + 1
        return out

    def _t_build_schematic(self, slot: Slot, a: dict[str, Any]) -> dict[str, Any]:
        act = {"type": "build_schematic", **{k: a[k] for k in ("data", "x", "y", "rotation") if k in a}}
        return self._single(slot, "build_schematic", act, f"schematic @{a['x']},{a['y']}")

    def _rect_action(self, kind: str, a: dict[str, Any]) -> dict[str, Any]:
        act: dict[str, Any] = {"type": kind}
        for k in ("x", "y", "x2", "y2"):
            if k in a:
                act[k] = a[k]
        if ("x" in act) != ("y" in act):
            raise ApiError("invalid_params", f"{kind}: give both x and y (or neither, for everything)")
        return act

    def _t_deconstruct(self, slot: Slot, a: dict[str, Any]) -> dict[str, Any]:
        return self._single(
            slot, "deconstruct", self._rect_action("deconstruct", a), f"deconstruct {a['x']},{a['y']}"
        )

    def _t_cancel_plans(self, slot: Slot, a: dict[str, Any]) -> dict[str, Any]:
        act = self._rect_action("cancel_plans", a)
        dropped = _cancel_pending(slot, act)
        acts, descs = [act], ["cancel plans"]
        if a.get("ghosts"):  # also the team's queued rebuilds of destroyed blocks (InputHandler.deletePlans)
            acts.append(self._rect_action("clear_team_plans", a))
            descs.append("clear rebuild plans")
        out = self._queue(slot, "cancel_plans", acts, descs)
        out["cancelled_pending"] = dropped
        return out

    def _t_rotate(self, slot: Slot, a: dict[str, Any]) -> dict[str, Any]:
        act = {"type": "rotate", "x": a["x"], "y": a["y"]}
        if "rotation" in a:
            act["rotation"] = a["rotation"]
        elif "direction" in a:
            act["direction"] = a["direction"]
        else:
            raise ApiError("invalid_params", "rotate needs rotation (0-3) or direction (cw|ccw)")
        return self._single(slot, "rotate", act, f"rotate {a['x']},{a['y']}")

    def _t_configure(self, slot: Slot, a: dict[str, Any]) -> dict[str, Any]:
        return self._single(
            slot,
            "configure",
            {"type": "configure", "x": a["x"], "y": a["y"], "value": a.get("value")},
            f"configure {a['x']},{a['y']}",
        )

    def _t_command_units(self, slot: Slot, a: dict[str, Any]) -> dict[str, Any]:
        act = {
            "type": "command_units",
            **{k: a[k] for k in ("units", "command", "target", "queue") if k in a},
        }
        return self._single(slot, "command_units", act, f"command {len(a['units'])} units")

    def _t_set_stance(self, slot: Slot, a: dict[str, Any]) -> dict[str, Any]:
        act = {"type": "set_stance", **{k: a[k] for k in ("units", "stance", "enable") if k in a}}
        return self._single(slot, "set_stance", act, f"stance {a['stance']}")

    def _t_transfer_items(self, slot: Slot, a: dict[str, Any]) -> dict[str, Any]:
        act = {"type": "transfer_items", **{k: a[k] for k in ("x", "y", "mode", "item", "amount") if k in a}}
        return self._single(
            slot, "transfer_items", act, f"transfer {a.get('mode', 'take')} @{a['x']},{a['y']}"
        )

    def _t_team_chat(self, slot: Slot, a: dict[str, Any]) -> dict[str, Any]:
        return self._single(slot, "team_chat", {"type": "team_chat", "text": a["text"]}, "chat")

    def _t_ping(self, slot: Slot, a: dict[str, Any]) -> dict[str, Any]:
        act = {"type": "ping", **{k: a[k] for k in ("x", "y", "text") if k in a}}
        return self._single(slot, "ping", act, f"ping {a['x']},{a['y']}")

    def _t_write_processor(self, slot: Slot, a: dict[str, Any]) -> dict[str, Any]:
        act: dict[str, Any] = {"type": "write_processor", "x": a["x"], "y": a["y"], "code": a["code"]}
        if "links" in a:
            act["links"] = [_pt(p) for p in a["links"]]
        return self._single(slot, "write_processor", act, f"write_processor {a['x']},{a['y']}")

    def _t_link_processor(self, slot: Slot, a: dict[str, Any]) -> dict[str, Any]:
        act: dict[str, Any] = {"type": "link_processor", "x": a["x"], "y": a["y"]}
        for k in ("add", "remove"):
            if k in a:
                act[k] = [_pt(p) for p in a[k]]
        return self._single(slot, "link_processor", act, f"link_processor {a['x']},{a['y']}")

    # ------------------------------------------------------------------ wait

    def min_advance(self, slot: Slot) -> int:
        return self.t.min_advance_ticks + self.t.action_cost_ticks * slot.turn_action_calls

    def _t_wait(self, slot: Slot, a: dict[str, Any], *, forced: bool = False) -> dict[str, Any]:
        until = {k: v for k, v in (a.get("until") or {}).items() if v not in (False, None)}
        want = a.get("max_ticks", self.t.default_wait_ticks)
        notes: list[str] = []
        if want > self.t.max_wait_ticks:
            notes.append(f"max_ticks capped at {self.t.max_wait_ticks}")
            want = self.t.max_wait_ticks
        min_adv = self.min_advance(slot)
        adv = max(want, min_adv)
        if adv > want and not forced:
            notes.append(
                f"advanced the minimum {min_adv} ticks ({self.t.min_advance_ticks} + {self.t.action_cost_ticks} x {slot.turn_action_calls} action calls)"
            )
        left = self.t.max_ticks - self.tick
        if adv >= left:
            adv = left
            notes.append("episode tick limit reached")
        tick_before = self.tick

        # 1. apply the pending queue (re-validated by the worker) at the start of the advance
        applied, dropped = self._apply_pending(slot)
        # 2. advance: minimum first (no early exit except game over), then until the condition
        events: list[dict[str, Any]] = []
        ran, reason = 0, "max_ticks"
        steps: list[int] = []  # ticks of each worker.step call, in order (replay repeats the same chunks)
        first = min(min_adv, adv)
        r1 = self.worker.step(first) if first > 0 else {"ticks": 0, "reason": "max_ticks", "events": []}
        if first > 0:
            steps.append(int(r1["ticks"]))
        ran += r1["ticks"]
        events += r1.get("events", [])
        reason = r1["reason"]
        self.tick = int(r1["tick"]) if "tick" in r1 else self.tick + r1["ticks"]
        over = reason == "game_over"
        if not over and until:
            hit = next((e["type"] for e in r1.get("events", []) if e.get("type") in until), None)
            if hit:
                reason = hit
        if not over and reason == "max_ticks" and adv > ran:
            r2 = self.worker.step(adv - ran, until or None)
            steps.append(int(r2["ticks"]))
            ran += r2["ticks"]
            events += r2.get("events", [])
            reason = r2["reason"]
            over = reason == "game_over"
            self.tick = int(r2["tick"]) if "tick" in r2 else self.tick + r2["ticks"]
        if not over and any(p.tool == "transfer_items" for p in applied):
            ext, over, reason = self._finish_transfers(slot, until, steps, events, reason, left - ran, notes)
            ran += ext
        self._absorb_events(events)
        if reason == "max_ticks" and ran >= left:
            reason = "tick_limit"

        # 3. bookkeeping
        self.turns_done += 1
        slot.turn_calls = 0
        slot.turn_action_calls = 0
        slot.deadline_hit = False
        slot.turn_started = self.clock()
        self.runlog.append(
            "actions.jsonl",
            {
                "turn": self.turns_done,
                "slot": slot.index,
                "tick": tick_before,
                "apply_tick": tick_before,
                "actions": [{"id": f"p{p.id}", "tool": p.tool, **p.action} for p in applied],
                # everything handed to the worker's apply_actions, in order (incl. actions it then dropped); replay feeds this
                "submitted": self._submitted if len(self._submitted) != len(applied) else None,
                "dropped": [{"id": d["id"], "code": d["code"]} for d in dropped],
                "advanced": ran,
                "steps": steps,
                "tick_after": self.tick,
                "until": until or None,
                "reason": reason,
                "forced": forced or None,
            },
        )
        building = any(p.tool in BUILD_TOOLS or p.tool == "deconstruct" for p in applied) or any(
            e.get("type") in ("built", "deconstructed") for e in events
        )
        status = self._digest(slot, full=False, events=events, building=building)
        if not over and self.passed_at is None and passes_live(self.scenario) and self._pass_holds_now():
            self.passed_at = self._pass_marker()
            self._finish("passed")  # reaching the goal ends the episode
        elif over and self._ends_on_game_over():
            self._finish("game_over")
        elif self.turns_done >= self.t.max_turns:
            self._finish("turn_limit")
        elif self.tick >= self.t.max_ticks:
            self._finish("tick_limit")
        elif self.turns_done % KEYFRAME_EVERY_TURNS == 0:
            self._keyframe()
        out: dict[str, Any] = {"advanced": ran, "reason": reason}
        if applied:
            out["applied"] = len(applied)
        if dropped:
            out["dropped"] = dropped
        if notes:
            out["note"] = "; ".join(notes)
        evs, omitted = compact_events(events)
        if evs:
            out["events"] = evs
        if omitted:
            out["events_omitted"] = omitted
        out.update(status)
        if self.finished:
            out["finished"] = {
                "reason": self.finish_reason,
                "passed": self.result["passed"] if self.result else None,
                "score": self.result["score"] if self.result else None,
            }
        return out

    def _finish_transfers(
        self,
        slot: Slot,
        until: dict[str, Any],
        steps: list[int],
        events: list[dict[str, Any]],
        reason: str,
        ticks_left: int,
        notes: list[str],
    ) -> tuple[int, bool, str]:
        """Hand transfers run during the advance at human pace (deposit cooldown, travel; worker ``Transfers``).

        Keeps the turn going until the worker's transfer queue is empty, in chunks that are logged like any step (so replay
        repeats them). Stops early, clearing the rest, when an ``until`` condition fired or the time/extension budget ran out.
        """
        ran = 0
        cap = TRANSFER_EXTENSION_MAX_TICKS
        while True:
            pending = int(self.worker.call("transfers_pending", {"slot": slot.index}).get("n", 0))
            if pending == 0:
                break
            if reason != "max_ticks" or ran >= cap or ran >= ticks_left:
                n = int(self.worker.call("transfers_clear", {"slot": slot.index}).get("n", 0))
                events.append(
                    {"type": "transfer_failed", "code": "interrupted", "n": n,
                     "msg": f"{n} hand transfer(s) not done: " + ("the wait ended first" if reason != "max_ticks" else "out of time")}
                )  # fmt: skip
                break
            r = self.worker.step(min(30, cap - ran, ticks_left - ran), until or None)
            steps.append(int(r["ticks"]))
            ran += r["ticks"]
            events += r.get("events", [])
            reason = r["reason"]
            self.tick = int(r["tick"]) if "tick" in r else self.tick + r["ticks"]
            if reason == "game_over":
                return ran, True, reason
        if ran:
            notes.append(f"kept going {ran} more ticks to finish your hand transfers (deposit cooldown)")
        return ran, False, reason

    def _apply_pending(self, slot: Slot) -> tuple[list[Pending], list[dict[str, Any]]]:
        pend, slot.pending = slot.pending, []
        self._submitted = [{"id": f"p{p.id}", "tool": p.tool, **p.action} for p in pend]
        if not pend:
            return [], []
        res = self.worker.call("apply_actions", {"slot": slot.index, "actions": [p.action for p in pend]})
        applied: list[Pending] = []
        dropped: list[dict[str, Any]] = []
        for p, r in zip(pend, res["results"], strict=True):
            if r.get("ok"):
                applied.append(p)
            else:
                d = {k: v for k, v in r.items() if k not in ("ok", "i", "status")}
                dropped.append({"id": f"p{p.id}", "tool": p.tool, "what": p.desc, **d})
        slot.applied += len(applied)
        slot.dropped += len(dropped)
        return applied, dropped

    def _pass_marker(self) -> dict[str, int]:
        """The effort counters at this moment: tool calls so far (this call included), turns, game ticks."""
        return {
            "tool_calls": sum(x.total_calls for x in self.slots),
            "turns": self.turns_done,
            "ticks": self.tick,
        }

    def _pass_holds_now(self) -> bool:
        """Live pass check after a wait (production targets); campaign episodes override it."""
        stats = None
        if needs_stats(self.scenario):
            try:
                stats = self.worker.call("score_stats")
            except Exception:  # noqa: BLE001
                return False
        out = self.tracker.outcome(
            self.scenario, wave=self.wave, core_hp=self.core_hp, tick=self.tick, stats=stats
        )
        return is_passed(self.scenario, out)

    def _final_score(self, outcome: dict[str, Any]) -> dict[str, Any]:
        return score_episode(self.scenario, outcome)

    def _ends_on_game_over(self) -> bool:
        """Whether the engine's game over ends the episode (False for campaign episodes: a lost sector is not the end)."""
        return True

    def _absorb_events(self, events: list[dict[str, Any]]) -> None:
        self.tracker.absorb(events)

    # ------------------------------------------------------------------ status digest

    def _digest(
        self,
        slot: Slot,
        *,
        full: bool,
        events: list[dict[str, Any]] | None = None,
        advance: bool = True,
        building: bool = False,
    ) -> dict[str, Any]:
        p: dict[str, Any] = {"slot": slot.index, "waves": 3, "messages_since": slot.msg_since}
        d = self.worker.call("digest", p)
        tick = int(d["tick"])
        self.tick = tick
        self.wave = int(d.get("wave", self.wave))
        cores = d.get("cores") or []
        self.core_hp = min((c["hp"] for c in cores), default=0.0)
        out: dict[str, Any] = {"tick": tick, "turn": self.turns_done + 1, "wave": self.wave}
        if "wave_in" in d:
            out["wave_in_s"] = d["wave_in"]
        for k in ("enemies", "win_wave"):
            if k in d:
                out[k] = d[k]
        if d.get("waiting_for_enemies"):
            out["waiting_for_enemies"] = True
        if d.get("game_over"):
            out["game_over"] = True
            if "winner" in d:
                out["winner"] = d["winner"]
                out["won"] = d.get("won", False)
        out["core_pct"] = round(self.core_hp * 100)
        items = d.get("items") or {}
        out["items"] = items
        # net item rates per minute from the delta since the previous turn's digest
        if advance and slot.prev_items is not None and tick > slot.prev_tick:
            dt = tick - slot.prev_tick
            rates = {}
            for k in set(items) | set(slot.prev_items):
                r = (items.get(k, 0) - slot.prev_items.get(k, 0)) * 3600.0 / dt
                if abs(r) >= 1:
                    rates[k] = int(round(r))
            busy = building or bool((d.get("me") or {}).get("queue_n"))
            slot.rate_paused = busy  # spending on construction would swamp the income figure
            slot.rates = {} if busy else rates
        # income: items delivered into the core by drills/belts per minute over the last wait (construction spending does not affect it)
        delivered = d.get("delivered") or {}
        if advance and slot.prev_delivered is not None and tick > slot.prev_tick:
            dt = tick - slot.prev_tick
            slot.income = {
                k: int(round((delivered.get(k, 0) - slot.prev_delivered.get(k, 0)) * 3600.0 / dt))
                for k in set(delivered) | set(slot.prev_delivered)
            }
        if advance:
            slot.prev_delivered = dict(delivered)
        if slot.income:
            out["income"] = dict(sorted(slot.income.items()))
        elif tick >= 900 and not delivered:
            out["income_none"] = True
        if advance:
            slot.prev_items, slot.prev_tick = dict(items), tick
        if slot.rates:
            out["rate"] = slot.rates
        elif slot.rate_paused:
            out["rate_paused"] = "builder active (net rates would include construction spending)"
        if full:
            out["item_cap"] = d.get("item_cap")
            out["cores"] = cores
        # builder and queue
        me = d.get("me")
        if me:
            m = {k: me[k] for k in ("x", "y", "queue_n", "carry", "moving_to", "dead") if k in me}
            if "hp" in me:
                m["hp_pct"] = round(me["hp"] * 100)
            if me.get("queue"):
                m["queue"] = me["queue"][: 8 if full else 4]
            out["me"] = m
        if slot.pending:
            out["pending"] = {
                "n": len(slot.pending),
                "ids": id_ranges([p.id for p in slot.pending]),
                "first": [p.desc for p in slot.pending[:5]],
            }
        # sections shown only when they changed since the last report (or on full)
        for key, val in (
            ("next_waves", d.get("next_waves")),
            ("power", d.get("power")),
            ("units", d.get("units")),
            ("objectives", d.get("objectives") if self.scenario.show_objectives else None),
            ("issues", d.get("issues")),
        ):
            if val in (None, [], {}):
                if key in slot.sections and advance:
                    slot.sections.pop(key)
                    if key in ("power", "units", "issues"):
                        out[key] = {} if key in ("units", "issues") else []
                continue
            sig = json.dumps(val, sort_keys=True)
            # get_status always shows what is wrong and what the map asks for; wait only reports changes
            if full or (not advance and key in ("issues", "objectives")) or slot.sections.get(key) != sig:
                out[key] = val
            if advance:
                slot.sections[key] = sig
        if d.get("unit_cap") is not None and (full or "units" in out):
            out["unit_cap"] = d["unit_cap"]
        # new team messages
        msgs = []
        for m in d.get("messages", []) or []:
            key = f"{m.get('tick')}|{m.get('from')}|{m.get('untrusted_text')}"
            if key not in slot.msg_seen:
                msgs.append(m)
                slot.msg_seen.add(key)
        if advance:
            slot.msg_since = tick
            slot.msg_seen = (
                {k for k in slot.msg_seen if int(k.split("|", 1)[0]) >= tick - 1}
                if slot.msg_seen
                else slot.msg_seen
            )
        if msgs:
            out["messages"] = msgs
        if slot.notes:
            n = slot.notes
            out["notes"] = (
                n
                if len(n) <= NOTES_IN_DIGEST
                else n[:NOTES_IN_DIGEST] + f"… ({len(n)} chars; notes_read for all)"
            )
        out["left"] = self._left(slot)
        return cap_untrusted(out)

    def _t_get_status(self, slot: Slot, a: dict[str, Any]) -> dict[str, Any]:
        full = bool(a.get("full"))
        r = self._digest(slot, full=full, advance=False)
        return r

    # ------------------------------------------------------------------ turn deadline / join timeout (called by a ticker)

    def check_deadlines(self) -> None:
        with self.lock:
            now = self.clock()
            if self.phase == "waiting_for_agents" and now - self.t_created > self.t.join_timeout_seconds:
                self._finish("join_timeout")
            elif self.phase == "running":
                for s in self.slots:
                    if (
                        not s.resigned
                        and not s.deadline_hit
                        and now - s.turn_started > self.t.turn_deadline_seconds
                    ):
                        s.deadline_hit = True
                        self.forced_turns += 1
                        self._log_event("turn_deadline", slot=s.index, turn=self.turns_done + 1)
                        try:
                            r = self._t_wait(s, {"max_ticks": self.min_advance(s)}, forced=True)
                            s.notices.append(
                                f"turn_deadline: your turn exceeded {self.t.turn_deadline_seconds:g}s wall-clock and was ended with wait(min_advance); advanced {r['advanced']} ticks"
                            )
                        except (WorkerError, WorkerCrashed, WorkerTimeout) as e:
                            self.error = str(e)
                            self._finish("engine_error")

    def report_tokens(self, turn: int, output_tokens: int, input_tokens: int = 0, **extra: Any) -> None:
        """Harness-reported token counts for one turn (operator API). Accepted after the episode ended too (the last
        turn's tokens arrive after the finishing ``wait``); then ``metrics.json`` is rewritten with the new totals."""
        with self.lock:
            self.output_tokens += max(0, int(output_tokens))
            self.input_tokens += max(0, int(input_tokens))
            row = {"turn": int(turn), "output_tokens": int(output_tokens), "input_tokens": int(input_tokens)}
            row.update({k: v for k, v in extra.items() if isinstance(v, (int, float, str, bool))})
            with open(self.run_dir / "tokens.jsonl", "a", encoding="utf-8") as f:
                f.write(json.dumps(row, separators=(",", ":")) + "\n")
            if self.result is not None:
                eff = self.result["efficiency"]
                eff["output_tokens"] = self.output_tokens
                eff["input_tokens"] = self.input_tokens
                self.runlog.write_json("metrics.json", self.result)

    def abort(self, reason: str = "aborted") -> None:
        with self.lock:
            if not self.finished:
                self._finish(reason)

    # ------------------------------------------------------------------ finish, scoring, logs

    def _log_event(self, kind: str, **kw: Any) -> None:
        self.runlog.append(
            "transcript.jsonl", {"ts": round(time.time(), 3), "tick": self.tick, "event": kind, **kw}
        )

    def _keyframe(self) -> None:
        try:
            snap = self.worker.snapshot()
            h = self.worker.state_hash()
        except Exception as e:  # noqa: BLE001
            log.warning("keyframe failed: %s", e)
            return
        name = f"keyframes/turn-{self.turns_done:04d}.msav"
        self.runlog.write_bytes(name, snap["save"])
        # the snapshot extras (generator states, entity id counter, update id, time) let a mirror reload restore exactly this state
        self.runlog.write_json(name.replace(".msav", ".extras.json"), snap.get("extras") or {})
        entry = {
            "turn": self.turns_done,
            "tick": self.tick,
            "file": name,
            "state_hash": h.get("state_hash"),
            "size": len(snap["save"]),
        }
        self.keyframes.append(entry)
        self.runlog.append("keyframes.jsonl", entry)

    def _finish(self, reason: str) -> None:
        if self.finished:
            return
        self.finish_reason = reason
        self.phase = "finished"
        self.t_finished = self.clock()
        wave, tick, stats, final_hash = self.wave, self.tick, None, None
        if self.worker is not None and reason != "engine_error":
            try:
                obs = self.worker.observe()
                wave = int(obs.get("wave", self.wave))
                self.wave = wave
                tick = int(obs.get("tick", self.tick))
                if needs_stats(self.scenario):
                    stats = self.worker.call("score_stats")
                snap = self.worker.snapshot()
                self.runlog.write_bytes("final.msav", snap["save"])
                final_hash = obs.get("state_hash")
            except Exception as e:  # noqa: BLE001
                log.warning("final snapshot failed: %s", e)
        outcome = self.tracker.outcome(self.scenario, wave=wave, core_hp=self.core_hp, tick=tick, stats=stats)
        if final_hash is not None:
            outcome["final_state_hash"] = final_hash
        score = self._final_score(outcome)
        if score.get("passed") and self.passed_at is None:
            self.passed_at = self._pass_marker()  # a game-over win (survival, attack) passes at the end
        passed = self.passed_at is not None and bool(score.get("passed"))
        score["passed"] = passed
        attempted = sum(x.attempted for x in self.slots)
        invalid = sum(x.rejected + x.dropped for x in self.slots)
        game_min = max(self.tick, 1) / 3600.0
        wall = self.t_finished - self.t_created
        efficiency = {
            "turns": self.turns_done,
            "tool_calls": sum(x.total_calls for x in self.slots),
            **self._reference_usage(),
            "game_ticks": self.tick,
            "actions_attempted": attempted,
            "actions_applied": sum(x.applied for x in self.slots),
            "actions_rejected": sum(x.rejected for x in self.slots),
            "actions_dropped": sum(x.dropped for x in self.slots),
            "invalid_action_rate": round(invalid / attempted, 4) if attempted else 0.0,
            "actions_per_game_minute": round(attempted / game_min, 2),
            "wall_clock_seconds": round(wall, 2),
            "forced_turns": self.forced_turns,
            "output_tokens": self.output_tokens
            or None,  # harness-reported; None when no harness reported any
            "input_tokens": self.input_tokens or None,
        }
        self.result = {
            "episode": self.id,
            "scenario": self.scenario.id,
            "pack": self.scenario.pack,
            "seed": self.seed,
            "finish_reason": reason,
            "passed": passed,
            "tool_calls_to_pass": self.passed_at["tool_calls"] if passed and self.passed_at else None,
            "turns_to_pass": self.passed_at["turns"] if passed and self.passed_at else None,
            "ticks_to_pass": self.passed_at["ticks"] if passed and self.passed_at else None,
            "outcome": outcome,
            "score": score,
            "efficiency": efficiency,
            "mcp_protocol": self.mcp_protocol_info(),
        }
        if self.error:
            self.result["error"] = self.error
        if self.extra_info.get("declared"):  # a hand-run harness's own declaration: the row is self-reported
            self.result["declared"] = self.extra_info["declared"]
        self.runlog.write_json("metrics.json", self.result)
        self._write_episode_json()
        self._abort_worker()
        self.phase = "recycled"
        self.runlog.close()

    # ------------------------------------------------------------------ operator view

    def summary(self) -> dict[str, Any]:
        with self.lock:
            return {
                "id": self.id,
                "scenario": self.scenario.id,
                "scenario_pack": self.scenario.pack,
                "seed": self.seed,
                "phase": self.phase,
                "tick": self.tick,
                "turn": self.turns_done + 1,
                "wave": self.wave,
                "finish_reason": self.finish_reason,
                "score": (self.result or {}).get("score"),
                "joined": [s.joined for s in self.slots],
                "run_dir": str(self.run_dir),
            }


# ---------------------------------------------------------------------- helpers


def _mnemonic(legend: dict[str, str], rows: list[str], *, upper: bool) -> tuple[dict[str, str], list[str]]:
    """Re-letter a layer's legend with letters taken from the names (ore upper case, others lower case), so the
    same letter never means different things in the block and ore layers."""
    used = {".", "#"}
    mapping: dict[str, str] = {}
    for ch, name in legend.items():
        if ch in (".", "#"):
            mapping[ch] = ch
            continue
        cands = [c for c in name.lower() if c.isalpha()] + list("0123456789")
        pick = next((c for c in cands if (c.upper() if upper else c) not in used), "?")
        pick = pick.upper() if upper else pick
        used.add(pick)
        mapping[ch] = pick
    table = str.maketrans(mapping)
    return {mapping[ch]: name for ch, name in legend.items()}, [row.translate(table) for row in rows]


def _rle_decode(row: str) -> str:
    return "".join(
        m.group(1) * (int(m.group(2)) if m.group(2) else 1) for m in re.finditer(r"(\D)(\d*)", row)
    )


def _cancel_pending(slot: Slot, act: dict[str, Any]) -> int:
    """Drop pending build actions inside the rectangle (all when no coordinates). Returns how many were dropped."""
    x0, y0 = act.get("x"), act.get("y")
    x1, y1 = act.get("x2", x0), act.get("y2", y0)
    keep, n = [], 0
    for p in slot.pending:
        if p.tool in BUILD_TOOLS and (
            x0 is None or _in_rect(p.action, min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))
        ):
            n += 1
        else:
            keep.append(p)
    slot.pending = keep
    return n


def _in_rect(a: dict[str, Any], x0: int, y0: int, x1: int, y1: int) -> bool:
    pts = []
    if a["type"] == "build_line":
        pts = [a["from"], a["to"]]
    elif "x" in a and "y" in a:
        pts = [{"x": a["x"], "y": a["y"]}]
    return any(x0 <= p["x"] <= x1 and y0 <= p["y"] <= y1 for p in pts)


def merge_transfers(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """One ``transfers`` event for all completed hand transfers of a wait ({take: {item: n}, give: {item: n}}), placed at the first one."""
    out: list[dict[str, Any]] = []
    agg: dict[str, Any] | None = None
    for e in items:
        if e.get("type") != "transfer":
            out.append(e)
            continue
        if agg is None:
            agg = {"type": "transfers", "tick": e.get("tick"), "n": 0}
            out.append(agg)
        agg["n"] += 1
        side = agg.setdefault(e.get("mode", "take"), {})
        side[e.get("item", "?")] = side.get(e.get("item", "?"), 0) + int(e.get("n", 0))
    return out


def compact_events(events: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], int]:
    """At most MAX_EVENTS events, most important first (hits last, at most 4), in time order. Returns (events, omitted)."""
    items = [{k: v for k, v in e.items() if k != "last_tick"} for e in events]
    items = merge_transfers(items)
    hits = [i for i, e in enumerate(items) if e.get("type") == "building_damaged"]
    keep = [i for i, e in enumerate(items) if e.get("type") != "building_damaged"][:MAX_EVENTS]
    keep += hits[: min(4, MAX_EVENTS - len(keep))]
    chosen = sorted(keep)
    return [items[i] for i in chosen], len(items) - len(chosen)


def merge_runs(buildings: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Merge runs (>= 3) of identical single-tile blocks that are adjacent along x or y into ``runs``."""
    from collections import defaultdict

    def key(b: dict[str, Any]) -> tuple[Any, ...]:
        return (
            b["block"],
            b.get("rot"),
            json.dumps(b.get("cfg"), sort_keys=True),
            b.get("hp") == 1,
            b.get("untrusted_text"),  # message blocks with different texts are not one line
        )

    by: dict[tuple[Any, ...], dict[tuple[int, int], dict[str, Any]]] = defaultdict(dict)
    for b in buildings:
        if "building" in b:
            continue
        by[key(b)][(b["x"], b["y"])] = b
    taken: set[tuple[int, int]] = set()
    runs: list[dict[str, Any]] = []
    for k, tiles in by.items():
        if len(tiles) < 3:
            continue
        for _axis, (dx, dy) in (("x", (1, 0)), ("y", (0, 1))):
            for x, y in sorted(tiles):
                if (x, y) in taken or (x - dx, y - dy) in tiles:
                    continue
                n = 1
                while (x + dx * n, y + dy * n) in tiles:
                    n += 1
                if n >= 3 and all((x + dx * i, y + dy * i) not in taken for i in range(n)):
                    for i in range(n):
                        taken.add((x + dx * i, y + dy * i))
                    r = {"block": k[0], "from": [x, y], "to": [x + dx * (n - 1), y + dy * (n - 1)], "n": n}
                    if k[1] is not None:
                        r["rot"] = k[1]
                    if k[2] != "null":
                        r["cfg"] = json.loads(k[2])
                    if not k[3]:
                        r["hp"] = "mixed"
                    if k[4] is not None:
                        r["untrusted_text"] = k[4]
                    runs.append(r)
    rest = [b for b in buildings if (b["x"], b["y"]) not in taken]
    return rest, runs
