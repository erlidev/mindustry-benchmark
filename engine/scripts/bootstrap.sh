#!/usr/bin/env bash
# One-shot setup: local JDK 17 -> pinned Mindustry clone -> patches + engine build -> worker build -> Python env.
# Safe to re-run; every step is idempotent and incremental. No sudo, nothing installed outside the repo
# (JDK in .tools/, Gradle cache in .tools/gradle-home, engine in third_party/, outputs in engine/dist/).
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT"

echo "== 1/7 JDK 17";            engine/scripts/bootstrap-jdk.sh
source engine/scripts/env.sh
echo "== 2/7 fetch engine";      engine/scripts/fetch-engine.sh
echo "== 3/7 build engine";      engine/scripts/build-engine.sh
echo "== 4/7 build worker";      (cd worker && ./gradlew ${MDB_OFFLINE:+--offline} -q build)
echo "== 5/7 python env";        command -v uv >/dev/null && uv sync -q || echo "uv not found; skipping Python setup"
echo "== 6/7 reference check";    engine/scripts/build-reference.sh --check
echo "== 7/7 default test suite"; if command -v uv >/dev/null; then uv run pytest -q; else echo "uv not found; skipping tests"; fi

echo
echo "Bootstrap complete (slow suites: uv run pytest -m slow tests/test_determinism.py, tests/test_spectate.py; see AGENTS.md)."
