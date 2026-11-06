"""Episode registry: creates episodes (one worker process each), mints slot tokens, enforces the concurrency cap."""

from __future__ import annotations

import io
import logging
import re
import secrets
import threading
import time
import zipfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .api_types import ApiError, ToolResult
from .episode import Episode, Slot
from .scenario import Scenario, ScenarioError, load_scenario, parse_scenario

log = logging.getLogger("mdb.manager")
REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_RUNS = REPO_ROOT / "runs"


def apply_overrides(sc: Scenario, overrides: dict[str, Any] | None) -> Scenario:
    """Operator overrides (timing/rules/scoring keys) merged into a loaded scenario and re-validated."""
    if not overrides:
        return sc
    d = sc.to_json()
    for key in ("timing", "rules", "scoring", "team_rules"):
        if key in overrides:
            d[key] = {**(d.get(key) or {}), **overrides[key]}
    for key in ("briefing", "title", "show_objectives"):
        if key in overrides:
            d[key] = overrides[key]
    bad = set(overrides) - {
        "timing",
        "rules",
        "scoring",
        "team_rules",
        "briefing",
        "title",
        "show_objectives",
    }
    if bad:
        raise ScenarioError(f"unknown override keys: {', '.join(sorted(bad))}")
    return parse_scenario(d, sc.path)


class EpisodeManager:
    def __init__(
        self,
        runs_dir: Path | str = DEFAULT_RUNS,
        *,
        max_active: int = 2,
        worker_factory: Callable[[Path], Any] | None = None,
        scenario_root: Path | None = None,
    ):
        self.runs_dir = Path(runs_dir)
        self.max_active = max_active
        self.worker_factory = worker_factory
        self.scenario_root = scenario_root
        self.episodes: dict[str, Episode] = {}
        self._tokens: dict[str, tuple[Episode, Slot]] = {}
        self._lock = threading.RLock()
        self.mcp_mode = "pinned"  # set by the Service: "pinned" (one MCP revision for everyone) or "latest"

    # -------------------------------------------------------------- operator side

    def active_count(self) -> int:
        return sum(1 for e in self.episodes.values() if not e.finished)

    def create(
        self,
        scenario: str | Scenario,
        seed: int = 0,
        overrides: dict[str, Any] | None = None,
        extra_info: dict[str, Any] | None = None,
    ) -> Episode:
        sc = scenario if isinstance(scenario, Scenario) else load_scenario(scenario, self.scenario_root)
        sc = apply_overrides(sc, overrides)
        with self._lock:
            if self.active_count() >= self.max_active:
                raise ApiError(
                    "capacity",
                    f"{self.active_count()} episodes are running (limit {self.max_active}); abort or finish one first",
                )
            stamp = time.strftime("%m%d-%H%M%S")
            eid = f"{re.sub(r'[^A-Za-z0-9]+', '-', sc.id.split('/')[-1])}-s{seed}-{stamp}-{secrets.token_hex(2)}"
            if sc.mode == "campaign":
                from .campaign import CampaignEpisode as episode_class
            else:
                episode_class = Episode
            ep = episode_class(
                eid, sc, seed, self.runs_dir / eid, worker_factory=self.worker_factory, extra_info=extra_info
            )
            ep.mcp_mode = self.mcp_mode
            self.episodes[eid] = ep
            for s in ep.slots:
                self._tokens[s.token] = (ep, s)
        try:
            ep.start()
        except Exception:
            with self._lock:
                for s in ep.slots:
                    self._tokens.pop(s.token, None)
            raise
        return ep

    def get(self, episode_id: str) -> Episode:
        ep = self.episodes.get(episode_id)
        if ep is None:
            near = [k for k in self.episodes if episode_id in k]
            raise ApiError("unknown_episode", f"no episode '{episode_id}'", did_you_mean=near[:3])
        return ep

    def list(self) -> list[dict[str, Any]]:
        return [e.summary() for e in self.episodes.values()]

    def abort(self, episode_id: str) -> dict[str, Any]:
        ep = self.get(episode_id)
        ep.abort("aborted")
        return ep.summary()

    def export(self, episode_id: str) -> bytes:
        ep = self.get(episode_id)
        if not ep.finished:
            raise ApiError(
                "not_finished",
                "the episode is still running; abort it or wait for it to finish before exporting",
            )
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            for p in sorted(ep.run_dir.rglob("*")):
                if p.is_file() and "data" not in p.relative_to(ep.run_dir).parts[:1]:
                    z.write(p, f"{ep.id}/{p.relative_to(ep.run_dir)}")
        return buf.getvalue()

    # -------------------------------------------------------------- agent side

    def resolve(self, token: str) -> tuple[Episode, Slot] | None:
        return self._tokens.get(token)

    def call(self, token: str, name: str, args: dict[str, Any] | None) -> ToolResult:
        found = self.resolve(token)
        if found is None:
            raise ApiError("unauthorized", "unknown slot token")
        ep, slot = found
        return ep.call_tool(slot, name, args)

    def note_mcp_protocol(self, token: str, version: str) -> None:
        """Record the MCP revision a slot's client is using (called by the protocol gate on every request)."""
        found = self.resolve(token)
        if found is not None:
            found[0].note_mcp_protocol(found[1], version, self.mcp_mode)

    def tick(self) -> None:
        """Called about once a second: turn deadlines and join timeouts."""
        for ep in list(self.episodes.values()):
            if not ep.finished:
                try:
                    ep.check_deadlines()
                except Exception:  # noqa: BLE001
                    log.exception("deadline check failed for %s", ep.id)

    def shutdown(self) -> None:
        for ep in list(self.episodes.values()):
            if not ep.finished:
                ep.abort("service_shutdown")
