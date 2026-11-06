"""Live spectating (milestone 4): the mirror worker, the lobby and real network joins with the headless test client.

The test client is a real v160.7 ``NetClient`` over ``ArcNetProvider`` (build 160, type official) with the UI replaced by stubs:
it follows what a person does in the official client (LAN discovery, lobby menu, redirect, world load, controls menu) and records
what the server sent. Each test starts at most a mirror (or the lobby plus one mirror) and the client, all with ``-Xmx512m``.
"""

from __future__ import annotations

import asyncio
import json
import shutil
import socket
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from mcp_helpers import free_port, needs_worker, service  # noqa: F401

from mdb.baselines import play as bot_play
from mdb.scenario import load_scenario
from mdb.spectate import MirrorProcess, lobby_command, run_client

pytestmark = needs_worker


@pytest.fixture(scope="module")
def episode_dir(service, tmp_path_factory):  # noqa: F811
    """A finished reference-bot episode (135 turns, 13 keyframes, 15 waves) copied into a private runs/ directory."""
    ep = service.manager.create(load_scenario("survival/ground-zero-15"), 0, extra_info={"bot": "reference"})
    asyncio.run(bot_play(service.agent_url, ep.slots[0].token, "reference"))
    if not ep.finished:
        ep.abort("bot_done")
    dst = tmp_path_factory.mktemp("spectate") / "runs" / "ep1"
    shutil.copytree(ep.run_dir, dst, ignore=shutil.ignore_patterns("data", "replay-data"))
    return dst


def _jsonl(p: Path) -> list[dict[str, Any]]:
    return [json.loads(x) for x in p.read_text().splitlines() if x.strip()]


def _parts_equal(client_parts: dict[str, str], server_parts: dict[str, str]) -> list[str]:
    """Hash sections of the world a client loaded vs the world the server serialised (``globals`` holds server-only counters)."""
    return [k for k, v in client_parts.items() if k != "globals" and server_parts.get(k) != v]


def test_mirror_replays_log_exactly_and_fast(episode_dir, tmp_path):
    metrics = json.loads((episode_dir / "metrics.json").read_text())
    with MirrorProcess(episode_dir, tmp_path / "m", free_port(), speed="max", exit_at_end=True) as m:
        m.wait_event("ready")
        s = m.wait_status(lambda s: s["state"] == "ended", 90, "the end of the replay")
        m.proc.wait(timeout=20)
    assert s["initial_hash_ok"]
    assert s["keyframes_checked"] >= 12 and s["keyframes_ok"] == s["keyframes_checked"], s["checks"]
    assert s["resyncs"] == 0
    assert s["tick"] == metrics["outcome"]["tick"] and s["turn"] == metrics["efficiency"]["turns"]
    assert (
        s["state_hash"] == metrics["outcome"]["final_state_hash"]
    )  # byte-exact end state, no keyframe reload needed
    assert s["ticks_per_second"] > 5000  # far above real time (60): catching up is cheap


def test_mirror_follows_a_growing_log_and_waits_when_caught_up(episode_dir, tmp_path):
    live = tmp_path / "live"
    live.mkdir()
    (live / "keyframes").mkdir()
    shutil.copy(episode_dir / "episode.json", live / "episode.json")
    shutil.copy(episode_dir / "initial.msav", live / "initial.msav")
    actions = _jsonl(episode_dir / "actions.jsonl")
    kframes = {k["turn"]: k for k in _jsonl(episode_dir / "keyframes.jsonl")}
    transcript = _jsonl(episode_dir / "transcript.jsonl")

    def append(name: str, obj: dict[str, Any]) -> None:
        with open(live / name, "a") as f:
            f.write(json.dumps(obj, separators=(",", ":")) + "\n")

    def feed() -> None:  # what the live service does, turn by turn, much slower than the mirror replays
        for row in actions:
            for t in transcript:
                if t.get("turn") == row["turn"] and "tool" in t:
                    append("transcript.jsonl", t)
            append("actions.jsonl", row)
            kf = kframes.get(row["turn"])
            if kf:
                time.sleep(0.05)  # the keyframe is written a moment after the row
                shutil.copy(episode_dir / kf["file"], live / kf["file"])
                append("keyframes.jsonl", kf)
            time.sleep(0.03)
        shutil.copy(episode_dir / "metrics.json", live / "metrics.json")

    with MirrorProcess(live, tmp_path / "m", free_port(), speed="max", exit_at_end=True) as m:
        m.wait_event("ready")
        states = set()
        feeder = threading.Thread(target=feed)
        feeder.start()
        s: dict[str, Any] = {}
        end = time.time() + 120
        while time.time() < end:
            s = m.status()
            if s:
                states.add(s["state"])
                if s["state"] == "ended":
                    break
            time.sleep(0.05)
        feeder.join()
        m.proc.wait(timeout=20)
    assert "waiting" in states, states  # it caught up with the live log and waited
    assert s["state"] == "ended" and s["turn"] == len(actions)
    assert s["keyframes_ok"] == s["keyframes_checked"] >= 12 and s["resyncs"] == 0


