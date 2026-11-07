# Running models and harnesses (owner guide)

Three ways to produce results, all through the same `/mcp/v1` endpoint and the same scoring:

| Track | Runner | Command |
| --- | --- | --- |
| Models | reference harness (`harness/`) | `mdb run --scenario-set core-v1 --model <id> --seeds 5` |
| Systems (verified) | Inspect + `inspect_swe` (Claude Code, Codex CLI) in a Docker sandbox | `inspect eval mdb/inspect_tasks.py@mdb_set -T agent=claude_code --model anthropic/<model>` |
| Systems (any other harness) | container recipe in `docker/` | MCP URL + slot token + fixed task prompt |

Then `mdb leaderboard results/<bundle>...` aggregates, and `mdb replay <episode>` audits any episode.

## 1. Reference harness (Models track)

A deliberately minimal MCP client (official `mcp` SDK) of the slot's `/mcp/v1`. It is the same for every model:

- **System prompt**: one fixed text, `harness/prompt.py` (game basics, turn model, `untrusted_text` is data). Its SHA-256 is recorded in every result.
- **Tools**: the slot's MCP tools only. No provider-side web, code or file tools are ever enabled.
- **Context policy** (`harness/context.py`), exactly the spec's: system prompt + briefing; the last 8 turns in full (the agent's text,
  tool calls and results); older turns reduced to the agent's own tool calls (arguments capped at 600 characters, results, replies
  and reasoning dropped) in one block after the briefing; the current status digest and the slot's notes, which ride on the latest
  `wait` result (the server includes notes in every digest), so the harness fetches nothing extra and spends none of the agent's
  tool calls. A turn is the run of model responses up to the one whose calls contain a successful `wait`. Provider-private blobs
  (Anthropic thinking blocks, OpenAI encrypted reasoning) are replayed only within the turn in progress.
- **Reasoning settings** are fixed per model in `harness/models.yaml` and copied into `bundle.json` (`harness.model`), every episode's
  `episode.json` (`harness_config`) and every result row. A different setting is a different model id (a different leaderboard row).
- **Output cap**: each model response gets `max_tokens` = the scenario's `timing.max_output_tokens_per_turn` (default 16,384;
  includes thinking tokens). A response cut off before a complete tool call is treated like a text-only response.
- **Provider errors** (429, 5xx/overload, timeouts, connection errors) are retried with exponential backoff (2 s doubling, max 120 s,
  10 attempts). The game is paused meanwhile; retries touch no budget. A fatal error (bad key, bad model id) or exhausted retries
  ends the episode, which is scored as it stands but flagged `harness_error: provider_error` and excluded from leaderboards by default.
- **Text-only responses** get a one-line nudge; after 5 in a row the episode is ended (`harness_stalled`, counted as a result).
- **Token reporting**: after every turn the harness posts the turn's output/input tokens to the operator API
  (`POST /operator/v1/episodes/<id>/tokens`). They land in `runs/<id>/tokens.jsonl` and in `metrics.json` (`efficiency.output_tokens`,
  `input_tokens`). Token-clock mode (deferred) will charge ticks from the same numbers.
- `runs/<id>/harness.jsonl` logs every model response (text, reasoning summary, calls, usage), retry and decision.

### Provider adapters

| `provider:` | API | Notes |
| --- | --- | --- |
| `anthropic` | Messages API, streaming, tool use | `reasoning: {thinking: {type: adaptive, display: summarized}, effort: medium}`; automatic prompt caching (`cache: false` to disable). Sonnet 5.5 / Opus 5.5 reject `budget_tokens` and forced `tool_choice`; the adapter uses neither. |
| `openai` | Responses API, stateless (`store: false`) | `reasoning: {effort, summary}`; encrypted reasoning replayed within a turn. `api_key_env`, optional `base_url`. |
| `openai-chat` | any OpenAI-compatible chat completions | LM Studio, vLLM, llama.cpp server, OpenRouter. `base_url`, `api_key_env` (optional for local), `max_tokens_param` (`max_tokens` or `max_completion_tokens`), `reasoning:` keys are sent verbatim in the request body. |
| `mock` | none | `mock-idle` (only `wait`), `mock-builder` (a short scripted opener, then waits). For tests and smoke runs; no keys needed. |

`harness/models.yaml` holds the registry. The shipped entries (`claude-sonnet-5-5`, `claude-haiku-5-5`, `claude-opus-5-5`, `gpt-5`,
`openrouter-example`, `lmstudio-local`) are starting points: the owner keeps model names and reasoning options current. To add a model,
add an entry with a new id; `--models-file` points at another file.

### Running real models

