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
| `worker/` | Java engine worker (one JVM per episode, JSON-RPC over stdio); `mdb.worker.refgen` is the reference generator |
| `reference/` | Checked-in game reference: generated records, tech tree, mlog registry, hand-written `manual/*.md`, `manifest.json` |
| `mdb/` | Python package: game API service, MCP adapter (`/mcp/v1`), operator CLI `mdb`, scenarios, scoring |
| `harness/` | Reference harness: fixed prompt, context policy, provider adapters, `models.yaml` (docs/harness.md) |
| `docker/` | Inspect sandbox (egress-limited) and generic harness container recipe |
| `scenarios/` | Public development pack (`pack: dev`): `<family>/<name>.yaml`, `maps/*.msav` (generated), `sets/`, `baselines.json` (generated). The private pack is mounted via `MDB_PRIVATE_SCENARIOS`, never committed (`docs/scenarios.md`) |
| `tests/` | Python tests (pytest); Java tests live under `worker/` |
| `third_party/` | Gitignored. Mindustry clone at the pinned commit |
| `.tools/` | Gitignored. Local JDK 17 (no system-wide installs) |
| `runs/` | Gitignored. Episode outputs (transcripts, action logs, snapshots) |
| `results/` | Gitignored. Results bundles written by `mdb run` |

## Pinned versions (never change without the owner)

- Mindustry tag `v160.7`, commit `17012d61d9e4c3cbd9820d87e81c24495486ac53`; Arc `archash=7445105cd2`.
- Build with `-Pbuildversion=160.7 -PshowCommitHash`. Java target 17. Gradle wrapper from the tag.
- Benchmark revision `mdb-1.0`.

## MCP design principle: agent-friendly (owner requirement)

The MCP surface must be easy for agents to use, easy to understand, and light on context:
- Few, well-named tools with short, precise descriptions and small, obvious parameter schemas; sensible defaults.
- Compact outputs: no nulls/empty fields, no redundant nesting, short keys that stay readable, aggregate
  instead of listing (e.g. counts by type, ranges/runs of tiles), paginate with `cursor`, and offer
  `detail`/`fields` options instead of dumping everything.
- The text rendering of every result is a terse, human-readable summary (not a JSON dump); `structuredContent`
  carries the full data.
- Errors say what was wrong and how to fix it (valid values, nearest valid position, `did_you_mean`).
- Status digests report changes and alerts since the last turn rather than repeating unchanged state.
- Measure: keep a token-size check in tests for typical results (e.g. digest well under ~1k tokens).

## Human parity (owner requirement)

Agents should be able to do what a human player normally can, at the cost a human pays. When the paused,
turn-based setup removes a real-time limit (attention, travel time, cooldowns), restore the equivalent limit in
game time rather than banning the action. Use scenario toggles only where parity can't be reproduced.

## Host limits

The dev machine has ~6 GB free RAM and agents may run concurrently. Cap worker heaps (`-Xmx512m`), run at
most 2 worker JVMs at once in tests, limit Gradle (`org.gradle.jvmargs=-Xmx1g`, `--max-workers=2`, stop
daemons when done), and never leave JVMs or daemons running.

## Gameplay play-tests

Default play-test agent: **Codex with GPT-6 Luna at high effort** — weaker than Sonnet, so it shows more clearly
whether a change (screenshots, digest hints, briefings) actually helps a model:
`uv run mdb play codex --model gpt-6-luna -- -c 'model_reasoning_effort="high"' --json` (see docs/playtest.md).
When a Claude play-test is needed, use Sonnet 5.5 at medium effort with `--autocompact 400000`; never Opus unless
the owner asks. Compare before/after on the same scenario and seed where possible.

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

