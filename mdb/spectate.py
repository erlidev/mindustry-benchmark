"""Live spectating (spec "Live spectating"): launchers for the lobby server and the mirror worker, plus small helpers for tests.

``mdb spectate`` runs the **lobby** (one Java process, ``mdb.worker.spectate.SpectateMain lobby``): it answers LAN discovery so it
shows up in the official client's Join list, offers a menu of the episodes under ``runs/`` and, when a spectator picks one, starts
that episode's **mirror** (another JVM, ``... mirror``) and redirects the client to it. Everything the mirror needs comes from the
files of the run directory, which the live service keeps appending to: no connection to the live worker, no slow-down of it.
See docs/spectating.md.
"""

from __future__ import annotations

import json
import os
import queue
import shlex
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

from .worker_client import ENGINE_ASSETS, ENGINE_JAR, WORKER_JAR, find_java, worker_built

MAIN = "mdb.worker.spectate.SpectateMain"
CLIENT_MAIN = "mdb.worker.spectate.client.SpectateClient"
DEFAULT_LOBBY_PORT = 6567


def classpath() -> str:
    return os.pathsep.join([str(WORKER_JAR), str(ENGINE_JAR), str(ENGINE_ASSETS)])


def java_command(main: str, args: list[str], *, xmx: str = "512m", debug: bool = False) -> list[str]:
    cmd = [find_java(), "-XX:+UseSerialGC", f"-Xmx{xmx}", "-Xss4m"]
    if debug:
        cmd.append("-Dmdb.spectate.debug=true")
    return [*cmd, "-cp", classpath(), main, *args]


def lobby_command(
    runs: Path,
    *,
    port: int,
    public_host: str | None,
    mirror_speed: float,
    idle_exit: float,
    mirror_xmx: str,
    lobby_xmx: str = "384m",
    seek_budget: float = 6.0,
    debug: bool = False,
) -> list[str]:
    args = [
        "lobby",
        "--runs-dir",
        str(runs),
        "--data-dir",
        str(runs / ".spectate"),
        "--port",
        str(port),
        "--mirror-speed",
        str(mirror_speed),
        "--idle-exit",
        str(idle_exit),
        "--mirror-xmx",
        mirror_xmx,
        "--seek-budget",
        str(seek_budget),
    ]
    if public_host:
        args += ["--public-host", public_host]
    return java_command(MAIN, args, xmx=lobby_xmx, debug=debug)


def start_lobby(args: Any, runs: Path, *, public_host: str | None = None) -> subprocess.Popen[bytes]:
    """Starts the lobby JVM for ``runs`` (shared by ``mdb spectate`` and ``mdb serve --spectate``)."""
    if not worker_built():
        sys.exit("the engine/worker is not built; run engine/scripts/bootstrap.sh")
    runs.mkdir(parents=True, exist_ok=True)
    cmd = lobby_command(
        runs,
        port=args.lobby_port,
        public_host=public_host,
        mirror_speed=args.mirror_speed,
        idle_exit=args.idle_exit,
        mirror_xmx=args.mirror_xmx,
        seek_budget=args.seek_budget,
        debug=args.debug,
    )
    print(
        f"spectator lobby on port {args.lobby_port} (watching {runs}); in the Mindustry v160.7 client: Play > Join Game"
    )
    print("  stop with Ctrl-C; mirrors stop themselves when their last spectator leaves")
    if args.debug:
        print("  " + " ".join(shlex.quote(c) for c in cmd))
    return subprocess.Popen(cmd)


def stop_lobby(proc: subprocess.Popen[bytes]) -> int:
    if proc.poll() is None:
        proc.send_signal(signal.SIGINT)
    try:
        return proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        proc.kill()
        return proc.wait()


def cmd_spectate(args: Any) -> int:
    runs = Path(args.runs).resolve()
    proc = start_lobby(args, runs, public_host=args.public_host)
    try:
        return proc.wait()
    except KeyboardInterrupt:
        return stop_lobby(proc)


# ------------------------------------------------------------------------------------------------ helpers for tests and tools


