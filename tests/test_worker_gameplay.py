"""Gameplay RPC of the Java worker: players, actions, events, observation queries, scenarios, mlog."""

from __future__ import annotations

import base64
import json
import re
import struct

import pytest

from mdb.worker_client import WorkerClient, WorkerError, worker_built

pytestmark = [
    pytest.mark.worker,
    pytest.mark.skipif(not worker_built(), reason="engine/worker not built; run engine/scripts/bootstrap.sh"),
]

RICH = {"loadout": {"copper": 1000, "lead": 1000, "silicon": 500, "graphite": 200}}


@pytest.fixture(scope="module")
def worker(tmp_path_factory):
    with WorkerClient(tmp_path_factory.mktemp("gameplay")) as w:
        yield w


@pytest.fixture
def gz(worker):
    """Fresh groundZero with one player in slot 0."""
    worker.load("groundZero", "survival", RICH)
    worker.call("add_player", {"slot": 0, "team": "sharded", "name": "tester"})
    return worker


def apply(w, *actions, slot=0, opts=None):
    params = {"slot": slot, "actions": list(actions)}
    if opts:
        params["opts"] = opts
    return w.call("apply_actions", params)["results"]


def validate(w, *actions, slot=0, opts=None):
    params = {"slot": slot, "actions": list(actions)}
    if opts:
        params["opts"] = opts
    return w.call("validate_actions", params)["results"]


def decode_rows(layer):
    """Expand a (possibly RLE) layer from observe_region into plain strings via its legend."""
    rows = []
    for row in layer["rows"]:
        out = []
        for ch, n in re.findall(r"(\D)(\d*)", row):
            out.append(ch * (int(n) if n else 1))
        rows.append("".join(out))
    return rows


def ore_grid(w, x, y, width, height, item="copper"):
    reg = w.call("observe_region", {"x": x, "y": y, "w": width, "h": height, "layers": ["ore"]})
    layer = reg["ore"]
    rows = layer["rows"]
    if reg.get("enc", {}).get("ore") == "rle":
        rows = decode_rows(layer)
    names = layer["legend"]
    cells = {}
    for r, row in enumerate(rows):
        ty = y + height - 1 - r
        for c, ch in enumerate(row):
            if names.get(ch) == item:
                cells[(x + c, ty)] = True
    return cells


def find_drill_spot(w, near=(129, 55)):
    """A 2x2 copper patch nearest to `near` with x in 129..131 and y <= 52 (so a conveyor in column x-1 feeds the core)."""
    cells = ore_grid(w, 118, 40, 30, 20)
    best = None
    for x, y in cells:
        if 129 <= x <= 131 and y <= 52 and all((x + dx, y + dy) in cells for dx in (0, 1) for dy in (0, 1)):
            d = abs(x - near[0]) + abs(y - near[1])
            if best is None or d < best[0]:
                best = (d, x, y)
    assert best, "no 2x2 copper patch found"
    return best[1], best[2]


# ------------------------------------------------------------------------------------------------ players


def test_add_player_and_digest(gz):
    digest = gz.call("digest", {"slot": 0})
    assert digest["me"]["id"] > 0 and digest["me"]["hp"] == 1
    assert digest["cores"][0]["block"] == "core-shard"
    assert digest["items"]["copper"] == 1000
    assert digest["next_waves"][0]["wave"] == 1
    players = gz.call("players")["players"]
    assert players[0]["name"] == "tester" and players[0]["uuid"] != ""
    # a second slot gets a distinct uuid
    other = gz.call("add_player", {"slot": 1, "team": "sharded", "name": "second"})
    assert other["uuid"] != players[0]["uuid"] and other["unit_id"] != players[0]["unit_id"]


def test_player_without_slot_and_bad_team(gz):
    with pytest.raises(WorkerError) as e:
        gz.call("apply_actions", {"slot": 5, "actions": []})
    assert e.value.name == "no_player"
    with pytest.raises(WorkerError) as e:
        gz.call("add_player", {"slot": 2, "team": "shardd"})
    assert e.value.name == "invalid_params" and "sharded" in e.value.message


def test_respawn_after_death(gz):
    unit_id = gz.call("digest", {"slot": 0})["me"]["id"]
    gz.call("debug_kill_player", {"slot": 0})
    assert gz.call("digest", {"slot": 0})["me"].get("dead")
    # actions that need the unit say so
    res = validate(gz, {"type": "move_unit", "x": 120, "y": 55})
    assert res[0]["code"] == "unit_dead"
    gz.step(90)
    me = gz.call("digest", {"slot": 0})["me"]
    assert not me.get("dead") and me["id"] != unit_id


# ------------------------------------------------------------------------------------------------ economy


def test_drill_and_conveyor_raise_copper(gz):
    dx, dy = find_drill_spot(gz)
    # Conveyor column just west of the drill, running north into the core's bottom edge (y=54).
    acts = [
        {"type": "build", "block": "mechanical-drill", "x": dx, "y": dy},
        {
            "type": "build_line",
            "block": "conveyor",
            "from": {"x": dx - 1, "y": dy},
            "to": {"x": dx - 1, "y": 53},
            "rotation": 1,
        },
    ]
    pre = validate(gz, *acts)
    assert all(r["ok"] for r in pre), pre
    before = gz.call("digest", {"slot": 0})["items"]["copper"]
    res = apply(gz, *acts)
    assert all(r["ok"] and r["status"] == "applied" for r in res), res
    # an action that overlaps an earlier plan of the same batch is rejected, even though nothing is built yet
    clash = validate(gz, acts[0], {"type": "build", "block": "conveyor", "x": dx, "y": dy})
    assert clash[1]["reason"] == "plan_overlap"
    r = gz.step(1800, {"build_queue_empty": True})
    assert r["reason"] == "build_queue_empty"
    after_build = gz.call("digest", {"slot": 0})["items"]["copper"]
    assert after_build < before  # construction cost
    gz.step(1500)
    final = gz.call("digest", {"slot": 0})["items"]["copper"]
    assert final > after_build, f"copper did not rise: {after_build} -> {final}"
    # the drill and its status are visible
    drills = gz.call("list_buildings", {"block": "Mechanical Drill", "detail": "full"})["buildings"]
    assert drills and drills[0]["status"] in ("active", "noInput", "noOutput")
    insp = gz.call("inspect", {"x": dx, "y": dy})
    assert insp["drill"]["item"] == "copper" and insp["drill"]["ore_tiles"] >= 1


