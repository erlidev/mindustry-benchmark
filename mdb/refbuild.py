"""Writes ``reference/manifest.json`` after ``refgen`` (``engine/scripts/build-reference.sh``).

The reference hash covers every file an agent can read through the knowledge tools: the generated records, tech tree,
hints and mlog registry plus the hand-written manual. ``verify.json`` (measurement evidence) is summarised, not hashed.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

REFERENCE_VERSION = "mdb-ref-1.0"
HASHED = ("content.jsonl", "techtree.json", "hints.json", "mlog.json")


def sha256_files(root: Path, names: list[str]) -> str:
    h = hashlib.sha256()
    for n in names:
        h.update(n.encode() + b"\0")
        h.update((root / n).read_bytes())
        h.update(b"\0")
    return h.hexdigest()


def manifest(root: Path) -> dict[str, Any]:
    manual = sorted(f"manual/{p.name}" for p in (root / "manual").glob("*.md"))
    meta = json.loads((root / "refgen.json").read_text())
    cov = json.loads((root / "coverage.json").read_text())
    out: dict[str, Any] = {
        "reference_version": REFERENCE_VERSION,
        "engine_version": meta.get("engine_version"),
        "engine_commit": meta.get("engine_info_engine_commit"),
        "engine_content_hash": meta.get("engine_content_hash"),
        "content_sha256": sha256_files(root, ["content.jsonl"]),
        "manual_sha256": sha256_files(root, manual),
        "reference_hash": sha256_files(root, [*HASHED, *manual]),
        "files": [*HASHED, *manual],
        "records": cov["records"],
        "counts": cov["counts"],
        "stat_gaps": len(cov["stat_gaps"]),
    }
    v = root / "verify.json"
    if v.exists():
        rows = json.loads(v.read_text())
        out["verify"] = {
            "cases": len(rows),
            "passed": sum(1 for r in rows if r["pass"] and not r.get("documented_discrepancy")),
            "documented_discrepancies": sum(1 for r in rows if r.get("documented_discrepancy")),
            "failed": sum(1 for r in rows if not r["pass"]),
        }
    return out


def main() -> None:
    root = Path(__file__).resolve().parent.parent / "reference"
    m = manifest(root)
    (root / "manifest.json").write_text(json.dumps(m, indent=1) + "\n")
    print(f"reference {m['reference_version']} hash {m['reference_hash'][:16]}: {m['records']} records")


if __name__ == "__main__":
    main()
