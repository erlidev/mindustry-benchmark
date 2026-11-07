# Play-testing an episode with CLI agents

This is how the owner plays (or lets an agent play) a Mindustry benchmark episode over MCP. Everything runs on one machine;
each episode is one worker JVM (about 200 MB resident, `-Xmx512m`). Two episodes at a time is the default cap.

## 1. Start the service and create an episode

```bash
cd mindustry-benchmark
uv sync                                   # first time only
engine/scripts/bootstrap.sh               # first time only: JDK, engine, worker jar

# terminal 1: the service (agent MCP endpoint :8750, operator API :8751)
uv run mdb serve

# terminal 2: create an episode; prints the slot token, MCP URL and a ready-to-paste Claude Code command
uv run mdb episode create --scenario survival/ground-zero-15 --seed 3
```

One-liner for a single episode (service and episode in one process, Ctrl-C ends both):

```bash
uv run mdb serve --episode survival/ground-zero-15 --seed 3
```

`mdb episode create` prints, for example:

```
slot 0 (sharded, commander)
  MCP URL     http://127.0.0.1:8750/mcp/v1
  slot token  s2lmtf6Av9CF5ohdICEAnphvuQupIMjm
  Claude Code:
    claude mcp add --transport http mindustry http://127.0.0.1:8750/mcp/v1 --header "Authorization: Bearer s2lmtf6Av9C..."
  stdio shim:  mdb mcp-stdio --url http://127.0.0.1:8750/mcp/v1 --token s2lmtf6Av9C...
```

The slot token is the only credential an agent gets. The operator API (`/operator/v1`, other port) needs the operator token,
printed as a file path by `mdb serve` (`runs/.operator_token`, or set `MDB_OPERATOR_TOKEN`). Never give it to an agent.

## 2. Connect Claude Code

Paste the printed `claude mcp add ...` command (use `-s project` or `-s user` to choose the scope), then start `claude` in any
directory and prompt it, for example:

> You are the player in a Mindustry benchmark. Use only the `mindustry` MCP tools. Start with `get_briefing` and `api_manual`.
> Survive 15 waves on Ground Zero. The game is paused while you think and only advances inside `wait`.

For a non-interactive run (what the baselines/Inspect runner will do later). Play-test defaults (AGENTS.md): Sonnet 5.5, medium
effort, 400k auto-compact window; never Opus unless the owner asks. `--tools ""` removes every built-in tool, so the agent can only
use the MCP server:

```bash
claude -p "<prompt as above>" --mcp-config mcp.json --strict-mcp-config --tools "" --allowedTools "mcp__mindustry" \
  --model claude-sonnet-5-5 --effort medium --autocompact 400000 --max-turns 200 \
  --output-format stream-json --verbose --no-session-persistence > playtest.jsonl
# mcp.json: {"mcpServers": {"mindustry": {"type": "http", "url": "http://127.0.0.1:8750/mcp/v1",
#            "headers": {"Authorization": "Bearer <slot token>"}}}}
```

(`--autocompact <auto|tokens>` accepts 100k-1M; `--effort` and `--model` flag syntax verified against `claude --help`, Claude Code 2.1.317.)
The MCP connection is standardized: by default the endpoint speaks exactly MCP 2025-06-18 (stateless Streamable HTTP) to every client, whatever
newer revision it asks for (STATUS.md, "MCP protocol standardized"); a client that only speaks 2025-03-26 or older gets a clear error. Claude Code
negotiates it automatically (it first probes for 2026-07-28, is told "supported: 2025-06-18", and falls back). To experiment with newer revisions
(2026-07-28 stateless, cache hints) start the service with `uv run mdb serve --mcp-protocol latest` (or `MDB_MCP_PROTOCOL=latest`); such runs are not
comparable across harnesses. The negotiated revision is in `server_info`, `runs/<episode>/episode.json` and `metrics.json` (`mcp_protocol`).

For clients that only speak stdio: `mdb mcp-stdio --url <MCP URL> --token <slot token>` forwards JSON-RPC lines to the HTTP endpoint unchanged, so it sees the same protocol behaviour as an HTTP client.

A dropped connection can reconnect with the same token and resume (the endpoint is stateless; all state is keyed by the token).
When an episode is over the token still answers `episode_status`, `get_briefing` and `notes_read`; every other tool returns
`episode_finished`.

## Codex, Pi, and OpenCode

Use `mdb play` to connect a local CLI agent to an existing episode. Install the client and sign in to its model provider first.
For Pi, use a version with native MCP support (`pi mcp --help` must work). Older versions need an upgrade.

```bash
# Use the slot token printed by episode create. Do not use the operator token.
export MDB_SLOT_TOKEN='<slot token>'
uv run mdb play codex --model '<model-id>' -- -c 'model_reasoning_effort="medium"' --json
uv run mdb play pi --model '<provider/model-id>' -- --thinking medium --mode json
uv run mdb play opencode --model '<provider/model-id>' -- --variant medium --format json
```

Run one command per episode. Each command runs without an interactive prompt and returns the client's exit code.
`mdb play codex` passes `--disable computer_use --disable browser_use --disable browser_use_external --disable apps` itself, so Codex does not load your computer-use/browser tools or apps next to the episode; the rest of your Codex config still applies.
Use `--url http://HOST:PORT/mcp/v1` before `--` for a different service address. `--token` can replace the environment variable.
Omit `--model` to use the client's default model. Put all other client settings after `--`; these flags go directly to the client.
Use the client's help to check the flags and reasoning levels that your installed version and model support.
You can save the command in a shell script to keep the same settings for later runs.

