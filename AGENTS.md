# AGENTS.md — Mindustry LLM Benchmark (mdb)

An MCP server that lets LLM agents play the real Mindustry **v160.7** engine in reproducible,
turn-based (lockstep) episodes. The full design is in `docs/spec.md` — it is the source of truth.
Read the sections relevant to your task before changing code; cite `path:line` against the
Mindustry v160.7 source (cloned to `third_party/mindustry`) when you rely on engine behaviour.

## Current phase

Building **milestones 1-2** (deterministic worker + single-agent prototype playable over MCP).
Later milestones (refgen/game reference, scenario packs, scoring, reference harness, Inspect runner,
campaign, spectator mirror) come after a review with the owner. Deferred features (fog, Erekir, multi-agent/PvP,
token-clock/real-time, mlog track, closed/open-book, polished UI) must keep their reserved names/toggles but
are not implemented; the worker rejects `fog: true`.

## Layout

| Path | What |
| --- | --- |
| `docs/spec.md` | The specification (do not edit casually; propose changes to the owner) |
| `docs/` | Design notes, worker RPC contract (`docs/worker-rpc.md`), status/findings logs |
| `engine/scripts/` | Bootstrap scripts: local JDK, fetch + patch + build Mindustry v160.7 |
| `engine/patches/` | Determinism/headless patches applied to the engine source, plus the apply tool |
| `worker/` | Java engine worker (one JVM per episode, JSON-RPC over stdio) |
| `mdb/` | Python package: game API service, MCP adapter (`/mcp/v1`), operator CLI `mdb`, scenarios, scoring |
| `harness/` | Reference harness (later milestone) |
| `scenarios/` | Scenario YAML files (`<family>/<name>.yaml`) |
| `tests/` | Python tests (pytest); Java tests live under `worker/` |
| `third_party/` | Gitignored. Mindustry clone at the pinned commit |
| `.tools/` | Gitignored. Local JDK 17 (no system-wide installs) |
| `runs/` | Gitignored. Episode outputs (transcripts, action logs, snapshots) |

## Pinned versions (never change without the owner)

- Mindustry tag `v160.7`, commit `17012d61d9e4c3cbd9820d87e81c24495486ac53`; Arc `archash=7445105cd2`.
- Build with `-Pbuildversion=160.7 -PshowCommitHash`. Java target 17. Gradle wrapper from the tag.
- Benchmark revision `mdb-1.0`.

## Conventions

- **Python**: managed with `uv` (root `pyproject.toml`), Python ≥ 3.11, type hints, `ruff` for lint/format,
  `pytest` for tests. Run with `uv run ...`.
- **Java**: JDK 17 from `.tools/` (source `engine/scripts/env.sh` to set `JAVA_HOME`/`PATH`). Never install
  system packages or use `sudo`.
- **All game rules are enforced in the game API service and the worker**, never in the MCP adapter (a thin
  translation layer) or the harness.
- Tool errors carry stable codes (`not_your_turn`, `invalid_placement`, `insufficient_resources`,
  `out_of_range`, `not_permitted`, `budget_exhausted`, ...). Invalid actions never crash an episode.
- Coordinates are tiles; rotation 0=+x,1=+y,2=−x,3=−y; multi-tile blocks are addressed by origin tile.
- Text authored by map makers/players goes in `untrusted_text` fields, capped at 500 chars.
- Engine patches are kept as reproducible patch files/scripts in `engine/patches/`; never hand-edit
  `third_party/` without capturing the change there. Rebuilding from a clean clone must reproduce the jar.
- Keep commits small and focused; commit with clear messages when a unit of work passes its tests.
  Do not push or add remotes unless the owner asks.

## Status and findings

Record progress, measured numbers, and open problems in `docs/STATUS.md` (append; newest first). If you
find the spec is wrong about engine behaviour, note it there with evidence rather than silently deviating.

## Common commands

(Keep this section updated as tooling lands.)

```bash
source engine/scripts/env.sh          # JDK 17 on PATH
engine/scripts/bootstrap.sh           # JDK + clone + patch + build engine and worker
uv run pytest                         # Python tests
```