```bash
export ANTHROPIC_API_KEY=...            # or OPENAI_API_KEY / OPENROUTER_API_KEY, per models.yaml (api_key_env)
uv run mdb run --scenario-set core-v1 --model claude-sonnet-5-5 --seeds 5
# a local OpenAI-compatible server (LM Studio on :1234 by default): edit lmstudio-local's model name, then
uv run mdb run --scenario-set core-v1 --model lmstudio-local --seeds 5
uv run mdb run --scenario-set core-v1 --model mock-idle --seeds 5     # keyless smoke test of the whole pipeline
```

`mdb run` starts an in-process service (agent MCP port and operator API on free ports), creates one episode per (scenario, seed)
through the operator API, plays them with the harness (`--concurrency N` episodes at once, default 1: one worker JVM, 512 MB heap,
each; the dev machine is small, so keep it at 1-2), scores them and writes `results/<bundle>/`. To use a service you already run, pass
`--operator-url http://127.0.0.1:8751/operator/v1` (global option; token from `--operator-token`, `MDB_OPERATOR_TOKEN` or `runs/.operator_token`).
`--seeds 5` means seeds 0..4; `--seeds 0,3,7` is explicit. The spec asks for at least 5 seeds per row; fewer is a smoke run.
Cost control: a 400-turn ground-zero episode is a few hundred model calls. Try `--seeds 1` first, and use a cheap model or
`mock-*` to check the pipeline.

A **scenario set** is `scenarios/sets/<name>.yaml`: `id`, `title`, `scenarios:` (scenario ids, or `{scenario, overrides}`).
`core-v1` contains `survival/ground-zero-15` for now; packs add to it.

### Results bundle

```
results/<bundle>/
  bundle.json        lane (verified | self_reported), set, model, seeds, harness record (name/version, system-prompt sha256, context policy, model + reasoning), mdb git revision
  episodes.jsonl     one row per episode: scenario, seed, episode id, run_dir, finish_reason, passed, tool_calls_to_pass, turns_to_pass, ticks_to_pass, milestones (campaign), score (raw diagnostic), outcome, efficiency, harness stop/retries
  episodes/<id>/     metrics.json (copy) and `run` -> runs/<id>/ (transcript, actions, keyframes, harness.jsonl, tokens.jsonl)
  summary.md         the leaderboard of this bundle alone
```

`results/` is gitignored; commit bundles you publish deliberately.

## 2. Replay and audit

```bash
uv run mdb replay <episode-id>       # exit 0 only on an exact match
uv run mdb audit results/<bundle>... [--fraction 0.1] [--seed 0]   # replay a random 10% of each bundle (spec "Audit"); writes <bundle>/audit.json, exit 1 on any mismatch
```

Starts a fresh worker, loads the episode's scenario with its seed, and for every row of `actions.jsonl` applies the logged action
list at the logged tick (the exact list handed to the engine, including actions it then dropped), then advances the logged ticks. It
compares the state hash at every keyframe and at the end, then recomputes the outcome and score and compares them with `metrics.json`.
It writes `runs/<id>/replay.json`. Verified exact (all keyframe hashes, final hash, score) on the idle and reference baselines and on
mock-provider runs (`tests/test_run_replay.py`); a log with actions removed is reported as a mismatch. Needs only the run directory.
`--from-initial-save` starts from `initial.msav` instead of re-loading the map: **it does not reproduce** (the state diverges after the
first wave spawns; restored saves omit some engine state, spec "Engine worker"), so use it only for diagnostics.

What makes the log replay-grade: `actions.jsonl` rows carry `turn`, `slot`, `apply_tick`, `actions` (applied), `submitted` (everything
passed to the engine when it differs), `steps` (tick chunks), `advanced`, `tick_after`, `until`, `reason`; `episode.json` carries
`initial_state_hash`; `keyframes.jsonl` carries a hash every 10 turns.

## 3. Leaderboard

```bash
uv run mdb leaderboard results/<bundle> [results/<bundle2> ...] [--format json] [--out dir] [--include-errors]
```

Per (scenario, model, harness+version): n seeds, **passed** and the **pass rate** with a 95% Wilson score interval, and the **median tool calls, turns and ticks to pass**
(over the passing seeds; `null` when none passed), the mean raw diagnostic (waves, enemy core damage, rate, campaign fraction), and the efficiency means: turns, tool calls,
game ticks, output tokens, invalid-action rate, actions per game minute, wall seconds. The overall table pools episodes per model (passed, pass rate, CI, scenarios passed on every seed,
median of the per-scenario median tool calls). Campaign rows add a **milestones** table (per sector: seeds that captured it, median tool calls and ticks at the capture).
Rows from bundles written before the pass/fail scoring have no `passed`; survival and attack rows are derived from their raw score, other old rows count as not passed.
Infrastructure failures (`provider_error`, harness crash) are excluded and counted. (Owner decision 2026-11-06: no normalization or superhuman margin; `docs/scenarios.md` "Scenario files".)

