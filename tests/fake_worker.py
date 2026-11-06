"""A scripted stand-in for the engine worker, enough to test turn/budget logic without a JVM."""

from __future__ import annotations

from typing import Any

from mdb.pins import pinned_content_hash
from mdb.worker_client import WorkerError


class FakeWorker:
    def __init__(self, data_dir: Any = None):
        self.tick = 0
        self.wave = 1
        self.copper = 500
        self.game_over_at: int | None = None
        self.won = False
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.steps: list[tuple[int, Any]] = []
        self.event_script: dict[int, list[dict[str, Any]]] = {}
        self.applied: list[dict[str, Any]] = []
        self.objectives: list[dict[str, Any]] = []
        self.closed = False

    # lifecycle ----------------------------------------------------------------------------
    def start(self) -> dict[str, Any]:
        return {
            "engine": {
                "version": "160.7",
                "engine_commit": "x" * 40,
                "content_hash": pinned_content_hash(),
                "benchmark_revision": "mdb-1.0",
            },
            "worker": {"java": "17"},
        }

    def load(
        self, map: str, mode: str = "survival", rules: Any = None, seed: int = 0, team_rules: Any = None
    ) -> dict[str, Any]:  # noqa: A002
        return {
            "map": map,
            "tick": 0,
            "rules": {"wave_timer": True, "win_wave": 15, "loadout": {"copper": 500}},
        }

    def close(self, timeout: float = 10.0) -> None:
        self.closed = True

    def kill(self) -> None:
        self.closed = True

    def snapshot(self) -> dict[str, Any]:
        return {"save": b"MSAV", "extras": {}, "size": 4, "tick": self.tick}

    def state_hash(self) -> dict[str, Any]:
        return {"state_hash": "h" * 64, "tick": self.tick}

    def observe(self) -> dict[str, Any]:
        return {
            "tick": self.tick,
            "wave": self.wave,
            "state_hash": "h" * 64,
            "cores": [{"health": 1100.0 if not self.game_over() else 0.0}],
        }

    def game_over(self) -> bool:
        return self.game_over_at is not None and self.tick >= self.game_over_at

    # RPC ------------------------------------------------------------------------------------
    def step(self, max_ticks: int, until: Any = None, *, timeout: float | None = None) -> dict[str, Any]:
        self.steps.append((max_ticks, until))
        if self.game_over():
            return {"ticks": 0, "tick": self.tick, "reason": "game_over", "events": []}
        events: list[dict[str, Any]] = []
        ran, reason = 0, "max_ticks"
        for _ in range(max_ticks):
            self.tick += 1
            ran += 1
            self.copper += 1 if self.tick % 10 == 0 else 0
            if self.tick % 3600 == 0:
                self.wave += 1
                events.append({"type": "wave_spawned", "tick": self.tick, "wave": self.wave, "enemies": 1})
            for e in self.event_script.get(self.tick, []):
                events.append({**e, "tick": self.tick})
            if self.game_over():
                events.append(
                    {
                        "type": "game_over",
                        "tick": self.tick,
                        "winner": "sharded" if self.won else "crux",
                        "won": self.won,
                    }
                )
                reason = "game_over"
                break
            if until and any(e["type"] in until for e in events):
                reason = next(e["type"] for e in events if e["type"] in until)
                break
        return {"ticks": ran, "tick": self.tick, "reason": reason, "events": events}

    def call(self, method: str, params: dict[str, Any] | None = None, *, timeout: float | None = None) -> Any:
        params = params or {}
        self.calls.append((method, params))
        fn = getattr(self, f"rpc_{method}", None)
        if fn is None:
            raise WorkerError(-32601, "method_not_found", method, method)
        return fn(params)

    def rpc_add_player(self, p: dict[str, Any]) -> dict[str, Any]:
        return {"slot": p["slot"]}

    def rpc_map_info(self, p: dict[str, Any]) -> dict[str, Any]:
        return {
            "width": 256,
            "height": 256,
            "mode": "survival",
            "id": "groundZero",
            "untrusted_text": {"name": "Ground Zero " + "A" * 800},
            "spawns": [{"x": 135, "y": 230}],
            "cores": [{"team": "sharded", "x": 129, "y": 55, "block": "core-shard"}],
            "playable_area": {"x": 90, "y": 20, "w": 70, "h": 60},
        }

    def _results(self, p: dict[str, Any], apply: bool) -> dict[str, Any]:
        out = []
        for i, a in enumerate(p["actions"]):
            bad = "bad" if not apply else "stale"
            if a.get("block") == "noore" and not apply:
                out.append(
                    {"i": i, "ok": False, "code": "invalid_placement", "msg": "needs ore", "reason": "no_ore"}
                )
            elif a.get("block") == bad:
                out.append(
                    {
                        "i": i,
                        "ok": False,
                        "code": "invalid_placement",
                        "msg": f"cannot place {a['block']}",
                        "reason": "occupied",
                    }
                )
            else:
                out.append({"i": i, "ok": True})
                if apply:
                    self.applied.append(a)
        n_ok = sum(1 for r in out if r["ok"])
        return {"tick": self.tick, "ok": n_ok, "failed": len(out) - n_ok, "results": out}

    def rpc_find_ores(self, p: dict[str, Any]) -> dict[str, Any]:
        return {
            "clusters": [
                {"item": "copper", "n": 80, "x": 129, "y": 49, "bbox": [123, 44, 138, 53], "dist": 6}
            ],
            "total": 1,
        }

    def rpc_validate_actions(self, p: dict[str, Any]) -> dict[str, Any]:
        return self._results(p, apply=False)

    def rpc_apply_actions(self, p: dict[str, Any]) -> dict[str, Any]:
        return self._results(p, apply=True)

    def rpc_digest(self, p: dict[str, Any]) -> dict[str, Any]:
        d: dict[str, Any] = {
            "tick": self.tick,
            "wave": self.wave,
            "enemies": 0,
            "wave_in": 60.0,
            "win_wave": 15,
            "next_waves": [{"wave": self.wave, "units": {"dagger": 1}}],
            "cores": [
                {
                    "x": 129,
                    "y": 55,
                    "block": "core-shard",
                    "hp": 0.0 if self.game_over() and not self.won else 1.0,
                    "health": 1100,
                }
            ],
            "items": {"copper": self.copper, "lead": 100},
            "item_cap": 4000,
            "units": {},
            "unit_cap": 8,
            "me": {"x": 129, "y": 55, "hp": 1.0, "id": 1, "queue_n": 0},
        }
        if self.game_over():
            d["game_over"] = True
            d["winner"] = "sharded" if self.won else "crux"
            d["won"] = self.won
        if self.objectives:
            d["objectives"] = self.objectives
        return d
