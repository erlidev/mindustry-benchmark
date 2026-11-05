"""Per-episode output files under ``runs/<episode>/`` (spec: "Outputs per episode")."""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any


class RunLog:
    """Append-only JSONL writers plus small JSON/binary files for one episode."""

    def __init__(self, run_dir: Path):
        self.dir = run_dir
        self.dir.mkdir(parents=True, exist_ok=True)
        (self.dir / "keyframes").mkdir(exist_ok=True)
        self._lock = threading.Lock()
        self._files: dict[str, Any] = {}

    def append(self, name: str, obj: dict[str, Any]) -> None:
        line = json.dumps(obj, separators=(",", ":"), default=str)
        with self._lock:
            f = self._files.get(name)
            if f is None:
                f = self._files[name] = open(self.dir / name, "a", encoding="utf-8")  # noqa: SIM115
            f.write(line + "\n")
            f.flush()

    def write_json(self, name: str, obj: dict[str, Any]) -> None:
        tmp = self.dir / (name + ".tmp")
        tmp.write_text(json.dumps(obj, indent=1, default=str))
        tmp.replace(self.dir / name)

    def write_bytes(self, name: str, data: bytes) -> None:
        (self.dir / name).write_bytes(data)

    def close(self) -> None:
        with self._lock:
            for f in self._files.values():
                f.close()
            self._files.clear()
