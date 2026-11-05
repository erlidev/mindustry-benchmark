#!/usr/bin/env bash
# Clone Anuken/Mindustry into third_party/mindustry at the pinned commit (v160.7).
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
COMMIT=17012d61d9e4c3cbd9820d87e81c24495486ac53
ARCHASH=7445105cd2
DIR="$ROOT/third_party/mindustry"
mkdir -p "$ROOT/third_party"
if [ ! -d "$DIR/.git" ]; then
  git clone -q --filter=blob:none https://github.com/Anuken/Mindustry.git "$DIR"
fi
cd "$DIR"
if ! git cat-file -e "$COMMIT^{commit}" 2>/dev/null; then
  git fetch origin tag v160.7 --no-tags || git fetch origin
fi
git checkout -q --detach "$COMMIT"
HEAD="$(git rev-parse HEAD)"
[ "$HEAD" = "$COMMIT" ] || { echo "commit mismatch: $HEAD != $COMMIT" >&2; exit 1; }
GOT="$(grep -E '^archash=' gradle.properties | cut -d= -f2)"
[ "$GOT" = "$ARCHASH" ] || { echo "archash mismatch: $GOT != $ARCHASH" >&2; exit 1; }
echo "Mindustry at $HEAD (archash=$GOT)"

# Arc source (read-only reference, and the optional local-Arc build via MDB_LOCAL_ARC=1).
ARC_DIR="$ROOT/third_party/arc"
if [ ! -d "$ARC_DIR/.git" ]; then
  git clone -q --filter=blob:none https://github.com/Anuken/Arc.git "$ARC_DIR"
fi
git -C "$ARC_DIR" checkout -q --detach "$ARCHASH"
echo "Arc at $(git -C "$ARC_DIR" rev-parse HEAD)"
