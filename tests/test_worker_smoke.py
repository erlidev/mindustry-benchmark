"""Boot a real worker JVM and exercise the core RPC methods (skipped when the engine is not built)."""

from __future__ import annotations

import pytest

from mdb.worker_client import WorkerClient, WorkerError, worker_built

pytestmark = [
    pytest.mark.worker,
    pytest.mark.skipif(not worker_built(), reason="engine/worker not built; run engine/scripts/bootstrap.sh"),
]


@pytest.fixture(scope="module")
def worker(tmp_path_factory):
    with WorkerClient(tmp_path_factory.mktemp("episode")) as w:
        yield w


def test_info_pins_build_160(worker):
    info = worker.info()
    assert info["engine"]["build"] == 160
    assert info["engine"]["version"] == "160.7"
    assert len(info["engine"]["content_hash"]) == 64
    assert info["engine"]["benchmark_revision"] == "mdb-1.0"


def test_no_game_error(worker):
    # Runs before any 'load' in file order; module-scoped worker is reused, so guard on state.
    if worker.info()["worker"]["has_game"]:
        pytest.skip("game already loaded")
    with pytest.raises(WorkerError) as e:
        worker.observe()
    assert e.value.name == "no_game"


def test_fog_rejected(worker):
    with pytest.raises(WorkerError) as e:
        worker.load("groundZero", "survival", {"fog": True})
    assert e.value.name == "fog_unsupported"


def test_unknown_map_and_method(worker):
    with pytest.raises(WorkerError) as e:
        worker.load("noSuchMap")
    assert e.value.name == "map_not_found"
    with pytest.raises(WorkerError) as e:
        worker.call("nope")
    assert e.value.name == "method_not_found"


def test_step_snapshot_restore(worker):
    loaded = worker.load("groundZero", "survival")
    assert loaded["map"] == "Ground Zero"
    assert loaded["tick"] == 0
    h0 = worker.observe()["state_hash"]

    r = worker.step(600)
    assert r["ticks"] == 600 and r["tick"] == 600 and r["reason"] == "max_ticks"
    obs = worker.observe()
    assert obs["tick"] == 600
    assert obs["cores"] and obs["cores"][0]["team"] == "sharded"
    assert obs["state_hash"] != h0  # time moved

    # The game does not advance between calls (no free-running loop).
    assert worker.observe()["state_hash"] == obs["state_hash"]

    snap = worker.snapshot()
    assert snap["size"] == len(snap["save"]) > 1000
    worker.step(120)
    assert worker.observe()["tick"] == 720
    restored = worker.restore(snap)
    assert restored["tick"] == 600
    assert worker.observe()["tick"] == 600
    assert worker.step(1)["tick"] == 601


def test_step_until_tick(worker):
    worker.load("groundZero", "survival")
    r = worker.step(1000, until={"tick_at_least": 50})
    assert r["ticks"] == 50 and r["reason"] == "tick_at_least"


def test_same_seed_fresh_jvms_match(tmp_path):
    """First-frame and idle-stepping hashes agree across separate JVMs (map load must seed Mathf.rand)."""
    hashes = []
    for i in range(2):
        with WorkerClient(tmp_path / f"ep{i}") as w:
            w.load("groundZero", "survival", seed=7)
            h0 = w.state_hash()["state_hash"]
            w.step(600)
            hashes.append((h0, w.state_hash()["state_hash"]))
    assert hashes[0] == hashes[1]


def test_game_over_stops_step(worker):
    worker.load("fortress", "survival")
    r = worker.step(60_000)
    assert r["reason"] == "game_over" and r["ticks"] < 60_000
    assert worker.observe()["game_over"] is True
    assert worker.step(10)["ticks"] == 0