The launcher uses the same task prompt as the Inspect Systems track. It creates temporary connection files in a separate
working directory and removes them when the client exits. It keeps the client's normal user configuration and provider login.
It passes the slot token through the environment and removes `MDB_OPERATOR_TOKEN` from the child environment.
It does not change the episode or end it when the client stops. Check the result with `mdb episode status <id>`;
use `mdb episode abort <id>` if the agent stopped before the episode ended.

Codex runs with a read-only sandbox and web search disabled. The launcher sets
`mcp_servers.mindustry.default_tools_approval_mode="approve"` so game tools can run without approval prompts in `codex exec`.
This setting applies only to the `mindustry` MCP server. Pi exposes the game tools directly and disables built-in tools.
OpenCode denies tools by default and permits `mindustry_*`. User configuration, plugins, or flags can change client behaviour.
These are local, self-reported play-tests, as specified in `docs/spec.md:853`. They do not use the verified Inspect sandbox.
Record the client version, model, and settings with any result you share. The launcher does not create an `mdb run` result bundle
or report model token use. The existing Inspect `codex_cli` adapter remains available for sandbox runs; Pi and OpenCode use
this local launcher.

Configuration references: [Codex MCP](https://developers.openai.com/codex/mcp/),
[Pi MCP](https://github.com/badlogic/pi-mono/blob/main/packages/coding-agent/docs/mcp.md),
[Pi CLI](https://github.com/badlogic/pi-mono/blob/main/packages/coding-agent/docs/cli.md),
[OpenCode MCP](https://opencode.ai/docs/mcp-servers/), and [OpenCode CLI](https://opencode.ai/docs/cli/).

## 3. What the agent sees

37 tools (plus read-only resources `mdb://manual/<topic>`, `mdb://mlog/<instruction>`, `mdb://lookup/<name>` that mirror `api_manual`,
`mlog_reference` and `lookup`; clients that ignore resources lose nothing), grouped: session (`server_info`, `get_briefing`, `episode_status`, `resign`), `wait`, `get_status`, observation
(`get_map_info`, `observe_region`, `find_ores`, `list_buildings`, `inspect`, `list_units`, `power_graphs`, `wave_info`,
`minimap`), actions (`move_unit`, `build`, `build_line`, `build_schematic`, `deconstruct`, `cancel_plans`, `rotate`,
`configure`, `command_units`, `set_stance`, `transfer_items`, `team_chat`, `ping`), mlog (`write_processor`, `link_processor`,
`read_processor`, `validate_mlog`, `mlog_reference`), `notes_read`/`notes_write`, `api_manual`, `lookup`.
The tools list is about 4.5k tokens on the wire (was 6.7k; ceiling enforced in `tests/test_mcp_protocol.py`), with annotations
(`readOnlyHint` on queries, `destructiveHint: false` on actions) and compact output schemas.

Hand transfers follow human parity (`transfer_items`: in range, one stack, deposits spaced by the destination's cooldown in game time; the wait stretches to finish them).
Map objectives, `income`, `issues` and the enemy route (`get_map_info`) are reported to the agent; see `docs/STATUS.md` (2026-11-06 entry) for what they showed in play-tests.

Rules of the road (also in `api_manual`): actions are validated immediately and applied at the next `wait`; the game only advances
in `wait` (default 300 ticks, at most 3600; minimum advance 30 ticks + 5 per action call); per turn at most 50 non-free calls
and 64 actions per call; the episode ends at 400 turns, 108,000 ticks or 4,000 tool calls, on core loss, or on a win.

## 4. Watching and results

- `uv run mdb episode list` shows phase, tick, wave and score. `mdb episode status <id>` prints the full record including tokens.
- `runs/<episode>/transcript.jsonl` is every tool call with its result and the wall-clock and tick (tail it while the agent plays).
  `actions.jsonl` is the replay log (applied actions per turn), `episode.json` the versions, seed, scenario and budgets,
  `metrics.json` the result (`passed`, `tool_calls_to_pass`, `turns_to_pass`, `ticks_to_pass`, the raw diagnostic score) and efficiency metrics, `final.msav` the final snapshot, `keyframes/` a snapshot every 10 turns.
- `uv run mdb episode abort <id>` ends an episode early (it is scored as it stands); `uv run mdb episode export <id>` downloads
  the run directory (without the worker's data dir) as a zip.
- Live spectating with the official client is not built yet (mirror worker is a later milestone).

## 5. Baselines

```bash
uv run mdb baseline idle --seeds 0,1,2        # only calls wait
uv run mdb baseline reference --seeds 0,1,2   # scripted bot through the same MCP tools
```

Both run an in-process service, play through the real MCP endpoint, and print pass or fail, the tool calls / turns / ticks to pass and the raw diagnostic per seed. They are sanity runs: the idle bot should fail, the reference bot should pass.

## Troubleshooting

- Codex reports that a game tool requires approval, but the session cannot ask for it: use the updated launcher.
  For an older checkout, add `-c 'mcp_servers.mindustry.default_tools_approval_mode="approve"'` after `--`.
  This permits briefing and game actions. A global `approval_policy="never"` does not grant MCP tool approval.
  See [Codex MCP approval settings](https://developers.openai.com/codex/mcp/).

- `capacity`: two episodes are already running (`--max-episodes` on `mdb serve`); abort one.
- `briefing_required`: call `get_briefing` first (the game stays paused at tick 0 until then, or until the 300 s join timeout).
- HTTP 401 from the MCP URL: wrong or missing `Authorization: Bearer <slot token>`; tokens die with the service process.
- Worker will not start: `engine/scripts/bootstrap.sh`, then `uv run pytest tests/test_worker_smoke.py`.
