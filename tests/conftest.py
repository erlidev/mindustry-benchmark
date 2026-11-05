"""Shared test setup: keep worker JVMs small (the dev machine is memory constrained; see AGENTS.md "Host limits")."""

from __future__ import annotations

import os

os.environ.setdefault("MDB_WORKER_JVM_ARGS", "-XX:+UseSerialGC -Xmx512m -Xss4m -Dmdb.debug.rpc=true")