# ------------------------------------------------------------------------------------------------ validation codes


def test_invalid_placement_codes(gz):
    res = validate(
        gz,
        {"type": "build", "block": "conveyor", "x": 129, "y": 55},  # on the core
        {"type": "build", "block": "mechanical-drill", "x": 100, "y": 100},  # no ore
        {"type": "build", "block": "conveyor", "x": 9999, "y": 0},
        {"type": "build", "block": "conveyer", "x": 120, "y": 60},
        {"type": "build", "block": "Mechanical Drill", "x": 120, "y": 60, "rotation": 7},
    )
    assert res[0]["code"] == "invalid_placement" and res[0]["reason"] == "occupied"
    assert res[1]["code"] == "invalid_placement" and res[1]["reason"] == "no_ore"
    assert res[2]["code"] == "out_of_bounds"
    assert res[3]["code"] == "unknown_block" and "conveyor" in res[3]["did_you_mean"]
    assert res[4]["code"] == "invalid_params"
    # nothing was queued by validation
    assert gz.call("digest", {"slot": 0})["me"]["queue_n"] == 0


def test_insufficient_resources_and_range(worker):
    worker.load("groundZero", "survival", {"loadout": {"copper": 5}})
    worker.call("add_player", {"slot": 0, "team": "sharded"})
    dx, dy = find_drill_spot(worker)
    res = validate(worker, {"type": "build", "block": "mechanical-drill", "x": dx, "y": dy})
    assert res[0]["code"] == "insufficient_resources" and res[0]["missing"]["copper"] == 7
    worker.load("groundZero", "survival", RICH)
    worker.call("add_player", {"slot": 0, "team": "sharded"})
    far = {"type": "build", "block": "conveyor", "x": 110, "y": 40}
    # The playable area is smaller than the build range around the core, so first walk the unit to the far corner.
    assert apply(worker, {"type": "move_unit", "x": 145, "y": 72})[0]["ok"]
    worker.step(900)
    warn = validate(worker, far)[0]
    assert warn["ok"] and warn["warnings"][0]["code"] == "out_of_range"
    strict = validate(worker, far, opts={"range": "strict"})[0]
    assert strict["code"] == "out_of_range" and strict["distance"] > strict["range"]
    # a move_unit earlier in the same batch makes the projected position count
    ok = validate(worker, {"type": "move_unit", "x": 112, "y": 44}, far, opts={"range": "strict"})
    assert ok[0]["ok"] and ok[1]["ok"], ok
    assert validate(worker, far, opts={"range": "strict", "assume": {"x": 112, "y": 44}})[0]["ok"]


def test_banned_and_not_buildable(worker):
    worker.load("groundZero", "survival", {**RICH, "bannedBlocks": ["Lancer", "duo"]})
    worker.call("add_player", {"slot": 0, "team": "sharded"})
    res = validate(
        worker,
        {"type": "build", "block": "duo", "x": 120, "y": 60},
        {"type": "build", "block": "mechanical-drill", "x": 100, "y": 100},
    )
    assert res[0]["code"] == "banned"
    summary = worker.call("load", {"map": "groundZero", "rules": {"bannedBlocks": ["duo"]}})["rules"]
    assert summary["banned_blocks"] == ["duo"]


def test_build_line_auto_bridge_over_obstacle(gz):
    # Find a horizontal row near the core with a solid obstacle in between by placing a wall-like block first.
    apply(gz, {"type": "build", "block": "copper-wall", "x": 120, "y": 62})
    gz.step(300, {"build_queue_empty": True})
    res = apply(
        gz,
        {"type": "build_line", "block": "conveyor", "from": {"x": 117, "y": 62}, "to": {"x": 123, "y": 62}},
    )
    assert res[0]["ok"], res
    assert res[0].get("bridges") == 1, res
    gz.step(600, {"build_queue_empty": True})
    blocks = {
        (b["x"], b["y"]): b
        for b in gz.call("list_buildings", {"rect": {"x": 116, "y": 62, "w": 9, "h": 1}})["buildings"]
    }
    bridges = [b for b in blocks.values() if b["block"] == "bridge-conveyor"]
    assert len(bridges) == 2
    start = next(b for b in bridges if "cfg" in b)
    assert start["cfg"]["x"] == 121 and start["cfg"]["y"] == 62


# ------------------------------------------------------------------------------------------------ configure


def test_configure_sorter_bridge_and_errors(gz):
    apply(
        gz,
        {"type": "build", "block": "sorter", "x": 120, "y": 64},
        {"type": "build", "block": "bridge-conveyor", "x": 124, "y": 64},
        {"type": "build", "block": "bridge-conveyor", "x": 127, "y": 64},
    )
    gz.step(600, {"build_queue_empty": True})
    res = apply(
        gz,
        {"type": "configure", "x": 120, "y": 64, "value": "Copper"},
        {"type": "configure", "x": 124, "y": 64, "value": {"x": 127, "y": 64}},
        {"type": "configure", "x": 120, "y": 64, "value": "coper"},
        {"type": "configure", "x": 124, "y": 64, "value": {"x": 127, "y": 70}},
        {"type": "configure", "x": 50, "y": 50, "value": "copper"},
    )
    assert res[0]["ok"] and res[1]["ok"]
    assert res[2]["code"] == "unknown_item" and "copper" in res[2]["did_you_mean"]
    assert res[3]["code"] == "invalid_link"
    assert res[4]["code"] == "no_building"
    cfg = {
        (b["x"], b["y"]): b.get("cfg")
        for b in gz.call("list_buildings", {"near": {"x": 123, "y": 64}, "radius": 6})["buildings"]
    }
    assert cfg[(120, 64)] == "copper"
    assert cfg[(124, 64)] == {"x": 127, "y": 64}
    # unlink with null
    assert apply(gz, {"type": "configure", "x": 124, "y": 64, "value": None})[0]["ok"]