def test_hash_mismatch_reloads_the_live_keyframe(episode_dir, tmp_path):
    bad = tmp_path / "ep"
    shutil.copytree(episode_dir, bad)
    rows = _jsonl(bad / "keyframes.jsonl")
    for r in rows:
        if r["turn"] == 40:
            r["state_hash"] = "0" * 64  # as if the mirror had drifted from the live game at turn 40
    (bad / "keyframes.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    with MirrorProcess(bad, tmp_path / "m", free_port(), speed="max", exit_at_end=True) as m:
        m.wait_event("ready")
        s = m.wait_status(lambda s: s["state"] == "ended", 90, "the end of the replay")
    assert s["resyncs"] >= 1
    assert s["resync_log"][0]["reason"] == "hash_mismatch" and s["resync_log"][0]["turn"] == 40
    end_tick = json.loads((bad / "metrics.json").read_text())["outcome"]["tick"]
    assert (
        abs(s["tick"] - end_tick) <= 300
    )  # played on to the end (a reloaded branch may lose the game a few ticks apart)
    assert [c["ok"] for c in s["checks"] if c["turn"] < 40] == [True] * 3
    assert s["resync_log"][0][
        "extras"
    ]  # the reload used the keyframe's extras file (hash_exact is False here: the live hash was faked)


def test_keyframes_carry_extras(episode_dir):
    rows = _jsonl(episode_dir / "keyframes.jsonl")
    assert rows
    for r in rows:
        ex = json.loads((episode_dir / r["file"].replace(".msav", ".extras.json")).read_text())
        assert {"rand_mathf", "entity_last_id", "update_id", "time_internal"} <= set(ex), r["file"]
        assert int(ex["tick"]) == r["tick"]


def test_jump_to_live_restores_the_keyframe_exactly_and_playback_continues(episode_dir, tmp_path):
    """A forced reload (jump to live) restores the keyframe's extras: the reloaded world hashes exactly like the live keyframe.

    Later keyframes can still drift: the save omits transient state (bullets in flight, unit AI, conveyor item phases; STATUS 2026-11-05
    determinism), so a busy episode is re-synced at keyframes; the mirror keeps playing to the end either way.
    """
    jump_turn = 60
    live = tmp_path / "live"
    (live / "keyframes").mkdir(parents=True)
    for n in ("episode.json", "initial.msav", "initial.extras.json"):
        if (episode_dir / n).exists():
            shutil.copy(episode_dir / n, live / n)
    actions = _jsonl(episode_dir / "actions.jsonl")
    kframes = _jsonl(episode_dir / "keyframes.jsonl")
    assert any(k["turn"] == jump_turn for k in kframes) and any(k["turn"] > jump_turn for k in kframes)

    def feed(lo: int, hi: int) -> None:
        for row in actions:
            if lo < row["turn"] <= hi:
                with open(live / "actions.jsonl", "a") as f:
                    f.write(json.dumps(row, separators=(",", ":")) + "\n")
        for k in kframes:
            if lo < k["turn"] <= hi:
                for ext in (".msav", ".extras.json"):
                    n = k["file"].replace(".msav", ext)
                    shutil.copy(episode_dir / n, live / n)
                with open(live / "keyframes.jsonl", "a") as f:
                    f.write(json.dumps(k, separators=(",", ":")) + "\n")

    feed(0, jump_turn)
    with MirrorProcess(
        live, tmp_path / "m", free_port(), speed="max", start_paused=True, exit_at_end=True
    ) as m:
        m.wait_event("ready")
        m.send(cmd="live")
        s = m.wait_status(lambda s: s["turn"] >= jump_turn, 30, "the jump to the keyframe")
        assert s["resync_log"][-1]["reason"] == "live" and s["resync_log"][-1]["turn"] == jump_turn
        assert s["resync_log"][-1]["extras"] and s["resync_log"][-1]["hash_exact"], s["resync_log"]
        feed(jump_turn, len(actions) + 1)
        shutil.copy(episode_dir / "metrics.json", live / "metrics.json")
        m.send(cmd="pause", value=False)
        s = m.wait_status(lambda s: s["state"] == "ended", 90, "the end of the replay")
    assert len([c for c in s["checks"] if c["turn"] > jump_turn]) >= 5, s[
        "checks"
    ]  # every later keyframe was still compared
    assert s["tick"] > 0 and s["state"] == "ended"


def test_spectator_sees_the_mirror_and_cannot_touch_the_game(episode_dir, tmp_path):
    """A real client joins a paused mirror and stays connected (HUD, labels, camera, snapshots flowing, spamming actions) while the
    replay runs through three keyframes at full speed: every keyframe hash must still match, so the spectator changed nothing."""
    result: dict[str, Any] = {}
    with MirrorProcess(
        episode_dir, tmp_path / "m", free_port(), speed="1", start_paused=True, idle_exit=5
    ) as m:
        m.wait_event("ready")

        def watch() -> None:
            result.update(
                run_client(
                    "--port",
                    str(m.port),
                    "--stay",
                    "12",
                    "--spam",
                    "--timeout",
                    "60",
                    log=tmp_path / "client.log",
                )
            )

        t = threading.Thread(target=watch)
        t.start()
        m.wait_status(lambda s: s["spectators"] == 1 and s["joins"], 40, "a spectator")
        s0 = m.status()
        m.send(cmd="run_to", turn=30)
        s = m.wait_status(lambda s: s["turn"] >= 30 and s["state"] == "paused", 60, "turn 30")
        t.join()
        s_after = m.wait_status(lambda s: s["spectators"] == 0, 20, "the spectator to leave")
    # the client loaded exactly the world the server serialised at that tick
    w = result["worlds"][0]
    assert w["map"] == "Ground Zero" and w["tick"] == s0["joins"][0]["tick"] == 0
    assert _parts_equal(w["hash_parts"], s0["joins"][0]["parts"]) == []
    assert w["player_team"] == "team#200" and not w["player_has_unit"]  # a core-less team: no unit
    # server-driven UI arrived
    titles = [mn["title"] for mn in result["menus"]]
    assert "Replay controls" in titles
    assert result["hud"] and "tick" in result["hud"][-1] and "survival/ground-zero-15" in result["hud"][-1]
    assert result["camera_packets"] > 0 and result["entity_snapshots"] > 0
    # actions were rejected and nothing leaked into the game
    assert s_after["rejected_actions"] >= 1, s_after
    assert [c["turn"] for c in s["checks"]] == [10, 20, 30] and all(c["ok"] for c in s["checks"]), s["checks"]
    assert s["resyncs"] == 0


def test_controls_menu_changes_playback_for_everyone_and_jump_to_live(episode_dir, tmp_path):
    kf_last = _jsonl(episode_dir / "keyframes.jsonl")[-1]
    with MirrorProcess(
        episode_dir, tmp_path / "m", free_port(), speed="1", start_paused=True, idle_exit=5
    ) as m:
        m.wait_event("ready")
        r1 = run_client(
            "--port",
            str(m.port),
            "--controls-pick",
            "1",
            "--stay",
            "2",
            "--timeout",
            "40",
            log=tmp_path / "c1.log",
        )  # 2x
        s = m.wait_status(lambda s: s["speed"] == "2x", 10, "2x")
        assert not s["paused"] and r1["exit_code"] == 0
        m.send(cmd="pause", value=True)
        r2 = run_client(
            "--port",
            str(m.port),
            "--controls-pick",
            "4",
            "--worlds",
            "2",
            "--stay",
            "2",
            "--timeout",
            "40",
            log=tmp_path / "c2.log",
        )  # jump to live
        s = m.wait_status(lambda s: s["turn"] >= kf_last["turn"], 20, "the latest keyframe")
    assert s["resync_log"][-1]["reason"] == "live" and s["resync_log"][-1]["turn"] == kf_last["turn"]
    assert (
        len(r2["worlds"]) == 2 and r2["worlds"][1]["tick"] == kf_last["tick"]
    )  # the client was sent the keyframe world


def test_jump_to_live_keeps_the_client_connected(episode_dir, tmp_path):
    """Regression: a world reload emptied Groups.player, the mirror counted zero spectators and exited under the client.

    The client here also runs the NetClient loop (client snapshots, pings, the 20 s snapshot and 30 s world-data timeouts) like the real one.
    """
    with MirrorProcess(
        episode_dir, tmp_path / "m", free_port(), speed="1", start_paused=True, idle_exit=1
    ) as m:
        m.wait_event("ready")
        r = run_client(
            "--port",
            str(m.port),
            "--steps",
            "say:/live|wait:2|sleep:4",
            "--stay",
            "1",
            "--timeout",
            "60",
            log=tmp_path / "c.log",
        )
        s = m.status()
        assert m.proc.poll() is None, "the mirror exited while a spectator was connected"
    assert r["exit_code"] == 0 and r["connected_at_end"] and not r["disconnected"], r["notes"]
    assert len(r["worlds"]) == 2 and s["resync_log"][-1]["reason"] == "live" and s["spectators"] == 1
    assert r["entity_snapshots"] > 20  # snapshots kept flowing into the reloaded world


def _lobby_port() -> int:
    with socket.socket() as s:
        try:
            s.bind(("", 6567))
            return 6567  # the port the client's LAN discovery probes
        except OSError:
            return free_port()


def test_lobby_discovery_menu_redirect_and_mirror_world(episode_dir, tmp_path):
    runs = episode_dir.parent
    port = _lobby_port()
    cmd = lobby_command(
        runs,
        port=port,
        public_host="127.0.0.1",
        mirror_speed=1,
        idle_exit=3,
        mirror_xmx="512m",
        lobby_xmx="384m",
    )
    lobby = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=open(tmp_path / "lobby.log", "w"), text=True)  # noqa: SIM115
    try:
        assert lobby.stdout is not None
        ready = json.loads(lobby.stdout.readline())
        assert ready["event"] == "ready" and ready["port"] == port
        args = ["--port", str(port), "--menu-pick", "ground-zero", "--spam", "--stay", "2", "--timeout", "90"]
        if port == 6567:
            args.append("--discover")
        r = run_client(*args, log=tmp_path / "client.log", timeout=120)
        status_file = runs / ".spectate" / "mirrors" / "ep1" / "status.json"
        st = json.loads(status_file.read_text())
        # let the mirror notice that the last spectator left, and check that it stops by itself
        deadline = time.time() + 30
        while time.time() < deadline and json.loads(status_file.read_text()).get("spectators", 1) != 0:
            time.sleep(0.2)
    finally:
        lobby.terminate()
        lobby.wait(timeout=15)
    assert r["exit_code"] == 0, r
    if port == 6567:  # appears in the Join list with no typing
        found = [h for h in r["discovered"] if h["port"] == 6567]
        assert found and found[0]["version"] == 160 and found[0]["type"] == "official", r["discovered"]
        assert "spectate" in found[0]["name"].lower()
    # lobby menu: one button per episode with scenario, agent, wave and status
    menu = r["menus"][0]
    assert menu["title"] == "Episodes"
    label = menu["options"][0][0]
    assert (
        "survival/ground-zero-15" in label
        and "reference" in label
        and "wave 15" in label
        and "finished" in label
    )
    # redirect to the mirror, which sent the world of the episode
    assert len(r["redirects"]) == 1 and r["redirects"][0]["port"] != port
    assert [w["map"] for w in r["worlds"]] == ["Benchmark spectator lobby", "Ground Zero"]
    mirror_world = r["worlds"][1]
    join = st["joins"][0]
    assert mirror_world["tick"] == join["tick"]
    assert (
        _parts_equal(mirror_world["hash_parts"], join["parts"]) == []
    )  # the client's tiles, buildings and units are the mirror's
    assert r["hud"] and r["labels"] > 0 and r["camera_packets"] > 0
    assert st["rejected_actions"] >= 1  # the spectator's ping/command were refused by the action filter
    assert st["initial_hash_ok"]
