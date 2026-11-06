"""Client for the Java engine worker (JSON-RPC 2.0 over stdio, one JVM per episode).

The worker protocol is documented in ``docs/worker-rpc.md``. This module spawns the JVM, sends newline-delimited
JSON-RPC requests, enforces per-call timeouts, forwards the worker's stderr log to :mod:`logging`, and maps JSON-RPC
errors to :class:`WorkerError`.
"""

from __future__ import annotations

import base64
import collections
import io
import json
import logging
import os
import queue
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

log = logging.getLogger("mdb.worker")
worker_log = logging.getLogger("mdb.worker.stderr")

REPO_ROOT = Path(__file__).resolve().parent.parent
ENGINE_DIST = REPO_ROOT / "engine" / "dist"
# MDB_WORKER_JAR: run against another worker jar (for example one built from a git worktree while this tree is mid-edit); documented in AGENTS.md.
WORKER_JAR = Path(
    os.environ.get("MDB_WORKER_JAR") or REPO_ROOT / "worker" / "build" / "libs" / "mdb-worker.jar"
)
ENGINE_JAR = ENGINE_DIST / "mindustry-server.jar"
ENGINE_ASSETS = ENGINE_DIST / "assets"
LOCAL_JDK = REPO_ROOT / ".tools" / "jdk-17"

DEFAULT_JVM_ARGS = ("-XX:+UseSerialGC", "-Xmx1024m", "-Xss4m")


class WorkerError(Exception):
    """The worker answered a request with a JSON-RPC error."""

    def __init__(self, code: int, name: str, message: str, method: str = ""):
        super().__init__(f"{method}: {name}: {message}" if method else f"{name}: {message}")
        self.code = code
        self.name = name  # stable string code, e.g. "no_game", "fog_unsupported"
        self.message = message
        self.method = method


class WorkerTimeout(Exception):
    """A call did not complete within its timeout; the worker is killed because its state is unknown."""


class WorkerCrashed(Exception):
    """The worker process exited (or closed stdout) unexpectedly."""


def worker_built() -> bool:
    """True if the engine jar, worker jar and assets exist."""
    return (
        ENGINE_JAR.is_file()
        and WORKER_JAR.is_file()
        and (ENGINE_ASSETS / "sprites" / "block_colors.png").is_file()
    )


def find_java() -> str:
    """Prefer the project-local JDK 17, then JAVA_HOME, then ``java`` on PATH."""
    local = LOCAL_JDK / "bin" / "java"
    if local.is_file():
        return str(local)
    home = os.environ.get("JAVA_HOME")
    if home and (Path(home) / "bin" / "java").is_file():
        return str(Path(home) / "bin" / "java")
    found = shutil.which("java")
    if not found:
        raise FileNotFoundError("no java found; run engine/scripts/bootstrap-jdk.sh")
    return found


