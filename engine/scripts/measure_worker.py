#!/usr/bin/env python3
"""Measure worker boot, map load, stepping throughput, RSS and snapshot cost. Run: uv run engine/scripts/measure_worker.py"""

from __future__ import annotations

import statistics
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from mdb.worker_client import WorkerClient  # noqa: E402

MAP = sys.argv[1] if len(sys.argv) > 1 else "groundZero"
RUNS = 3


def main() -> None:
    boots, loads, tps, rss, sizes, saves, restores = [], [], [], [], [], [], []
    for _ in range(RUNS):
        with WorkerClient(tempfile.mkdtemp(prefix="mdb-measure-")) as w:
            boots.append(w.boot_seconds)
            t = time.monotonic()
            w.load(MAP, "survival")
            loads.append(time.monotonic() - t)
            w.step(300)  # warm-up (JIT)
            n = 6000
            t = time.monotonic()
            w.step(n)
            dt = time.monotonic() - t
            tps.append(n / dt)
            rss.append(w.rss_mb())
            snap = w.snapshot()
            sizes.append(snap["size"])
            saves.append(snap["save_ms"])
            r = w.restore(snap)
            restores.append(r["load_ms"])
    f = lambda xs: f"{statistics.mean(xs):.1f} (min {min(xs):.1f}, max {max(xs):.1f})"  # noqa: E731
    print(f"map: {MAP}, {RUNS} runs")
    print(f"boot to ready (spawn JVM + engine init + info): {f(boots)} s")
    print(f"load map RPC (wall, incl. IPC): {f([x * 1000 for x in loads])} ms")
    print(
        f"steady-state ticks/sec (6000 ticks, idle map): {f(tps)}  -> {statistics.mean(tps) / 60:.0f}x real time"
    )
    print(f"worker RSS after stepping: {f(rss)} MB")
    print(f"snapshot size: {f(sizes)} bytes; save {f(saves)} ms; restore {f(restores)} ms")


if __name__ == "__main__":
    main()
