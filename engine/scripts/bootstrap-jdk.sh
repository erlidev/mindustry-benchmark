#!/usr/bin/env bash
# Download Temurin JDK 17 (latest 17.x, linux x64) into .tools/jdk-17, verifying sha256.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DEST="$ROOT/.tools/jdk-17"
if [ -x "$DEST/bin/javac" ] && [ -z "${FORCE:-}" ]; then
  echo "JDK already present: $("$DEST/bin/java" -version 2>&1 | head -1)"; exit 0
fi
mkdir -p "$ROOT/.tools"
TMP="$(mktemp -d "$ROOT/.tools/jdk-dl.XXXXXX")"
trap 'rm -rf "$TMP"' EXIT
META="$(curl -fsSL "https://api.adoptium.net/v3/assets/latest/17/hotspot?architecture=x64&image_type=jdk&os=linux&vendor=eclipse")"
read -r URL SHA NAME < <(python3 -I -c '
import json,sys
a=json.load(sys.stdin)[0]; p=a["binary"]["package"]
print(p["link"], p["checksum"], a["release_name"])' <<<"$META")
echo "Downloading $NAME"
curl -fsSL "$URL" -o "$TMP/jdk.tar.gz"
echo "$SHA  $TMP/jdk.tar.gz" | sha256sum -c -
mkdir "$TMP/x"
tar -xzf "$TMP/jdk.tar.gz" -C "$TMP/x"
rm -rf "$DEST"
mv "$TMP/x"/jdk-* "$DEST"
echo "$NAME" > "$DEST/.mdb-release"
"$DEST/bin/java" -version
