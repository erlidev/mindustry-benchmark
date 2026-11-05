"""Determinism suite (milestone 1 gate). Slow: every test starts several fresh worker JVMs.

Environment knobs (defaults keep a run to a few minutes):
  MDB_DET_RUNS   runs per case (default 3; the milestone gate is 10)
  MDB_DET_TICKS  ticks per run (default 12000; the milestone gate is 36000)
  MDB_DET_CONT   ticks to run after the snapshot in the snapshot tests (default 6000; gate 18000)

Run:  uv run pytest -m slow tests/test_determinism.py
Full gate:  MDB_DET_RUNS=10 MDB_DET_TICKS=36000 MDB_DET_CONT=18000 uv run pytest -m slow tests/test_determinism.py
(the standalone script engine/scripts/determinism_check.py prints a per-case report and takes the same numbers).
"""

from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from mdb.worker_client import worker_built

pytestmark = [
    pytest.mark.slow,
    pytest.mark.worker,
    pytest.mark.skipif(not worker_built(), reason="engine/worker not built (engine/scripts/bootstrap.sh)"),
]

_SCRIPT = Path(__file__).resolve().parents[1] / "engine" / "scripts" / "determinism_check.py"
_spec = importlib.util.spec_from_file_location("determinism_check", _SCRIPT)
assert _spec and _spec.loader
det = importlib.util.module_from_spec(_spec)
sys.modules["determinism_check"] = det
_spec.loader.exec_module(det)

RUNS = int(os.environ.get("MDB_DET_RUNS", "3"))
TICKS = int(os.environ.get("MDB_DET_TICKS", "12000"))
CONT = int(os.environ.get("MDB_DET_CONT", "6000"))


def _args(**kw):
    base = dict(
        runs=RUNS,
        ticks=TICKS,
        interval=600,
        seed=det.DEFAULT_SEED,
        snap_tick=3600,
        cont=CONT,
        parallel=2,
        jvm_extra="",
    )
    base.update(kw)
    return SimpleNamespace(**base)


def _assert_all_identical(results):
    bad = [r for r in results if r["identical"] != r["runs"]]
    assert not bad, "\n".join(
        f"{r['name']}: {r['identical']}/{r['runs']} identical; divergences {r['divergent']}" for r in bad
    )


@pytest.mark.parametrize("case", list(det.CASES))
def test_same_seed_fresh_jvms_match(case):
    """N fresh JVMs with the same seed produce identical per-section hashes at every checkpoint, from load on."""
    s = det.cmd_fresh(_args(), case)
    assert s["first_frame_hashes"] == 1, "first-frame world state differs between JVMs"
    _assert_all_identical([s])


@pytest.mark.parametrize("case", list(det.CASES))
def test_snapshot_restores_match(case):
    """One snapshot restored in N fresh JVMs matches; restoring twice in the originating JVM matches those."""
    _assert_all_identical(det.cmd_snap(_args(), case))


@pytest.mark.parametrize("case", ["construction", "commanded"])
def test_second_load_in_same_jvm_matches_fresh(case):
    """A worker that already ran an episode and loads again behaves like a fresh JVM (resetForNewWorld)."""
    _assert_all_identical([det.cmd_reload(_args(), case)])


def test_hash_codes_do_not_matter():
    """Identity-hash ordering must not leak into state: run the construction case under a different hashCode mode."""
    base = det.run_fresh("construction", det.DEFAULT_SEED, min(TICKS, 6000), 600, "", "hc0")
    other = det.run_fresh(
        "construction",
        det.DEFAULT_SEED,
        min(TICKS, 6000),
        600,
        "-XX:+UnlockExperimentalVMOptions -XX:hashCode=1",
        "hc1",
    )
    assert det.diff_traces(base["trace"], other["trace"]) is None