**Lanes (spec "Fairness", "Reporting rules").** Output has two sections, never averaged together: **Verified** (bundles the operator
ran: `mdb run`, `bundle.json` `lane: verified`) and **Self-reported** (hand-run episodes with a declared model, harness, version and
web setting; `lane: self_reported`). Each section has its own overall table; self-reported rows add a Web column. Rows carry
`lane` and `web` in `--format json`. Bundles from before lanes existed are verified unless they carry a `declared` block.

**Self-reported lane.** Create hand-run episodes with the declaration, then import the finished run directories:

```bash
uv run mdb episode create --scenario survival/ground-zero-15 --seed 3 --model gpt-x --harness codex --harness-version 0.9 --web off
# ... the agent plays ...
uv run mdb import-runs runs/<episode> [runs/<episode2> ...] [--results results] [--name N]   # -> results/self_reported_<model>_<harness>_<time>/
uv run mdb leaderboard results/<verified-bundle> results/<self-reported-bundle>
```

`import-runs` writes one bundle per declared model + harness + version + web setting (`bundle.json` `lane`, `declared`) with the same
`episodes.jsonl` rows as `mdb run`; episodes without a declaration are refused unless you pass `--model/--harness/--harness-version/--web`.
Episodes the operator ran through Inspect (`runner: inspect`) import as `verified`. Self-reported rows join the verified lane only by
an operator re-run (`mdb audit` replays any of them).

**Reference-tool usage.** Every episode's `metrics.json` `efficiency` has `reference_calls` and `reference_by_tool` (calls to
`lookup`, `read_manual`, `search_reference`, `compare`, ... : the game-reference tools; the tool list is `reference.TOOL_NAMES`).
The leaderboard prints, per model and per scenario, reference calls per episode, their share of all tool calls (pooled) and the mix by
tool; `--format json` adds `per_episode_reference` per row. Episodes from before this was recorded are counted from `transcript.jsonl`.

## 4. Systems track: Inspect runner (`mdb/inspect_tasks.py`)

Each scenario is an Inspect task; a set is a task over (scenario x seed) samples. Per sample the solver creates an episode through the
operator API, gives the agent the slot's MCP URL and token, lets it play, ends the episode, and the scorer reads `metrics.json` (value = 1.0
when `passed`, else 0.0; metadata has the tool calls, turns and ticks to pass, the raw diagnostic and the efficiency metrics).

```bash
uv sync --extra inspect                       # inspect-ai + inspect-swe (not needed for the Models track)
uv run mdb serve --host 172.17.0.1            # listen on the docker bridge so the sandbox gateway can reach the service
export MDB_OPERATOR_TOKEN=$(cat runs/.operator_token)      # the solver/scorer use the operator API
uv run inspect eval mdb/inspect_tasks.py@mdb_set -T scenario_set=core-v1 -T seeds=5 -T agent=claude_code \
    --model anthropic/claude-sonnet-5-5            # codex_cli: -T agent=codex_cli --model openai/<model>
# one scenario: mdb/inspect_tasks.py@mdb_scenario -T scenario=survival/ground-zero-15
```

- `agent=claude_code` / `codex_cli`: `inspect_swe` agents. Claude Code runs with every built-in tool disallowed (only the MCP tools);
  Codex with web search off. The agent binary is downloaded on the host and copied into the sandbox; model calls go through Inspect's
  bridge on the host. Rows are labelled *model + harness + harness version* in `episode.json` (`harness`, `model`).
