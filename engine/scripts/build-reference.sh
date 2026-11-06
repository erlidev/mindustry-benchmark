#!/usr/bin/env bash
# Regenerate reference/ from the pinned engine: content records, tech tree, hints, mlog registry, coverage report, then the
# measurement checks (refgen --verify, within 2%), then the manifest (hashes over everything including the hand-written
# manual in reference/manual/). Usage: engine/scripts/build-reference.sh [--no-verify]
# --verify-only  runs just the measurements against the existing reference/content.jsonl.
# --check        regenerates into a temp dir and fails if the checked-in records/tech tree/hints/mlog differ (nothing is written
#                to reference/); bootstrap.sh runs it, so a fresh clone proves that refgen reproduces the checked-in reference.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
source "$ROOT/engine/scripts/env.sh"
CP="$ROOT/worker/build/libs/mdb-worker.jar:$ROOT/engine/dist/mindustry-server.jar:$ROOT/engine/dist/assets"
(cd "$ROOT/worker" && ./gradlew --offline --max-workers=2 build -q)
DATA="$(mktemp -d)"
trap 'rm -rf "$DATA"' EXIT
JAVA="java -XX:+UseSerialGC -Xmx512m -cp $CP mdb.worker.refgen.RefGen --out $ROOT/reference --data-dir $DATA"
if [ "${1:-}" = "--check" ]; then
  OUT="$DATA/out"
  java -XX:+UseSerialGC -Xmx512m -cp "$CP" mdb.worker.refgen.RefGen --out "$OUT" --data-dir "$DATA/d"
  status=0
  for f in content.jsonl techtree.json hints.json mlog.json coverage.json; do
    if cmp -s "$OUT/$f" "$ROOT/reference/$f"; then echo "reference/$f: identical"; else echo "reference/$f: DIFFERS from a fresh refgen run" >&2; status=1; fi
  done
  # refgen.json embeds jar hashes that differ per build; the game content hash must still agree
  python3 - "$OUT/refgen.json" "$ROOT/reference/refgen.json" <<'PY' || status=1
import json, sys
a, b = (json.load(open(p))["engine_content_hash"] for p in sys.argv[1:])
print("engine content hash:", "identical" if a == b else f"DIFFERS ({a[:12]} vs {b[:12]})")
sys.exit(0 if a == b else 1)
PY
  exit $status
fi
case "${1:-}" in
  --verify-only) $JAVA --verify ;;
  --no-verify) $JAVA ;;
  *) $JAVA; $JAVA --verify ;;
esac
(cd "$ROOT" && uv run python -m mdb.refbuild)