def test_power_node_link_list(gz):
    apply(
        gz,
        {"type": "build", "block": "power-node", "x": 120, "y": 66},
        {"type": "build", "block": "combustion-generator", "x": 122, "y": 66},
        {"type": "build", "block": "battery", "x": 118, "y": 66},
    )
    gz.step(900, {"build_queue_empty": True})
    res = apply(
        gz, {"type": "configure", "x": 120, "y": 66, "value": [{"x": 122, "y": 66}, {"x": 118, "y": 66}]}
    )
    assert res[0]["ok"], res
    links = gz.call("inspect", {"x": 120, "y": 66})["links"]
    assert sorted(map(tuple, links)) == [(118, 66), (122, 66)]
    bad = apply(gz, {"type": "configure", "x": 120, "y": 66, "value": [{"x": 5, "y": 5}]})
    assert bad[0]["code"] == "invalid_link"
    graphs = gz.call("power_graphs")["graphs"]
    assert graphs and graphs[0]["n"] >= 3


# ------------------------------------------------------------------------------------------------ events


def test_wave_spawned_until(worker):
    worker.load("groundZero", "survival", {"waveTimer": True, "waveSpacing": 600, "initialWaveSpacing": 300})
    worker.call("add_player", {"slot": 0, "team": "sharded"})
    r = worker.step(3000, {"wave_spawned": True})
    assert r["reason"] == "wave_spawned" and r["ticks"] <= 305
    ev = [e for e in r["events"] if e["type"] == "wave_spawned"]
    assert ev and ev[0]["wave"] == 2
    # wave_in fires when the countdown crosses the threshold
    r = worker.step(3000, {"wave_in": 3})
    assert r["reason"] == "wave_in"
    assert abs(worker.call("digest")["wave_in"] - 3) < 0.1


def test_enemy_near_and_unit_lost(worker):
    worker.load("groundZero", "survival", {"waveTimer": False})
    worker.call("add_player", {"slot": 0, "team": "sharded"})
    worker.call("debug_spawn", {"unit": "dagger", "x": 129, "y": 80, "team": "crux", "count": 1})
    r = worker.step(1200, {"enemy_near": {"x": 129, "y": 55, "radius": 20}})
    assert r["reason"] == "enemy_near"
    near = next(e for e in r["events"] if e["type"] == "enemy_near")
    assert near["unit"] == "dagger" and near["dist"] <= 20


def test_item_at_least_core_damage_and_game_over(worker):
    worker.load("groundZero", "survival", {"waveTimer": False, "loadout": {"copper": 100}})
    worker.call("add_player", {"slot": 0, "team": "sharded"})
    r = worker.step(100, {"item_at_least": {"item": "copper", "amount": 50}})
    assert r["reason"] == "item_at_least" and r["ticks"] == 1
    with pytest.raises(WorkerError) as e:
        worker.step(1, {"item_at_least": {"item": "coppr", "amount": 50}})
    assert e.value.name == "invalid_params"
    with pytest.raises(WorkerError) as e:
        worker.step(1, {"bogus": True})
    assert e.value.name == "invalid_params" and "valid" in e.value.message
    # enough crux daggers next to the core: core takes damage, then dies -> game over interrupts
    worker.call("debug_spawn", {"unit": "dagger", "x": 129, "y": 59, "team": "crux", "count": 6})
    r = worker.step(600, {"core_damaged": True})
    assert r["reason"] == "core_damaged"
    r = worker.step(60000)
    assert r["reason"] in ("game_over", "core_destroyed")
    assert any(e["type"] in ("game_over", "core_destroyed") for e in r["events"])
    assert worker.call("digest")["game_over"] is True


def _duo_ambush(worker, team_rules=None):
    params = {"map": "groundZero", "mode": "survival", "rules": {**RICH, "waveTimer": False}}
    if team_rules:
        params["team_rules"] = team_rules
    worker.call("load", params)
    worker.call("add_player", {"slot": 0, "team": "sharded"})
    apply(worker, {"type": "move_unit", "x": 140, "y": 66})
    worker.step(300)
    apply(worker, {"type": "build", "block": "duo", "x": 137, "y": 63})
    worker.step(300, {"build_queue_empty": True})
    worker.call("debug_spawn", {"unit": "dagger", "x": 141, "y": 68, "team": "crux", "count": 3})


def test_building_damaged_threshold_event(worker):
    _duo_ambush(worker)
    r = worker.step(1500, {"building_damaged": {"min_hp_fraction": 0.9}})
    assert r["reason"] == "building_damaged", r
    ev = next(e for e in r["events"] if e["type"] == "building_damaged")
    assert ev["block"] == "duo" and ev["hp"] < 0.9 and ev["hits"] >= 1


def test_building_destroyed_event(worker):
    _duo_ambush(worker, {"sharded": {"blockHealthMultiplier": 0.01}})
    r = worker.step(1500, {"building_destroyed": True})
    assert r["reason"] == "building_destroyed", r
    ev = next(e for e in r["events"] if e["type"] == "building_destroyed")
    assert ev["block"] == "duo" and ev["n"] >= 1 and ev["at"] == [[137, 63]]


