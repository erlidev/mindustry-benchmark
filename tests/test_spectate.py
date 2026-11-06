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


def _feed_log(episode_dir: Path, live: Path, lo: int, hi: int) -> None:
    """Appends the turns lo < turn <= hi of a finished episode (rows, keyframes and their files) to a growing log."""
    (live / "keyframes").mkdir(parents=True, exist_ok=True)
    for row in _jsonl(episode_dir / "actions.jsonl"):
        if lo < row["turn"] <= hi:
            with open(live / "actions.jsonl", "a") as f:
                f.write(json.dumps(row, separators=(",", ":")) + "\n")
    for k in _jsonl(episode_dir / "keyframes.jsonl"):
        if lo < k["turn"] <= hi:
            for ext in (".msav", ".extras.json"):
                n = k["file"].replace(".msav", ext)
                shutil.copy(episode_dir / n, live / n)
            with open(live / "keyframes.jsonl", "a") as f:
                f.write(json.dumps(k, separators=(",", ":")) + "\n")


def _growing_log(episode_dir: Path, tmp_path: Path, upto: int) -> Path:
    live = tmp_path / "live"
    live.mkdir()
    for n in ("episode.json", "initial.msav", "initial.extras.json"):
        if (episode_dir / n).exists():
            shutil.copy(episode_dir / n, live / n)
    _feed_log(episode_dir, live, 0, upto)
    return live


def _seek(m: MirrorProcess, **cmd: Any) -> dict[str, Any]:
    n = len(m.status().get("seeks", []))
    m.send(**cmd)
    s = m.wait_status(lambda s: len(s.get("seeks", [])) > n, 60, "the seek")
    assert not s.get("error"), s["error"]
    return s["seeks"][-1]


def test_jump_to_live_replays_exactly_to_the_live_edge_and_playback_continues(episode_dir, tmp_path):
    """Jump to live fast-forwards the mirror's own (exact) timeline to the newest logged row: no reload, every keyframe on the way verified.

    (Before, it loaded the newest keyframe, which is a branch point: the save omits transient state, so later keyframes drifted.)
    """
    jump_turn = 60
    live = _growing_log(episode_dir, tmp_path, jump_turn)
    actions = _jsonl(episode_dir / "actions.jsonl")
    kframes = {k["turn"]: k for k in _jsonl(episode_dir / "keyframes.jsonl")}
    assert jump_turn in kframes and any(t > jump_turn for t in kframes)
    with MirrorProcess(
        live, tmp_path / "m", free_port(), speed="max", start_paused=True, exit_at_end=True
    ) as m:
        m.wait_event("ready")
        e = _seek(m, cmd="live")
        assert e["method"] == "continue" and e["exact"] and e["landed_turn"] == jump_turn
        assert e["keyframes_checked"] == 6 and e["keyframes_ok"] == 6, e
        assert e["hash"] == kframes[jump_turn]["state_hash"]
        s = m.status()
        assert s["resyncs"] == 0 and s["exact_timeline"]
        _feed_log(episode_dir, live, jump_turn, len(actions) + 1)
        shutil.copy(episode_dir / "metrics.json", live / "metrics.json")
        m.send(cmd="pause", value=False)
        s = m.wait_status(lambda s: s["state"] == "ended", 90, "the end of the replay")
    assert s["resyncs"] == 0 and s["keyframes_ok"] == s["keyframes_checked"] >= 12, s["checks"]
    metrics = json.loads((episode_dir / "metrics.json").read_text())
    assert s["state_hash"] == metrics["outcome"]["final_state_hash"]