class MirrorProcess:
    """A mirror JVM driven over stdin (``--watch-stdin``): the interface the lobby uses, exposed for tests and measurements."""

    def __init__(
        self,
        run_dir: Path,
        data_dir: Path,
        port: int,
        *,
        speed: str = "1",
        start_paused: bool = False,
        idle_exit: float = 30,
        exit_at_end: bool = False,
        status_file: Path | None = None,
        lobby: str | None = None,
        start: str | None = None,
        seek_budget: float | None = None,
        xmx: str = "512m",
        log: Path | None = None,
    ):
        self.status_file = status_file or data_dir / "status.json"
        data_dir.mkdir(parents=True, exist_ok=True)
        args = [
            "mirror",
            "--run-dir",
            str(run_dir),
            "--data-dir",
            str(data_dir / "data"),
            "--port",
            str(port),
            "--speed",
            speed,
            "--idle-exit",
            str(idle_exit),
            "--status-file",
            str(self.status_file),
            "--watch-stdin",
        ]
        if start_paused:
            args.append("--start-paused")
        if exit_at_end:
            args.append("--exit-at-end")
        if lobby:
            args += ["--lobby", lobby]
        if start:
            args += ["--start", start]
        if seek_budget is not None:
            args += ["--seek-budget", str(seek_budget)]
        self.port = port
        self.events: queue.Queue[dict[str, Any]] = queue.Queue()
        self.log_path = log or data_dir / "mirror.log"
        self._log = open(self.log_path, "w")  # noqa: SIM115
        self.proc = subprocess.Popen(
            java_command(MAIN, args, xmx=xmx),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=self._log,
            text=True,
        )
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        assert self.proc.stdout is not None
        for line in self.proc.stdout:
            try:
                self.events.put(json.loads(line))
            except ValueError:
                pass
        self.events.put({"event": "eof"})

    def wait_event(self, name: str, timeout: float = 60) -> dict[str, Any]:
        end = time.time() + timeout
        while time.time() < end:
            try:
                e = self.events.get(timeout=0.5)
            except queue.Empty:
                continue
            if e.get("event") == name:
                return e
            if e.get("event") in ("error", "eof"):
                raise RuntimeError(f"mirror died ({e}); see {self.log_path}")
        raise TimeoutError(f"no '{name}' event from the mirror within {timeout} s; see {self.log_path}")

    def send(self, **cmd: Any) -> None:
        assert self.proc.stdin is not None
        self.proc.stdin.write(json.dumps(cmd) + "\n")
        self.proc.stdin.flush()

    def status(self) -> dict[str, Any]:
        for _ in range(5):
            try:
                return json.loads(self.status_file.read_text())
            except (OSError, ValueError):
                time.sleep(0.05)
        return {}

    def wait_status(self, pred: Any, timeout: float = 60, what: str = "condition") -> dict[str, Any]:
        end = time.time() + timeout
        s: dict[str, Any] = {}
        while time.time() < end:
            s = self.status()
            if s and pred(s):
                return s
            if self.proc.poll() is not None:
                break
            time.sleep(0.1)
        raise TimeoutError(
            f"mirror never reached {what}: last status { {k: v for k, v in s.items() if k not in ('checks', 'joins')} }"
        )

    def stop(self) -> None:
        if self.proc.poll() is None:
            try:
                self.send(cmd="quit")
                self.proc.wait(timeout=10)
            except (OSError, subprocess.TimeoutExpired):
                self.proc.kill()
        self._log.close()

    def __enter__(self) -> MirrorProcess:
        return self

    def __exit__(self, *exc: Any) -> None:
        self.stop()


def run_client(
    *args: str, timeout: float = 120, xmx: str = "512m", log: Path | None = None
) -> dict[str, Any]:
    """Run the headless test client (a real v160.7 NetClient with a stubbed UI) and return its observations."""
    cmd = java_command(CLIENT_MAIN, list(args), xmx=xmx)
    with open(log, "w") if log else open(os.devnull, "w") as err:  # noqa: SIM115
        r = subprocess.run(
            cmd, capture_output=False, stdout=subprocess.PIPE, stderr=err, text=True, timeout=timeout
        )
    out = r.stdout.strip().splitlines()
    if not out:
        raise RuntimeError(f"test client produced no output (exit {r.returncode}); see {log}")
    d = json.loads(out[-1])
    d["exit_code"] = r.returncode
    return d
