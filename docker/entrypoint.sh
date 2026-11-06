#!/bin/sh
# Writes the harness inputs, then runs the container command (your harness) unchanged.
#   /task/prompt.txt  fixed task prompt (identical for every system)
#   /task/mcp.json    {"mcpServers": {"mindustry": {"type": "http", "url": ..., "headers": {"Authorization": "Bearer ..."}}}}
set -eu
: "${MDB_MCP_URL:?set MDB_MCP_URL}"
: "${MDB_SLOT_TOKEN:?set MDB_SLOT_TOKEN}"
python3 - <<'PY'
import json, os, runpy
ns = runpy.run_path("/opt/mdb/prompt.py")
open("/task/prompt.txt", "w").write(ns["TASK_PROMPT"])
cfg = {"mcpServers": {"mindustry": {"type": "http", "url": os.environ["MDB_MCP_URL"],
       "headers": {"Authorization": "Bearer " + os.environ["MDB_SLOT_TOKEN"]}}}}
open("/task/mcp.json", "w").write(json.dumps(cfg, indent=1))
PY
exec "$@"