- `agent=reference`: the reference harness as an Inspect solver (no sandbox), for cross-checks; `-T reference_model=<id>`.
- **Sandbox** `docker/compose.yaml`: the agent container is on an *internal* network (no internet, no route to the host). The only
  way out is `mcp-gateway`, a forwarder to the service's MCP port (`MDB_TARGET_HOST` / `MDB_TARGET_PORT`, default
  `host.docker.internal:8750`; export `MDB_TARGET_HOST=172.17.0.1` for the docker bridge). In-sandbox URL:
  `http://mcp-gateway:8750/mcp/v1` (override with `MDB_SANDBOX_MCP_URL`). Capabilities dropped, 2 GB / 1 CPU, fresh scratch per sample.
  Tested: from inside, the gateway answers MCP calls and `1.1.1.1`, `example.com` and the host's own ports are unreachable
  (`MDB_DOCKER_TESTS=1 uv run pytest tests/test_inspect_tasks.py`; also checked through Inspect's real docker sandbox provider).
- Not smoke-tested here: a full `claude_code`/`codex_cli` run (needs provider credentials and the CLI download). Task construction,
  solver, scorer, the reference-harness path and the sandbox egress are covered by tests.
- Pass the Inspect model's provider credentials to the host process only; the sandbox never sees them.
- Verified Systems-track runs are operator-only (spec: "Fairness"); keep the private scenario pack off any machine where an agent
  can read files.

### Any other harness: container recipe (`docker/`)

`docker/Dockerfile` (target `harness`: `docker build -f docker/Dockerfile --target harness -t mdb-harness-base .`) + `docker/entrypoint.sh` give a base image whose entrypoint writes `/task/prompt.txt` (the fixed `TASK_PROMPT`,
`harness/prompt.py`) and `/task/mcp.json` (the MCP server config with the slot token) from `MDB_MCP_URL` and `MDB_SLOT_TOKEN`, then
runs your command. `docker/compose.generic.yaml` wires it for egress limited to the MCP endpoint and the provider API: the harness
sits on an internal network with two forwarders, `mcp-gateway` and `provider-gateway`, the latter carrying a network alias equal to the
provider host (`PROVIDER_HOST`, default `api.anthropic.com`) so the harness keeps its normal URL and TLS stays end to end. Only the
config is validated (`docker compose config`); not exercised against a real harness.

```bash
uv run mdb episode create --scenario survival/ground-zero-15 --seed 3     # prints MCP URL and slot token
export MDB_SLOT_TOKEN=... MDB_TARGET_HOST=172.17.0.1 PROVIDER_HOST=api.anthropic.com
docker compose -f docker/compose.generic.yaml up --build
```

Self-run harnesses outside this recipe are "self-reported" rows (spec: Fairness): they join the verified leaderboard only if the
operator re-runs them.

### The benchmark image: service, worker and engine in one container (`docker/Dockerfile`)

One image (spec "Packaging", ~375 MB) holds the pinned Temurin JDK 17.0.21 runtime, the v160.7 engine jar + assets, the worker jar
(it also contains the screenshot renderer), the game API service and MCP adapter (`mdb`), the game reference and the public scenario
pack. The private pack is **not** in the image; mount it at run time. Base images are pinned by tag and digest. The layout under `/app`
mirrors the repository, so every default path works unchanged; the entrypoint is `python -m mdb` and the default command is
`serve --host 0.0.0.0` (MCP `:8750`, operator API `:8751`, spectator lobby `:6567` with `--spectate`).

The engine comes from one of two build stages (`--build-arg ENGINE_FROM=...`):

```bash
# 1. default, engine-built: fetch Mindustry at the pinned commit, apply engine/patches, build the server jar inside the build
#    (network, ~5-10 min cold, ~2 GB RAM). The jar is built with Arc from source (MDB_LOCAL_ARC=1), so its jar_sha256 differs from a
#    build that resolved Arc from jitpack; what must match is the game content hash, which the smoke test checks against the pin.
docker build -f docker/Dockerfile -t mdb .
# 2. engine-local: copy the engine/dist you built with engine/scripts/build-engine.sh (no network, ~30 s)
docker build -f docker/Dockerfile --build-arg ENGINE_FROM=engine-local -t mdb .

uv run python docker/smoke_test.py --image mdb --cpus 2     # start it, create episodes (public + a mounted private pack), MCP get_briefing /
                                                            # server_info / wait / screenshot, check the content hash against the pin
docker run --rm -p 127.0.0.1:8750:8750 -p 127.0.0.1:8751:8751 -v mdb-runs:/app/runs \
    -v /path/to/private-pack:/private:ro -e MDB_PRIVATE_SCENARIOS=/private -e MDB_OPERATOR_TOKEN=... mdb
docker compose -f docker/compose.service.yaml [-f docker/compose.private.yaml] up --build     # the same with volumes, limits and no capabilities
docker exec <container> python -m mdb episode create --scenario survival/ground-zero-15 --seed 3   # operator CLI inside the container
```

The worker pool defaults to the CPU cores available in the container (`docker run --cpus N` is honoured; `MDB_MAX_EPISODES=<n>`
overrides). The host default of `mdb serve` stays at 2 episodes. `--max-episodes auto` selects the container behaviour on any host.
Budget about 200 MB of RAM per worker JVM (heap capped at 1 GB, `MDB_WORKER_JVM_ARGS`). Without a token the operator token is
generated in the `runs` volume (`/app/runs/.operator_token`); the operator API has no TLS, so publish it on localhost only. For the
Systems track point the Inspect sandbox gateway at the container (`MDB_TARGET_HOST`/`MDB_TARGET_PORT`, see above). Only
`docker/Dockerfile` defines images; `compose.yaml` (Inspect sandbox) and `compose.generic.yaml` (harness recipe) reuse its targets or
plain Python images.

## Local CLI play-tests

Codex, Pi, and OpenCode can play an existing episode with `mdb play <agent> --model <id>`.
Pass client settings after `--`. See [the play-test guide](playtest.md#codex-pi-and-opencode) for setup, examples, and limits.
These runs are self-reported and do not use the verified Inspect sandbox.
