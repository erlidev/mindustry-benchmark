"""Pinned engine identity (spec "Version pinning"): what ``server_info`` reports and what a worker must match.

The values mirror AGENTS.md / ``engine/patches/apply.py``; they change only with a benchmark revision, never silently.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

PINNED_ENGINE_VERSION = "160.7"
PINNED_ENGINE_COMMIT = "17012d61d9e4c3cbd9820d87e81c24495486ac53"
PINNED_ARC_HASH = "7445105cd2"
BENCHMARK_REVISION = "mdb-1.0"

_MANIFEST = Path(__file__).resolve().parent.parent / "reference" / "manifest.json"


def pinned_content_hash() -> str | None:
    """The engine content hash the checked-in reference was generated from (``reference/manifest.json``)."""
    try:
        return json.loads(_MANIFEST.read_text()).get("engine_content_hash")
    except (OSError, ValueError):
        return None


def engine_problems(engine: dict[str, Any]) -> list[str]:
    """Why a worker's ``info.engine`` does not match the pin (empty = fine). The worker itself already refuses a
    wrong ``Version.build``; this adds the version string, Arc hash and the game content hash (spec "Fairness":
    "the worker checks its content hash against the pinned value and refuses to run on a mismatch")."""
    out: list[str] = []
    if engine.get("version") != PINNED_ENGINE_VERSION:
        out.append(f"engine version {engine.get('version')!r}, pinned {PINNED_ENGINE_VERSION!r}")
    arc = engine.get("arc_hash")
    if arc is not None and arc != PINNED_ARC_HASH:
        out.append(f"Arc hash {arc!r}, pinned {PINNED_ARC_HASH!r}")
    want = pinned_content_hash()
    if want and engine.get("content_hash") != want:
        out.append(f"content hash {str(engine.get('content_hash'))[:16]}..., pinned {want[:16]}...")
    return out