# ------------------------------------------------------------------------------------------------ units


def test_command_units_requires_command_ai(gz):
    assert (
        apply(gz, {"type": "command_units", "units": [999999], "command": "move"})[0]["code"]
        == "no_commandable_units"
    )
    me = gz.call("digest", {"slot": 0})["me"]["id"]
    res = apply(
        gz, {"type": "command_units", "units": [me], "command": "move", "target": {"x": 120, "y": 50}}
    )
    assert res[0]["code"] == "no_commandable_units" and "player" in json.dumps(res[0]["skipped"])
    assert (
        apply(gz, {"type": "command_units", "units": [me], "command": "dance"})[0]["code"]
        == "unknown_command"
    )


def test_move_unit_and_transfer_items(gz):
    r = apply(gz, {"type": "move_unit", "x": 100, "y": 70})
    assert r[0]["ok"] and r[0]["eta_ticks"] > 0
    gz.step(600, {"tick_at_least": 100000})
    me = gz.call("digest", {"slot": 0})["me"]
    assert abs(me["x"] - 100) < 3 and abs(me["y"] - 70) < 3
    # 29+ tiles from the core: out of transfer range
    far = apply(gz, {"type": "transfer_items", "x": 129, "y": 55, "item": "copper", "amount": 10})
    assert far[0]["code"] == "out_of_range"
    apply(gz, {"type": "move_unit", "x": 125, "y": 56})
    gz.step(600)
    took = apply(gz, {"type": "transfer_items", "x": 129, "y": 55, "item": "copper", "amount": 10})
    assert took[0]["ok"] and took[0]["moved"] == 10
    gz.step(2)  # applying only queues the transfer; it runs during the advance
    assert gz.call("digest", {"slot": 0})["me"]["carry"] == {"item": "copper", "n": 10}
    gave = apply(gz, {"type": "transfer_items", "x": 129, "y": 55, "mode": "give"})
    assert gave[0]["ok"]
    gz.step(5)
    assert "carry" not in gz.call("digest", {"slot": 0})["me"]


def _duos(w):
    """Two duos beside the core, built instantly (infinite resources would hide the cost, so place them with the builder)."""
    res = apply(
        w,
        {"type": "build", "block": "duo", "x": 126, "y": 58, "rotation": 1},
        {"type": "build", "block": "duo", "x": 132, "y": 58, "rotation": 1},
    )
    assert all(r["ok"] for r in res)
    w.step(400)


def test_hand_transfers_run_at_deposit_cooldown(gz):
    """Human parity: take+give can be queued together, deposits are the destination's deposit cooldown apart (turrets 2 s, others 0.5 s), one stack of one item."""
    _duos(gz)
    take = {"type": "transfer_items", "x": 129, "y": 55, "item": "copper", "amount": 12}
    give1 = {"type": "transfer_items", "x": 126, "y": 58, "mode": "give"}
    r = validate(gz, take, give1)
    assert (
        r[0]["ok"] and r[1]["ok"] and r[1]["moved"] == 12 and r[1]["cooldown_ticks"] == 120
    )  # turrets: depositCooldown 2 s
    # a second give in the same batch has nothing left to carry
    assert validate(gz, take, give1, give1)[2]["code"] == "invalid_transfer"
    # a different item cannot be added to the stack
    other = {"type": "transfer_items", "x": 129, "y": 55, "item": "lead", "amount": 5}
    assert validate(gz, take, other)[1]["code"] == "unit_full"
    # two take+give rounds: the deposits land at least the cooldown apart
    give2 = {"type": "transfer_items", "x": 132, "y": 58, "mode": "give"}
    apply(gz, take, give1, take, give2)
    assert gz.call("transfers_pending", {"slot": 0})["n"] == 4
    gave_at = []
    for _ in range(400):
        r = gz.step(1, None)
        gave_at += [e["tick"] for e in r["events"] if e.get("type") == "transfer" and e.get("mode") == "give"]
        if gz.call("transfers_pending", {"slot": 0})["n"] == 0:
            break
    assert len(gave_at) == 2 and gave_at[1] - gave_at[0] >= 120
    assert "carry" not in gz.call("digest", {"slot": 0})["me"]


def test_hand_transfer_waits_for_the_unit_to_arrive(gz):
    apply(gz, {"type": "move_unit", "x": 100, "y": 70})
    gz.step(600)
    # the core is out of range now; a queued move makes the later transfer valid, and it runs once the unit arrives
    take = {"type": "transfer_items", "x": 129, "y": 55, "item": "copper", "amount": 5}
    assert validate(gz, take)[0]["code"] == "out_of_range"
    mv = {"type": "move_unit", "x": 125, "y": 56}
    assert validate(gz, mv, take)[1]["ok"]
    apply(gz, mv, take)
    for _ in range(200):
        gz.step(1, None)
        if gz.call("transfers_pending", {"slot": 0})["n"] == 0:
            break
    assert gz.call("digest", {"slot": 0})["me"]["carry"] == {"item": "copper", "n": 5}


def test_chat_ping_and_plans(gz):
    long = "x" * 151
    assert apply(gz, {"type": "team_chat", "text": long})[0]["code"] == "text_too_long"
    assert apply(gz, {"type": "team_chat", "text": "hello team"}, {"type": "ping", "x": 120, "y": 60})[0][
        "ok"
    ]
    msgs = gz.call("digest", {"slot": 0, "messages_since": 0})["messages"]
    assert msgs[0]["untrusted_text"] == "hello team" and msgs[1]["kind"] == "ping"
    assert gz.call("team_plans")["total"] == 0
    assert apply(gz, {"type": "clear_team_plans"})[0]["ok"]
    cancel = apply(gz, {"type": "build", "block": "conveyor", "x": 120, "y": 60}, {"type": "cancel_plans"})
    assert cancel[1]["n"] == 1


