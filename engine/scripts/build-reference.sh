#!/usr/bin/env bash
# Regenerate reference/ from the pinned engine: content records, tech tree, hints, mlog registry, coverage report, then
# the manifest (hashes over everything including the hand-written manual). Usage: engine/scripts/build-reference.sh [--verify]
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
source "$ROOT/engine/scripts/env.sh"
CP="$ROOT/worker/build/libs/mdb-worker.jar:$ROOT/engine/dist/mindustry-server.jar:$ROOT/engine/dist/assets"
if [ ! -f "$ROOT/worker/build/libs/mdb-worker.jar" ]; then
  (cd "$ROOT/worker" && ./gradlew --offline --max-workers=2 build -q)
fi
DATA="$(mktemp -d)"
trap 'rm -rf "$DATA"' EXIT
if [ "${1:-}" = "--verify" ]; then
  shift
  java -XX:+UseSerialGC -Xmx512m -cp "$CP" mdb.worker.refgen.RefGen --verify --out "$ROOT/reference" --data-dir "$DATA" "$@"
else
  java -XX:+UseSerialGC -Xmx512m -cp "$CP" mdb.worker.refgen.RefGen --out "$ROOT/reference" --data-dir "$DATA"
  (cd "$ROOT" && uv run python -m mdb.refbuild)
fi
