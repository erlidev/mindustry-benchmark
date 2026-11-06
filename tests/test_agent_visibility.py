"""What a stuck or lost agent can see (map objectives, enemy route, income/issues) and the human-parity cost of hand transfers.

Real worker, no model: tool calls go straight to ``Episode.call_tool``.
"""

from __future__ import annotations

import pytest
from mcp_helpers import needs_worker, service  # noqa: F401

pytestmark = needs_worker


@pytest.fixture
def play(service):  # noqa: F811
    eps = []

    def start(scenario="survival/ground-zero-15", seed=1):
        ep = service.manager.create(scenario, seed)
        eps.append(ep)
        slot = ep.slots[0]

        def call(name, **args):
            return ep.call_tool(slot, name, args)

        call("get_briefing")
        return ep, call

    yield start
    for e in eps:
        e.abort()


def test_briefing_has_map_objectives_route_and_hand_rule(play):
    ep, _ = play()
    r = ep.call_tool(ep.slots[0], "get_briefing", {})
    d = r.data
    # map-author text arrives as untrusted_text, capped, with marker positions
    objs = d["map_objectives"]
    assert objs and all(len(o["untrusted_text"]) <= 500 for o in objs)
    assert any(m.get("untrusted_text") and "x" in m for o in objs for m in o.get("markers", []))
    assert "map objective" in r.text and "[untrusted map text]" in r.text
    # where enemies come from: spawn, ground route with waypoints and walking time, air entry
    m = d["map"]
    route = m["ground"][0]
    assert route["from"] == [135, 230] and route["tiles"] > 100 and len(route["path"]) >= 3
    assert route["path"][-1] == [129, 55] and route["eta_s"]["dagger"] > 10
    assert m["air"][0]["eta_s"]["flare"] > 0 and m["drop_zone_radius"] > 0
    assert "ground route from" in r.text and "air units enter" in r.text
    # the hand-carry rule is stated plainly
    assert "deposit cooldown" in d["hand_transfers"]


def test_get_map_info_overview_shows_spawn_core_and_route(play):
    _, call = play()
    r = call("get_map_info")
    ov = r.data["overview"]
    rows = "\n".join(ov["rows"])
    assert "S" in rows and "C" in rows and "+" in rows and "#" in rows
    assert ov["cell"] >= 1 and len(ov["rows"][0]) <= 60
    assert "overview" in r.text and "enemy ground route" in r.text
    assert "overview" not in call("get_map_info", overview=False).data


def test_status_names_what_is_wrong_and_income(play):
    ep, call = play()
    ores = call("find_ores", item="copper", near=[129, 55], limit=1).data["clusters"][0]
    x, y = ores["x"], ores["y"]
    # a duo that nobody feeds, and a drill that delivers nowhere
    call(
        "build",
        plans=[
            {"block": "duo", "x": 125, "y": 60, "rotation": 1},
            {"block": "mechanical-drill", "x": x, "y": y},
        ],
    )
    w = call("wait", max_ticks=600)
    assert w.data["turn"] >= 2
    st = call("get_status").data
    assert st["issues"]["turrets_no_ammo"]["n"] == 1
    assert not st.get("income")
    # long enough for the drill's buffer to fill
    for _ in range(8):
        w = call("wait", max_ticks=600)
    iss = call("get_status").data.get("issues", {})
    assert iss.get("drills_blocked", {}).get("n", 0) >= 1, iss
    assert "drill(s) full" in call("get_status").text
    # a conveyor into the core makes it income
    assert (
        129 <= x <= 131 and y < 53
    )  # the belt runs up the column left of the drill into the core's bottom row
    r = call("build_line", block="conveyor", **{"from": [x - 1, y], "to": [x - 1, 53]})
    assert not r.is_error
    for _ in range(6):
        w = call("wait", max_ticks=600)
    st = call("get_status").data
    assert st["income"]["copper"] > 0, st
    assert "drills_blocked" not in st.get("issues", {})


def test_hand_feeding_costs_game_time(play):
    """Take then give in one turn; the wait stretches to cover the turret's 2 s deposit cooldown between deposits."""
    ep, call = play()
    call(
        "build",
        plans=[
            {"block": "duo", "x": 126, "y": 58, "rotation": 1},
            {"block": "duo", "x": 132, "y": 58, "rotation": 1},
        ],
    )
    call("wait", max_ticks=600, until={"build_queue_empty": True})
    for _ in range(3):
        call("wait", max_ticks=120)
    call("transfer_items", x=129, y=55, mode="take", item="copper", amount=12)
    call("transfer_items", x=126, y=58, mode="give")
    call("transfer_items", x=129, y=55, mode="take", item="copper", amount=12)
    r = call("transfer_items", x=132, y=58, mode="give")
    assert not r.is_error and "will deposit" in r.text
    w = call("wait", max_ticks=30)
    assert w.data["advanced"] >= 120, w.data  # second deposit waited out the cooldown
    assert any(e["type"] == "transfers" and e["give"]["copper"] >= 20 for e in w.data["events"]), w.data[
        "events"
    ]
    assert "hand transfers" in w.text
    assert "kept going" in w.data["note"]
    assert "turrets_no_ammo" not in call("get_status").data.get("issues", {})
    # one stack of one item: lead cannot join copper
    call("transfer_items", x=129, y=55, mode="take", item="copper", amount=5)
    bad = call("transfer_items", x=129, y=55, mode="take", item="lead", amount=5)
    assert bad.is_error and bad.data["error"]["code"] == "unit_full"
    # the stretched wait is logged as steps, so the episode replays exactly
    call("transfer_items", x=126, y=58, mode="give")
    call("wait", max_ticks=30)
    ep.abort("test_done")
    from mdb.replay import replay_episode

    rep = replay_episode(ep.run_dir)
    assert rep["match"], rep["failed"]


def test_wait_with_a_true_condition_still_advances(play):
    ep, call = play()
    w = call("wait", max_ticks=1, until={"item_at_least": {"item": "copper", "amount": 1}})
    assert w.data["advanced"] >= 30


def test_labs_forbid_hand_deposits_into_machines(play):
    ep, call = play("lab/graphite-chain", seed=0)
    core = ep.map_info["cores"][0]
    call("build", block="graphite-press", x=core["x"] + 4, y=core["y"])
    call("wait", max_ticks=600, until={"build_queue_empty": True})
    call("wait", max_ticks=300)
    call("transfer_items", x=core["x"], y=core["y"], mode="take", item="copper", amount=10)
    bad = call("transfer_items", x=core["x"] + 4, y=core["y"], mode="give")
    assert bad.is_error and bad.data["error"]["code"] == "invalid_transfer"
    assert "onlyDepositCore" in bad.data["error"]["msg"]