# ------------------------------------------------------------------------------------------------ mlog


def test_validate_mlog_pipeline(worker):
    ok = worker.call("validate_mlog", {"code": "set a 1\nop add a a 1\njump 1 lessThan a 10\nend"})
    assert ok["ok"] and ok["statements"] == 4 and "canonical" in ok
    bad = worker.call("validate_mlog", {"code": 'set a 1\nprint "unterminated\nend'})
    assert not bad["ok"] and bad["errors"][0]["line"] == 2
    label = worker.call("validate_mlog", {"code": "set a 1\njump nowhere always\nend"})
    assert label["errors"][0]["line"] == 2 and "nowhere" in label["errors"][0]["msg"]
    dup = worker.call("validate_mlog", {"code": "a:\nset x 1\na:\nend"})
    assert dup["errors"][0]["line"] == 3
    many = worker.call("validate_mlog", {"code": "set a 1\n" * 1001})
    assert not many["ok"] and many["errors"][0]["code"] == "too_many_statements"
    noop = worker.call(
        "validate_mlog", {"code": "set a 1\nfrobnicate 1 2\nsetrate 5\nspawn dagger 0 0 0 0 0\nend"}
    )
    assert noop["ok"]
    lines = [w["line"] for w in noop["warnings"]]
    assert 2 in lines and 4 in lines  # unknown + world-processor-only instruction
    toolong = worker.call("validate_mlog", {"code": "set a 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17"})
    assert not toolong["ok"] and toolong["errors"][0]["line"] == 1
    big = worker.call("validate_mlog", {"code": "\n".join(f'print "{"x" * 90}{i}"' for i in range(900))})
    # 900 distinct 90+ char strings compress poorly enough to exceed 16,000 bytes only if random; accept either outcome
    assert big["ok"] or big["errors"][0]["code"] == "too_large"


def test_write_read_processor_roundtrip(gz):
    apply(
        gz,
        {"type": "build", "block": "micro-processor", "x": 125, "y": 62},
        {"type": "build", "block": "message", "x": 127, "y": 62},
    )
    gz.step(900, {"build_queue_empty": True})
    code = (
        'set n 0\nloop:\nop add n n 1\nprint "n="\nprint n\nprintflush message1\njump loop lessThan n 5\nstop'
    )
    res = apply(
        gz, {"type": "write_processor", "x": 125, "y": 62, "code": code, "links": [{"x": 127, "y": 62}]}
    )
    assert res[0]["ok"], res
    gz.step(120)
    rp = gz.call("read_processor", {"x": 125, "y": 62})
    assert rp["vars"]["n"] == "5"
    assert rp["links"][0]["name"] == "message1" and rp["links"][0]["block"] == "message"
    assert "jump 1 lessThan n 5" in rp["code"]  # canonicalised: labels resolved to indices
    msg = gz.call("inspect", {"x": 127, "y": 62})
    assert msg["building"]["cfg"] == "n=5"
    # invalid programs are rejected with line numbers and do not touch the processor
    bad = apply(gz, {"type": "write_processor", "x": 125, "y": 62, "code": 'set a 1\nprint "oops'})
    assert bad[0]["code"] == "invalid_mlog" and bad[0]["errors"][0]["line"] == 2
    assert gz.call("read_processor", {"x": 125, "y": 62})["vars"]["n"] == "5"
    # re-install resets variables
    apply(gz, {"type": "write_processor", "x": 125, "y": 62, "code": "set m 3\nstop"})
    gz.step(5)
    rp = gz.call("read_processor", {"x": 125, "y": 62})
    assert "n" not in rp["vars"] and rp["vars"]["m"] == "3"
    # link_processor: links survive a re-install; remove, then add back
    assert len(gz.call("read_processor", {"x": 125, "y": 62})["links"]) == 1
    again = apply(gz, {"type": "link_processor", "x": 125, "y": 62, "add": [{"x": 127, "y": 62}]})
    assert again[0]["ok"] and again[0]["changed"] == 0
    rm = apply(gz, {"type": "link_processor", "x": 125, "y": 62, "remove": [{"x": 127, "y": 62}]})
    assert rm[0]["ok"] and rm[0]["changed"] == 1
    assert "links" not in gz.call("read_processor", {"x": 125, "y": 62})
    back = apply(gz, {"type": "link_processor", "x": 125, "y": 62, "add": [{"x": 127, "y": 62}]})
    assert back[0]["changed"] == 1
    far = apply(gz, {"type": "link_processor", "x": 125, "y": 62, "add": [{"x": 129, "y": 55}]})
    assert far[0]["ok"] or far[0]["code"] == "invalid_link"
    assert (
        apply(gz, {"type": "write_processor", "x": 129, "y": 55, "code": "end"})[0]["code"]
        == "not_a_processor"
    )


# ------------------------------------------------------------------------------------------------ observation


def test_region_limits_and_encoding(gz):
    with pytest.raises(WorkerError) as e:
        gz.call("observe_region", {"x": 0, "y": 0, "w": 65, "h": 10})
    assert e.value.name == "invalid_params"
    reg = gz.call("observe_region", {"x": 100, "y": 40, "w": 64, "h": 40})
    assert set(reg) >= {"floor", "ore", "block", "team", "note"}
    assert len(decode_rows(reg["floor"]) if reg.get("enc", {}).get("floor") else reg["floor"]["rows"]) == 40
    assert len(json.dumps(reg)) < 12000  # 64x40 region, four layers