```bash
engine/scripts/bootstrap.sh                 # everything below, end to end (idempotent; ~5 min cold, ~10 s warm)
engine/scripts/bootstrap-jdk.sh             # Temurin JDK 17 -> .tools/jdk-17 (checksum verified)
source engine/scripts/env.sh                # JDK 17 + GRADLE_USER_HOME=.tools/gradle-home on PATH
engine/scripts/fetch-engine.sh              # clone Mindustry (pinned commit) -> third_party/mindustry, Arc -> third_party/arc
python3 engine/patches/apply.py             # reset engine tree to pinned commit + apply engine/patches/*.patch
python3 engine/patches/apply.py capture 0010-name   # save uncommitted edits in the engine tree as a patch
engine/scripts/build-engine.sh              # patches + server jar + assets -> engine/dist/ (MDB_OFFLINE=1, MDB_LOCAL_ARC=1)
(cd worker && ./gradlew --offline build)    # worker jar -> worker/build/libs/mdb-worker.jar
uv sync                                     # Python env
uv run pytest                               # Python tests (worker smoke tests skip if the engine is not built)
uv run ruff check . && uv run ruff format . # lint / format
uv run engine/scripts/measure_worker.py [map]   # boot / load / ticks-per-sec / RSS / snapshot numbers
uv run engine/scripts/determinism_check.py all --runs 10   # determinism gate (fresh JVMs, snapshots, reload); `pytest -m slow tests/test_determinism.py`
uv run mdb serve                            # game API service: agent MCP endpoint :8750/mcp/v1 + operator API :8751
uv run mdb serve --mcp-protocol latest      # opt in to newer MCP revisions; default pins MCP 2025-06-18 for every client (docs/STATUS.md)
uv run mdb serve --episode survival/ground-zero-15 --seed 3   # service + one episode, prints token and `claude mcp add` command
uv run mdb episode create --scenario survival/ground-zero-15 --seed 3   # on a running service: slot token, MCP URL, claude command
uv run mdb episode list | status <id> | abort <id> | export <id>
uv run mdb baseline idle|reference --scenario <id> --seeds 0,1,2   # scripted bots through the real MCP endpoint (docs/playtest.md)
uv run mdb baseline generate --set core-v1 --seeds 0,1,2   # idle + reference over a set -> <root>/baselines.json (never hand-typed; docs/scenarios.md)
uv run mdb mapgen [--only lab-graphite]     # regenerate scenarios/maps/*.msav with the Java MapGen
MDB_PRIVATE_SCENARIOS=/path/to/private-pack uv run mdb run --scenario-set <private set> ...   # private pack: same layout as scenarios/, never committed
engine/scripts/build-reference.sh [--no-verify|--verify-only]   # regenerate reference/ from the engine, run the 2% measurement checks, rewrite manifest.json
uv run pytest tests/test_reference.py       # reference coverage, manual citations, result-size ceilings, name resolution
uv run pytest tests/test_service_unit.py tests/test_mcp_integration.py tests/test_context_size.py tests/test_baselines.py   # service tests
uv run mdb run --scenario-set core-v1 --model mock-idle --seeds 2   # reference harness over a scenario set -> results/<bundle>/ (real models: docs/harness.md)
uv run mdb replay <episode>                 # re-simulate from actions.jsonl in a fresh worker; exit 0 only on an exact hash + score match
uv run mdb spectate                         # spectator lobby on :6567 (docs/spectating.md); watch live/finished episodes with the official v160.7 client
uv run pytest tests/test_spectate.py        # mirror, lobby and headless-client integration tests (~1 min)
uv run mdb leaderboard results/<bundle>...  # means, 95% bootstrap CIs, superhuman margin, efficiency (markdown; --format json)
uv sync --extra inspect && uv run inspect eval mdb/inspect_tasks.py@mdb_set -T agent=claude_code --model anthropic/<model>   # Systems track in Docker (docs/harness.md)
uv run pytest tests/test_harness.py tests/test_provider_http.py tests/test_leaderboard.py tests/test_inspect_tasks.py tests/test_run_replay.py   # harness/run/replay tests (last needs the worker; MDB_DOCKER_TESTS=1 adds the sandbox smoke test)
```

Worker protocol, process model and error codes: `docs/worker-rpc.md`. Python client: `mdb/worker_client.py`.
Scenario packs, scoring metrics, baselines, private pack: `docs/scenarios.md`. How to play-test an episode from Claude Code: `docs/playtest.md`. Running models, harnesses, replays, leaderboards: `docs/harness.md`. Run logs: `runs/<episode>/` (transcript, actions, metrics, snapshots).