class WorkerClient:
    """One engine worker process. Use as a context manager; calls are serialized (not thread-safe to interleave)."""

    def __init__(
        self,
        data_dir: str | Path,
        *,
        java: str | None = None,
        jvm_args: tuple[str, ...] | None = None,
        log_level: str = "info",
        default_timeout: float = 120.0,
        startup_timeout: float = 60.0,
        campaign: bool = False,
        render: bool = False,
    ):
        self.data_dir = Path(data_dir).resolve()
        self.java = java or find_java()
        extra = os.environ.get("MDB_WORKER_JVM_ARGS")
        self.jvm_args = (
            tuple(extra.split()) if extra else (jvm_args if jvm_args is not None else DEFAULT_JVM_ARGS)
        )
        self.log_level = log_level
        self.render = (
            render  # screenshot worker: answers the `render` RPC (mdb.worker.render, docs/worker-rpc.md)
        )
        self.campaign = campaign  # keep settings.bin + saves/ in the data dir (mdb.campaign)
        self.default_timeout = default_timeout
        self.startup_timeout = startup_timeout
        self.proc: subprocess.Popen[bytes] | None = None
        self.stderr_tail: collections.deque[str] = collections.deque(maxlen=200)
        self._responses: queue.Queue[dict[str, Any] | None] = queue.Queue()
        self._next_id = 1
        self._threads: list[threading.Thread] = []
        self.boot_seconds: float | None = None

    # -- lifecycle -----------------------------------------------------------------------------

    def command(self) -> list[str]:
        classpath = os.pathsep.join([str(WORKER_JAR), str(ENGINE_JAR), str(ENGINE_ASSETS)])
        return [
            self.java,
            *self.jvm_args,
            "-cp",
            classpath,
            "mdb.worker.Main",
            "--data-dir",
            str(self.data_dir),
            "--log-level",
            self.log_level,
            *(["--campaign"] if self.campaign else []),
            *(["--render"] if self.render else []),
        ]

    def start(self) -> dict[str, Any]:
        """Spawn the JVM and wait until it answers ``ping``. Returns the ``info`` result."""
        if not worker_built():
            raise FileNotFoundError("worker not built; run engine/scripts/bootstrap.sh")
        self.data_dir.mkdir(parents=True, exist_ok=True)
        t0 = time.monotonic()
        self.proc = subprocess.Popen(
            self.command(),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            bufsize=0,
        )
        for target in (self._read_stdout, self._read_stderr):
            t = threading.Thread(target=target, daemon=True)
            t.start()
            self._threads.append(t)
        self.call("ping", timeout=self.startup_timeout)
        self.boot_seconds = time.monotonic() - t0
        return self.info()

    def close(self, timeout: float = 10.0) -> None:
        proc = self.proc
        if proc is None:
            return
        if proc.poll() is None:
            try:
                self.call("shutdown", timeout=timeout)
            except Exception:  # noqa: BLE001 - best effort, we kill below
                pass
            try:
                proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
        self.proc = None

    def kill(self) -> None:
        if self.proc is not None and self.proc.poll() is None:
            self.proc.kill()
            self.proc.wait()

    def __enter__(self) -> WorkerClient:
        self.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    @property
    def pid(self) -> int | None:
        return self.proc.pid if self.proc else None

    def rss_mb(self) -> float | None:
        """Resident set size of the worker JVM in MB (Linux only)."""
        if not self.proc:
            return None
        try:
            for line in Path(f"/proc/{self.proc.pid}/status").read_text().splitlines():
                if line.startswith("VmRSS:"):
                    return int(line.split()[1]) / 1024.0
        except OSError:
            return None
        return None

    # -- transport -----------------------------------------------------------------------------

    def _read_stdout(self) -> None:
        assert self.proc and self.proc.stdout
        # the pipe is unbuffered (bufsize=0): readline on it reads one byte per syscall, which made a 650 KB screenshot reply take 300 ms
        reader = io.BufferedReader(self.proc.stdout, 1 << 20)  # type: ignore[arg-type]
        for raw in iter(reader.readline, b""):
            line = raw.decode("utf-8", "replace").strip()
            if not line:
                continue
            try:
                self._responses.put(json.loads(line))
            except json.JSONDecodeError:
                log.warning("non-JSON line on worker stdout: %r", line[:200])
        self._responses.put(None)  # EOF sentinel

    def _read_stderr(self) -> None:
        assert self.proc and self.proc.stderr
        for raw in iter(self.proc.stderr.readline, b""):
            line = raw.decode("utf-8", "replace").rstrip()
            self.stderr_tail.append(line)
            worker_log.debug("%s", line)

    def call(self, method: str, params: dict[str, Any] | None = None, *, timeout: float | None = None) -> Any:
        """Send one request and return its ``result``. Raises WorkerError / WorkerTimeout / WorkerCrashed."""
        if not self.proc or self.proc.poll() is not None:
            raise WorkerCrashed(f"worker not running; stderr tail:\n{self.stderr_text()}")
        assert self.proc.stdin
        req_id = self._next_id
        self._next_id += 1
        req: dict[str, Any] = {"jsonrpc": "2.0", "id": req_id, "method": method}
        if params:
            req["params"] = params
        try:
            self.proc.stdin.write((json.dumps(req, separators=(",", ":")) + "\n").encode())
            self.proc.stdin.flush()
        except (BrokenPipeError, OSError) as e:
            raise WorkerCrashed(f"worker pipe closed; stderr tail:\n{self.stderr_text()}") from e

        deadline = time.monotonic() + (self.default_timeout if timeout is None else timeout)
        while True:
            remaining = deadline - time.monotonic()
            try:
                msg = self._responses.get(timeout=max(remaining, 0.001))
            except queue.Empty:
                self.kill()
                raise WorkerTimeout(f"{method} timed out; worker killed") from None
            if msg is None:
                rc = self.proc.poll()
                raise WorkerCrashed(
                    f"worker exited (rc={rc}) during {method}; stderr tail:\n{self.stderr_text()}"
                )
            if msg.get("id") != req_id:
                log.warning("ignoring response with unexpected id %r", msg.get("id"))
                continue
            if "error" in msg:
                err = msg["error"]
                name = (err.get("data") or {}).get("code", "error")
                raise WorkerError(err.get("code", 0), name, err.get("message", ""), method)
            return msg.get("result")

    def stderr_text(self, lines: int = 40) -> str:
        return "\n".join(list(self.stderr_tail)[-lines:])

    # -- typed convenience wrappers ------------------------------------------------------------

    def info(self) -> dict[str, Any]:
        return self.call("info")

    def load(
        self,
        map: str,  # noqa: A002
        mode: str = "survival",
        rules: dict[str, Any] | None = None,
        seed: int = 0,
        team_rules: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"map": map, "mode": mode, "seed": seed}
        if rules:
            params["rules"] = rules
        if team_rules:
            params["team_rules"] = team_rules
        return self.call("load", params)

    def step(
        self, max_ticks: int, until: dict[str, Any] | None = None, *, timeout: float | None = None
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"max_ticks": max_ticks}
        if until:
            params["until"] = until
        return self.call("step", params, timeout=timeout)

    def observe(self) -> dict[str, Any]:
        return self.call("observe")

    def state_hash(self) -> dict[str, Any]:
        return self.call("state_hash")

    def snapshot(self) -> dict[str, Any]:
        """Returns ``{"save": bytes, "extras": dict, "size": int, "tick": int, "save_ms": float}``."""
        r = self.call("snapshot")
        return {**r, "save": base64.b64decode(r.pop("data"))}

    def restore(self, snapshot: dict[str, Any]) -> dict[str, Any]:
        params: dict[str, Any] = {"data": base64.b64encode(snapshot["save"]).decode()}
        if snapshot.get("extras"):
            params["extras"] = snapshot["extras"]
        return self.call("restore", params)