def test_seek_backward_and_forward_lands_on_the_exact_state(episode_dir, tmp_path):
    kf = {k["turn"]: k for k in _jsonl(episode_dir / "keyframes.jsonl")}
    with MirrorProcess(
        episode_dir, tmp_path / "m", free_port(), speed="max", start_paused=True, idle_exit=30
    ) as m:
        m.wait_event("ready")
        # forward onto a keyframe: the hash is the live game's hash for that turn
        e = _seek(m, cmd="seek_turn", turn=40)
        assert (e["method"], e["landed_turn"], e["landed_tick"]) == ("continue", 40, kf[40]["tick"])
        assert e["hash"] == kf[40]["state_hash"] and e["keyframes_ok"] == e["keyframes_checked"] == 4
        # mid-turn tick, reached by continuing from the start of the episode...
        t_mid = kf[40]["tick"] + 777
        e1 = _seek(m, cmd="seek", tick=t_mid)
        assert e1["landed_tick"] == t_mid and e1["method"] == "continue" and e1["exact"]
        ahead = _seek(m, cmd="seek_turn", turn=120)  # far ahead
        assert ahead["hash"] == kf[120]["state_hash"]
        # ...and backward from near the end (the mirror replays from tick 0 within its budget): the same bits
        back = _seek(m, cmd="seek", tick=t_mid)
        assert back["method"] == "replay0" and back["exact"]
        assert back["hash"] == e1["hash"], (back, e1)
        assert back["ms"] < 3000
        # backward onto a keyframe again
        e3 = _seek(m, cmd="seek_turn", turn=20)
        assert e3["hash"] == kf[20]["state_hash"]
        s = m.status()
    assert s["resyncs"] == 0 and s["exact_timeline"]


def test_keyframe_seek_is_a_hash_exact_but_approximate_branch(episode_dir, tmp_path):
    """With no exact-replay budget the nearest keyframe is loaded: its own state is exact, what follows is a branch (flagged)."""
    kf = {k["turn"]: k for k in _jsonl(episode_dir / "keyframes.jsonl")}
    with MirrorProcess(
        episode_dir, tmp_path / "m", free_port(), speed="max", start_paused=True, idle_exit=30, seek_budget=0
    ) as m:
        m.wait_event("ready")
        e = _seek(m, cmd="seek_turn", turn=70)
        assert e["method"] == "keyframe" and e["keyframe_turn"] == 70 and e["keyframe_hash_exact"], e
        assert e["hash"] == kf[70]["state_hash"] and not e["exact"]
        e2 = _seek(m, cmd="seek", tick=kf[70]["tick"] + 500)  # forward: continues on the branch
        assert e2["method"] == "continue" and e2["landed_tick"] == kf[70]["tick"] + 500 and not e2["exact"]
        e2 = _seek(m, cmd="seek", tick=kf[70]["tick"] - 100)  # backward: the previous keyframe
        assert (
            e2["method"] == "keyframe"
            and e2["keyframe_turn"] == 60
            and e2["landed_tick"] == kf[70]["tick"] - 100
        )
        s = m.status()
        assert not s["exact_timeline"]
        # asking for the start goes back to the exact timeline
        e3 = _seek(m, cmd="seek", tick=0)
        assert e3["method"] == "replay0" and e3["exact"]
        assert m.status()["exact_timeline"]


def test_running_episode_opens_at_the_live_edge_and_seeks_clamp_to_it(episode_dir, tmp_path):
    live = _growing_log(episode_dir, tmp_path, 50)
    kf = {k["turn"]: k for k in _jsonl(episode_dir / "keyframes.jsonl")}
    with MirrorProcess(live, tmp_path / "m", free_port(), speed="1", start="live", start_paused=True) as m:
        m.wait_event("ready")
        s = m.wait_status(lambda s: s["seeks"], 30, "the start at the live edge")
        assert (
            s["seeks"][0]["landed_turn"] == 50
            and s["seeks"][0]["hash"] == kf[50]["state_hash"]
            and s["turn"] == 50
        )
        e = _seek(m, cmd="seek_turn", turn=5)
        assert e["landed_turn"] == 5 and e["method"] == "replay0"
        e = _seek(m, cmd="seek_turn", turn=999)  # beyond the log: the live edge
        assert e["landed_turn"] == 50 and e["hash"] == kf[50]["state_hash"]
        assert m.status()["live_turn"] == 50 and not m.status()["log_finished"]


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
    last_row = _jsonl(episode_dir / "actions.jsonl")[-1]
    with MirrorProcess(
        episode_dir, tmp_path / "m", free_port(), speed="1", start_paused=True, idle_exit=5
    ) as m:
        m.wait_event("ready")
        r1 = run_client(
            "--port",
            str(m.port),
            "--controls-pick",
            "2",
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
            "14",
            "--worlds",
            "2",
            "--stay",
            "2",
            "--timeout",
            "40",
            log=tmp_path / "c2.log",
        )  # jump to live
        s = m.wait_status(lambda s: s["turn"] >= last_row["turn"], 20, "the live edge")
    assert s["seeks"][-1]["landed_tick"] == last_row["tick_after"] and s["seeks"][-1]["exact"]
    assert (
        len(r2["worlds"]) == 2 and r2["worlds"][1]["tick"] == last_row["tick_after"]
    )  # the client was sent the world at the live edge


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
    assert len(r["worlds"]) == 2 and s["seeks"][-1]["landed_turn"] > 0
    assert r["entity_snapshots"] > 20  # snapshots kept flowing into the reloaded world