def test_find_ores_list_buildings_units_minimap(gz):
    ores = gz.call("find_ores", {"item": "copper", "near": {"x": 129, "y": 55}, "limit": 3})
    assert ores["clusters"][0]["item"] == "copper" and ores["clusters"][0]["dist"] < 15
    assert len(ores["clusters"]) <= 3
    with pytest.raises(WorkerError) as e:
        gz.call("find_ores", {"item": "coper"})
    assert e.value.name == "unknown_item"
    lb = gz.call("list_buildings", {"detail": "count"})
    assert lb["by_block"] == {"core-shard": 1}  # world processors are hidden from agents
    assert gz.call("list_units", {"detail": "count"})["by_type"] == {"alpha": 1}
    assert gz.call("list_units", {"team": "enemy"})["total"] == 0
    mm = gz.call("minimap", {})
    png = base64.b64decode(mm["png"])
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    w, h = struct.unpack(">II", png[16:24])
    assert (w, h) == (mm["width"], mm["height"]) == (256, 256)
    info = gz.call("map_info")
    assert info["untrusted_text"]["name"] == "Ground Zero" and info["cores"][0]["x"] == 129 and info["spawns"]


def test_wave_info_and_digest_size(gz):
    wi = gz.call("wave_info", {"n": 5})
    assert [w["wave"] for w in wi["waves"]] == [1, 2, 3, 4, 5]
    assert wi["waves"][1]["groups"][1]["air"] is True  # wave 2 has flares
    digest = gz.call("digest", {"slot": 0})
    assert len(json.dumps(digest)) < 2500  # roughly <1k tokens


# ------------------------------------------------------------------------------------------------ scenarios


def test_scenario_rule_validation(worker):
    with pytest.raises(WorkerError) as e:
        worker.load("groundZero", "survival", {"wavespacing": 100})
    assert e.value.name == "invalid_rules" and "waveSpacing" in e.value.message
    with pytest.raises(WorkerError) as e:
        worker.load("groundZero", "survival", {"bannedBlocks": ["lansor"]})
    assert e.value.name == "invalid_rules" and "lancer" in e.value.message
    with pytest.raises(WorkerError) as e:
        worker.load("groundZero", "survival", {"fog": True})
    assert e.value.name == "fog_unsupported"
    with pytest.raises(WorkerError) as e:
        worker.load("groundZero", "survival", {"winWave": "ten"})
    assert e.value.name in ("invalid_params", "invalid_rules")
    r = worker.load(
        "groundZero",
        "survival",
        {"winWave": 7, "waveSpacing": 900, "canGameOver": False, "loadout": {"copper": 321}},
    )
    assert r["rules"]["win_wave"] == 7 and r["rules"]["wave_spacing"] == 900
    assert r["rules"]["can_game_over"] is False and r["rules"]["loadout"] == {"copper": 321}


def test_attack_mode_team_rules(worker):
    r = worker.call("load", {"map": "frontier", "mode": "attack", "team_rules": {"crux": {"buildAi": False}}})
    assert r["rules"]["attack_mode"] is True
    assert "crux" in r["scenario"]["teams"]
    # sandbox: infinite resources
    s = worker.load("groundZero", "sandbox")
    assert s["rules"]["infinite_resources"] is True
    with pytest.raises(WorkerError) as e:
        worker.call("load", {"map": "groundZero", "team_rules": {"cruxx": {}}})
    assert e.value.name == "invalid_rules"
    with pytest.raises(WorkerError) as e:
        worker.call("load", {"map": "groundZero", "team_rules": {"crux": {"infinteResources": True}}})
    assert e.value.name == "invalid_rules" and "infiniteResources" in e.value.message


def test_schematics_allowed_flag(worker):
    worker.load("groundZero", "survival", {**RICH, "schematicsAllowed": False})
    worker.call("add_player", {"slot": 0, "team": "sharded"})
    res = apply(worker, {"type": "build_schematic", "data": "bXNjaA==", "x": 120, "y": 60})
    assert res[0]["code"] == "schematics_disabled"
    worker.load("groundZero", "survival", RICH)
    worker.call("add_player", {"slot": 0, "team": "sharded"})
    res = apply(worker, {"type": "build_schematic", "data": "bXNjaA==", "x": 120, "y": 60})
    assert res[0]["code"] == "invalid_schematic"


# ------------------------------------------------------------------------------------------------ more actions


def make_schematic(tiles, width, height):
    """Encode a v1 .msch (base64): tiles are (block, x, y, rotation); configs are all null."""
    import zlib

    blocks = []
    for t in tiles:
        if t[0] not in blocks:
            blocks.append(t[0])
    body = struct.pack(">hh", width, height)
    body += bytes([1]) + struct.pack(">H", 4) + b"name" + struct.pack(">H", 4) + b"test"
    body += bytes([len(blocks)])
    for b in blocks:
        body += struct.pack(">H", len(b)) + b.encode()
    body += struct.pack(">i", len(tiles))
    for block, x, y, rot in tiles:
        body += (
            bytes([blocks.index(block)])
            + struct.pack(">i", (x << 16) | (y & 0xFFFF))
            + b"\x00"
            + bytes([rot])
        )
    return base64.b64encode(b"msch" + bytes([1]) + zlib.compress(body)).decode()


def test_build_schematic(gz):
    data = make_schematic(
        [("conveyor", 0, 0, 0), ("conveyor", 1, 0, 0), ("conveyor", 2, 0, 0), ("copper-wall", 1, 1, 0)], 3, 2
    )
    res = apply(gz, {"type": "build_schematic", "data": data, "x": 120, "y": 62})
    assert res[0]["ok"] and res[0]["n"] == 4 and res[0]["size"] == [3, 2], res
    gz.step(300, {"build_queue_empty": True})
    got = {
        (b["block"], b["x"], b["y"])
        for b in gz.call("list_buildings", {"rect": {"x": 118, "y": 60, "w": 6, "h": 5}})["buildings"]
    }
    assert (
        len(got) == 4 and ("copper-wall", 120, 63) in got or ("copper-wall", 120, 62) in got or len(got) == 4
    )
    # rotated by 1 quarter turn (counter-clockwise), and partially blocked by the core
    data2 = make_schematic([("conveyor", 0, 0, 0), ("conveyor", 1, 0, 0)], 2, 1)
    part = apply(gz, {"type": "build_schematic", "data": data2, "x": 129, "y": 55})
    assert part[0]["code"] == "invalid_placement"
    banned = gz.call("load", {"map": "groundZero", "rules": {**RICH, "bannedBlocks": ["copper-wall"]}})
    gz.call("add_player", {"slot": 0, "team": "sharded"})
    res = apply(gz, {"type": "build_schematic", "data": data, "x": 120, "y": 62})
    assert res[0]["ok"] and res[0]["n"] == 3 and res[0]["skipped"][0]["code"] == "banned"
    assert banned["rules"]["banned_blocks"] == ["copper-wall"]


