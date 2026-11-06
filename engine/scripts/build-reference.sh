#!/usr/bin/env bash
# Regenerate reference/ from the pinned engine: content records, tech tree, hints, mlog registry, coverage report, then the
# measurement checks (refgen --verify, within 2%), then the manifest (hashes over everything including the hand-written
# manual in reference/manual/). Usage: engine/scripts/build-reference.sh [--no-verify]
# --verify-only  runs just the measurements against the existing reference/content.jsonl.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
source "$ROOT/engine/scripts/env.sh"
CP="$ROOT/worker/build/libs/mdb-worker.jar:$ROOT/engine/dist/mindustry-server.jar:$ROOT/engine/dist/assets"
(cd "$ROOT/worker" && ./gradlew --offline --max-workers=2 build -q)
DATA="$(mktemp -d)"
trap 'rm -rf "$DATA"' EXIT
JAVA="java -XX:+UseSerialGC -Xmx512m -cp $CP mdb.worker.refgen.RefGen --out $ROOT/reference --data-dir $DATA"
case "${1:-}" in
  --verify-only) $JAVA --verify ;;
  --no-verify) $JAVA ;;
  *) $JAVA; $JAVA --verify ;;
esac
(cd "$ROOT" && uv run python -m mdb.refbuild)
