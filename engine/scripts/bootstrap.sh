#!/usr/bin/env bash
# One-shot setup: local JDK 17 -> pinned Mindustry clone -> patches + engine build -> worker build -> Python env.
# Safe to re-run; every step is idempotent and incremental. No sudo, nothing installed outside the repo
# (JDK in .tools/, Gradle cache in .tools/gradle-home, engine in third_party/, outputs in engine/dist/).
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT"

echo "== 1/5 JDK 17";            engine/scripts/bootstrap-jdk.sh
source engine/scripts/env.sh
echo "== 2/5 fetch engine";      engine/scripts/fetch-engine.sh
echo "== 3/5 build engine";      engine/scripts/build-engine.sh
echo "== 4/5 build worker";      (cd worker && ./gradlew ${MDB_OFFLINE:+--offline} -q build)
echo "== 5/5 python env";        command -v uv >/dev/null && uv sync -q || echo "uv not found; skipping Python setup"

echo
echo "Bootstrap complete. Try:  uv run pytest"