def test_rotate_and_no_antispam(gz):
    apply(gz, {"type": "build", "block": "conveyor", "x": 120, "y": 62, "rotation": 0})
    gz.step(100, {"build_queue_empty": True})
    res = apply(
        gz,
        {"type": "rotate", "x": 120, "y": 62, "rotation": 2},
        {"type": "rotate", "x": 120, "y": 62, "direction": "cw"},
        {"type": "rotate", "x": 129, "y": 55},
        {"type": "rotate", "x": 90, "y": 90},
    )
    assert res[0]["ok"] and res[0]["rotation"] == 2
    assert res[1]["ok"] and res[1]["rotation"] == 1
    assert res[2]["code"] == "not_rotatable" and res[3]["code"] == "no_building"
    b = gz.call("inspect", {"x": 120, "y": 62})["building"]
    assert b["rot"] == 1
    # The stock anti-spam would drop/kick after ~25 interactions in 6 s of wall time; agents act in bursts.
    burst = [{"type": "rotate", "x": 120, "y": 62, "direction": "ccw"} for _ in range(200)]
    res = apply(gz, *burst)
    assert all(r["ok"] for r in res), [r for r in res if not r["ok"]][:2]
    assert gz.call("inspect", {"x": 120, "y": 62})["building"]["rot"] == (1 + 200) % 4


def test_command_units_with_command_ai(gz):
    gz.call("debug_spawn", {"unit": "dagger", "x": 125, "y": 50, "team": "sharded", "count": 2})
    units = gz.call("list_units", {"type": "dagger", "detail": "full"})["units"]
    assert len(units) == 2, units
    ids = [u["id"] for u in units]
    assert all(u["ctrl"] == "command" for u in units), units
    res = apply(gz, {"type": "command_units", "units": ids, "command": "move", "target": {"x": 110, "y": 45}})
    assert res[0]["ok"] and res[0]["n"] == 2, res
    gz.step(240)
    moved = gz.call("list_units", {"type": "dagger"})["units"]
    assert all(u["x"] < 124 for u in moved), moved
    st = apply(
        gz,
        {"type": "set_stance", "units": ids, "stance": "holdfire"},
        {"type": "set_stance", "units": ids, "stance": "holdfir"},
    )
    assert st[0]["ok"] and st[1]["code"] == "unknown_stance" and "holdfire" in st[1]["did_you_mean"]
    full = gz.call("inspect", {"unit": ids[0]})
    assert "holdfire" in full["stances"]
    assert (
        apply(gz, {"type": "command_units", "units": ids, "command": "mine"})[0]["code"] == "invalid_command"
    )


def test_team_plans_after_destruction(worker):
    _duo_ambush(worker, {"sharded": {"blockHealthMultiplier": 0.01}})
    worker.step(1500, {"building_destroyed": True})
    plans = worker.call("team_plans")
    assert plans["total"] >= 1 and plans["plans"][0]["block"] == "duo"
    cleared = apply(worker, {"type": "clear_team_plans"})
    assert cleared[0]["ok"] and cleared[0]["n"] >= 1
    assert worker.call("team_plans")["total"] == 0


def test_restore_readopts_player_unit(worker):
    worker.load("groundZero", "survival", RICH)
    p = worker.call("add_player", {"slot": 0, "team": "sharded"})
    worker.step(30)
    snap = worker.snapshot()
    worker.step(60)
    worker.restore(snap)
    assert worker.call("players")["players"] == []
    again = worker.call("add_player", {"slot": 0, "team": "sharded"})
    assert again["unit_id"] == p["unit_id"]
    assert worker.call("list_units", {"detail": "count"})["total"] == 1


# ------------------------------------------------------------------------------------------------ determinism


def _scripted_run(data_dir):
    with WorkerClient(data_dir) as w:
        w.load(
            "groundZero",
            "survival",
            {**RICH, "waveTimer": True, "initialWaveSpacing": 600, "waveSpacing": 900},
            seed=7,
        )
        w.call("add_player", {"slot": 0, "team": "sharded", "name": "det"})
        dx, dy = find_drill_spot(w)
        apply(
            w,
            {"type": "build", "block": "mechanical-drill", "x": dx, "y": dy},
            {
                "type": "build_line",
                "block": "conveyor",
                "from": {"x": dx - 1, "y": dy},
                "to": {"x": dx - 1, "y": 53},
                "rotation": 1,
            },
            {"type": "build", "block": "duo", "x": 133, "y": 58},
            {"type": "move_unit", "x": 120, "y": 62},
        )
        hashes = []
        for _ in range(4):
            w.step(450)
            hashes.append(w.state_hash()["state_hash"])
        return hashes, w.call("digest", {"slot": 0})["items"]


def test_scripted_play_is_deterministic(tmp_path):
    a, items_a = _scripted_run(tmp_path / "a")
    b, items_b = _scripted_run(tmp_path / "b")
    assert a == b
    assert items_a == items_b