def test_client_navigates_with_menus_and_commands_without_disconnects(episode_dir, tmp_path):
    """Every control a spectator has, pressed through the real packets: buttons of the controls and timeline menus, chat commands."""
    kf = {k["turn"]: k for k in _jsonl(episode_dir / "keyframes.jsonl")}
    steps = "|".join(
        [
            "menu:Replay controls:2",  # 2x
            "sleep:1",
            "menu:Replay controls:0",  # pause
            "menu:Replay controls:8",  # +10 turns (reloads the world, controls come back after it)
            "wait:2",
            "menu:Replay controls:5",  # -10 turns
            "wait:3",
            "menu:Replay controls:10",  # next wave
            "wait:4",
            "menu:Replay controls:12",  # next event
            "wait:5",
            "menu:Replay controls:13",  # timeline...
            "menu:Timeline:2",  # 50%
            "wait:6",
            "menu:Replay controls:16",  # camera
            "menu:Replay controls:17",  # labels
            "say:/seek w9",
            "wait:7",
            "say:/seek t0",
            "wait:8",
            "say:/prev wave",
            "say:/follow",
            "say:/labels",
            "say:/live",
            "wait:9",
            "sleep:2",
        ]
    )
    with MirrorProcess(
        episode_dir, tmp_path / "m", free_port(), speed="1", start_paused=True, idle_exit=1
    ) as m:
        m.wait_event("ready")
        r = run_client(
            "--port", str(m.port), "--steps", steps, "--stay", "1", "--timeout", "90", log=tmp_path / "c.log"
        )
        s = m.status()
        assert m.proc.poll() is None
    assert r["exit_code"] == 0 and r["connected_at_end"] and not r["disconnected"], r["notes"]
    ticks = [w["tick"] for w in r["worlds"]]
    assert ticks[:3] == [0, kf[10]["tick"], 0]  # start, +10 turns, -10 turns
    assert len(ticks) == 9 and ticks[-1] == s["live_tick"], (ticks, r["notes"])
    assert all(e["exact"] and e["keyframes_ok"] == e["keyframes_checked"] for e in s["seeks"]), s["seeks"]
    assert s["resyncs"] == 0
    hud = r["hud"][-1]
    assert "REPLAY" in hud and "turn " in hud and "wave " in hud
    titles = {mn["title"] for mn in r["menus"]}
    assert {"Replay controls", "Timeline"} <= titles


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
        and "wave 15/15" in label
        and "won" in label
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


def test_lobby_round_trip_switching_episodes_and_controls_keep_the_client_connected(episode_dir, tmp_path):
    """Lobby -> mirror -> controls -> back to the lobby -> pick again: the finished episode replays from the start each time."""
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
        assert json.loads(lobby.stdout.readline())["event"] == "ready"
        steps = "say:/speed 4|sleep:1|say:/pause|say:/follow|say:/seek 50%|wait:3|say:/lobby|wait:4|menu:Episodes:0|wait:5|sleep:2"
        r = run_client(
            "--port",
            str(port),
            "--menu-pick",
            "ground-zero",
            "--steps",
            steps,
            "--stay",
            "1",
            "--timeout",
            "90",
            log=tmp_path / "client.log",
            timeout=120,
        )
    finally:
        lobby.terminate()
        lobby.wait(timeout=15)
    assert r["exit_code"] == 0 and r["connected_at_end"] and not r["disconnected"], r["notes"]
    assert [w["map"] for w in r["worlds"]] == [
        "Benchmark spectator lobby",
        "Ground Zero",
        "Ground Zero",
        "Benchmark spectator lobby",
        "Ground Zero",
    ]
    assert (
        r["worlds"][1]["tick"] < 600
    )  # a finished episode opens at its start (it is already running when the world is sent)
    assert 0 < r["worlds"][2]["tick"] < 56977  # 50%
    # the mirror is shared: coming back (within its idle time) finds the same timeline, wherever it is now
    assert r["worlds"][4]["tick"] >= r["worlds"][2]["tick"] or r["worlds"][4]["tick"] < 600
    assert len(r["redirects"]) == 3