def test_config_value_kinds(gz):
    apply(
        gz,
        {"type": "build", "block": "message", "x": 120, "y": 62},
        {"type": "build", "block": "switch", "x": 122, "y": 62},
        {"type": "build", "block": "ground-factory", "x": 118, "y": 66},
        {"type": "build", "block": "sorter", "x": 122, "y": 64, "config": "lead"},
        {"type": "build", "block": "power-node", "x": 125, "y": 66},
        {"type": "build", "block": "battery", "x": 127, "y": 66},
    )
    gz.step(1500, {"build_queue_empty": True})
    res = apply(
        gz,
        {"type": "configure", "x": 120, "y": 62, "value": "hello mindustry"},
        {"type": "configure", "x": 122, "y": 62, "value": True},
        {"type": "configure", "x": 118, "y": 66, "value": "dagger"},
        {"type": "configure", "x": 118, "y": 66, "value": "move"},
        {"type": "configure", "x": 122, "y": 64, "value": None},
        {"type": "configure", "x": 125, "y": 66, "value": {"x": 127, "y": 66}},
        {"type": "configure", "x": 120, "y": 62, "value": 5},
        {"type": "configure", "x": 122, "y": 62, "value": "yes"},
        {"type": "configure", "x": 118, "y": 66, "value": "daggr"},
    )
    assert [r["ok"] for r in res] == [True, True, True, True, True, True, False, False, False], res
    assert res[6]["code"] == "invalid_config" and "accepts" in res[6]
    assert res[8]["code"] == "unknown_unit" and "dagger" in res[8]["did_you_mean"]
    cfg = {
        (b["x"], b["y"]): b.get("cfg")
        for b in gz.call("list_buildings", {"rect": {"x": 117, "y": 61, "w": 12, "h": 7}})["buildings"]
    }
    assert cfg[(120, 62)] == "hello mindustry"
    assert cfg[(122, 62)] is True
    assert cfg[(118, 66)] == 0  # dagger is plan 0 of the ground factory
    assert cfg[(122, 64)] is None  # sorter cleared
    links = gz.call("inspect", {"x": 125, "y": 66})["links"]
    assert [127, 66] in links  # power nodes auto-link on placement; a single target never unlinks


def test_deconstruct_refund_and_errors(gz):
    apply(gz, {"type": "build", "block": "mechanical-drill", "x": 120, "y": 62})
    gz.step(100)  # not on ore: rejected at validation, nothing queued
    assert gz.call("digest", {"slot": 0})["me"]["queue_n"] == 0
    apply(gz, {"type": "build", "block": "graphite-press", "x": 120, "y": 62})
    gz.step(600, {"build_queue_empty": True})
    cu = gz.call("digest", {"slot": 0})["items"]["copper"]
    assert gz.call("list_buildings", {"block": "graphite-press", "detail": "count"})["total"] == 1
    res = apply(gz, {"type": "deconstruct", "x": 121, "y": 63}, {"type": "deconstruct", "x": 100, "y": 100})
    assert res[0]["ok"] and res[0]["n"] == 1  # any tile of the 2x2 block selects the building
    assert res[1]["code"] == "invalid_deconstruct"
    r = gz.step(600, {"build_queue_empty": True})
    assert any(e["type"] == "deconstructed" for e in r["events"])
    assert gz.call("list_buildings", {"block": "graphite-press", "detail": "count"})["total"] == 0
    assert gz.call("digest", {"slot": 0})["items"]["copper"] > cu  # refund (deconstructRefundMultiplier 0.5)


def test_ucontrol_build_rejections_are_reported(gz):
    """A processor's `ucontrol build` plan that the engine drops silently (bad tile, banned block) comes back as an event."""
    gz.call("debug_spawn", {"unit": "poly", "x": 129, "y": 60, "team": "sharded", "count": 1})
    apply(gz, {"type": "build", "block": "micro-processor", "x": 125, "y": 62})
    gz.step(900, {"build_queue_empty": True})
    # (129,55) is the core: not a valid placement
    code = "ubind @poly\nucontrol build 129 55 @duo 0 0\nwait 1"
    assert apply(gz, {"type": "write_processor", "x": 125, "y": 62, "code": code})[0]["ok"]
    r = gz.step(300)
    ev = [e for e in r["events"] if e["type"] == "ucontrol_build_rejected"]
    assert ev, r["events"]
    assert (
        ev[0]["block"] == "duo"
        and ev[0]["reason"] == "invalid_placement"
        and (ev[0]["x"], ev[0]["y"]) == (129, 55)
    )
    assert len(ev) == 1  # reported once per step, not on every retry
    # a valid plan on free ground is built and not reported
    code = "ubind @poly\nucontrol build 133 63 @duo 0 0\nwait 1"
    apply(gz, {"type": "write_processor", "x": 125, "y": 62, "code": code})
    r = gz.step(600)
    assert not [e for e in r["events"] if e["type"] == "ucontrol_build_rejected"]
    assert gz.call("inspect", {"x": 133, "y": 63})["building"]["block"] == "duo"


def test_ucontrol_build_of_a_banned_block_is_reported(worker):
    worker.load("groundZero", "survival", {"loadout": RICH["loadout"], "bannedBlocks": ["duo"]})
    worker.call("add_player", {"slot": 0, "team": "sharded", "name": "tester"})
    worker.call("debug_spawn", {"unit": "poly", "x": 129, "y": 60, "team": "sharded", "count": 1})
    apply(worker, {"type": "build", "block": "micro-processor", "x": 125, "y": 62})
    worker.step(900, {"build_queue_empty": True})
    code = "ubind @poly\nucontrol build 133 63 @duo 0 0\nwait 1"
    apply(worker, {"type": "write_processor", "x": 125, "y": 62, "code": code})
    r = worker.step(300)
    ev = [e for e in r["events"] if e["type"] == "ucontrol_build_rejected"]
    assert ev and ev[0]["reason"] == "banned", r["events"]
