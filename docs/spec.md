# Mindustry LLM Benchmark: MCP Server Specification

Nov 5, 2026 · @Eric Li

## Overview

The MCP server lets any MCP-capable agent play the real Mindustry v160.7 engine in reproducible, turn-based episodes. Episodes range from single-map scenarios to the full official campaign, and every game rule is enforced on the server.

**What the benchmark measures**

- Long-horizon planning: economy, research and sector choice over hours of game time
- Spatial reasoning: laying out drills, conveyors, power and defenses on a tile grid
- Logistics optimization: throughput, ratios and bottlenecks in production chains
- Defense under pressure: surviving scripted enemy waves
- Adversarial play: attack maps against built-in AI (agent-vs-agent PvP is deferred)
- Program synthesis: writing Mindustry Logic (mlog) that runs every tick
- Coordination: several agents sharing one team (deferred)

**Scope.** This document specifies the MCP server and the components it depends on: the headless engine worker, the game API service, the MCP adapter, the reference harness and run tooling. Out of scope: reinforcement-learning training loops and pixel-based play.

**v1 scope.** Everything in this document is built for v1 except the features below. They are optional and deferred, and each keeps a reserved toggle or tool name so it can be added later without breaking scenarios or clients.

| Deferred feature | What v1 does instead | Sections |
| --- | --- | --- |
| Fog of war | `fog` and `staticFog` are reserved scenario toggles. v1 runs with fog off, and the worker rejects `fog: true` | Engine worker, Observation tools, Mindustry Logic, Fairness |
| Erekir campaign | Serpulo campaign only. Erekir's planet rules force fog on (`content/Planets.java:74-84`) | Campaign mode |
| Multi-agent teams and PvP | One agent slot per episode, against built-in waves or attack bases | Multi-agent, Scoring |
| Token-clock and real-time modes | Lockstep only | Timing model |
| mlog-only track, logic display observation | Processors in normal play | Mindustry Logic |
| Closed-book and open-book variants | Reference on, internet off | Game reference, Fairness |
| Hidden community presets | The 29 named Serpulo presets | Campaign mode |
| Polished spectator UI and episode dashboard | Server-driven menus, HUD text and labels in the official client | Logging |

**Two leaderboards.** The *Systems* track accepts any harness that speaks MCP, and each result is reported as a model + harness pair. The *Models* track runs every model through the benchmark's own reference harness, so model results are directly comparable.

**Conventions**

- *Tick*: one simulation step, 1/60 s of game time. The engine always steps with delta = 1.
- *Tile coordinates* unless a field says *world units* (1 tile = 8 world units).
- *Episode*: one game from load to end.
- *Agent*: one MCP session.
- *Team*: the in-game faction that one or more agents control.
- Code references are `path:line` against git tag `v160.7` of [Anuken/Mindustry](https://github.com/Anuken/Mindustry).

## Version pinning

The benchmark runs exactly Mindustry v160.7 and changes engine version only to adopt bug-fix releases within the 160 line. Gameplay, content and the campaign all ship inside the engine build, so pinning the engine pins everything an agent can encounter.

| Item | Pinned value |
| --- | --- |
| Engine tag | `v160.7` |
| Engine commit | `17012d61d9e4c3cbd9820d87e81c24495486ac53` (2026-10-07, "Fixed #12748") |
| Arc (engine library) | `archash=7445105cd2` from the tag's `gradle.properties` |
| Build tooling | Gradle wrapper 9.3.1; Java target 17 (`build.gradle:197-198`) |
| Version stamp | Built with `-Pbuildversion=160.7 -PshowCommitHash` |

**Version stamp.** Build with `-Pbuildversion=160.7`. Without it the build reports itself as custom (`build=-1`) and skips the client/server version check (`build.gradle:123-145`, `core/src/mindustry/core/Version.java:47-48`).

**Update policy**

1. Only newer `v160.x` tags are candidates. As of 2026-11-05, `v160.7` is the newest tag.
2. Adopt a candidate only for a bug that affects benchmark validity: a crash, a desync, or a rule that is not enforced.
3. Before adopting, diff the candidate against `v160.7` and run the regression suite: golden replays, determinism hashes and every scenario's scripted baseline.
4. Each adopted update starts a new *benchmark revision* (for example `mdb-1.1`). Results from different revisions share a leaderboard only if the regression suite shows no gameplay change.
5. Never move to v161 or later within benchmark v1.

**How the server reports and enforces the version**

- The `server_info` tool returns the engine version (`160.7`), commit hash, Arc hash, benchmark revision, scenario-pack version and a *content hash*. The content hash is a digest of every content name, id and key stat, so a modified engine is detected.
- The engine worker refuses to start if `Version.build != 160`, and logs a warning if the revision differs from the pinned one.
- Every episode log records all of these values.
- Spectating requires the official client at the same build, because the server kicks clients whose build differs (`core/src/mindustry/core/NetServer.java`, version check in the connect handler).

## Architecture

Five components separate what agents touch from what enforces the game. The engine worker runs the real game; the game API service owns every rule; the MCP adapter is a thin translation layer.

&#91;embedded content: System architecture · 9 components\]

Read top to bottom: agents and operators call in through their own interfaces, all of them land on the game API service, and only that service talks to engine workers.

| Component | Language | Responsibility |
| --- | --- | --- |
| Engine worker | Java 17, linked against the v160.7 server jar | Runs one episode headless: load, apply actions, step, observe, snapshot |
| Game API service | Any (Rust or Go suits it) | Sessions, turn scheduling, validation, visibility, events, scoring, logs |
| MCP adapter | Same process as the game API | Maps tools to game API calls; holds no game rules |
| Reference harness | Python | Minimal agent loop for the Models track |
| Operator CLI and API | Same codebase as the game API | Episode creation, batch runs, replay verification, leaderboards |

## Engine worker

The worker runs the v160.7 engine headless at a fixed step with no frame sleep. Each episode gets its own JVM, because game state lives in static fields of `Vars`.

**Launcher**

- Modeled on `server/src/mindustry/server/ServerLauncher.java`.
  - It uses `HeadlessApplication(listener, 0f, handler)`; a render interval of 0 removes the 60 FPS sleep.
  - Modules run in the stock order: `asyncCore.begin`, `Logic`, `NetServer`, `asyncCore.end`.
  - `ServerControl` is not instantiated.
- **Fixed step.** `Time.setDeltaProvider(() -> 1f)`, plus a `Core.graphics` mock that reports a 1/60 s frame. The mock is needed because `Logic` advances `state.tick` from frame time (`core/Logic.java:527-528`).
- **Text.** Load the English bundle before content creation (see Game reference).
- **Worker RPC** (JSON-RPC over stdio): `info`, `load(scenario | save)`, `apply(actions)`, `step(max_ticks, until)`, `observe(query)`, `snapshot()`, `restore(bytes)`.

**Capacity** (prototype, one core per worker):

- 16-17× real time at about 1,000 units.
- 2 s boot and map load.
- 160-190 MB RSS.
- Snapshots of about 85 KB, saved in about 85 ms and loaded in about 55 ms.
- Budget about 2 cores per busy episode.

**Determinism (milestone 1).** The engine patches below are all needed, and all are prototyped in `bench/patch/apply.py`:

- **Pathfinding.** `Pathfinder` and `ControlPathfinder` run no background threads: pump them once per frame with no time budget. Replace every `Time.millis()` gate with game time, including the tile-change refresh throttle (`ai/Pathfinder.java:186-194,392`, `ai/ControlPathfinder.java:1199,1336,1550-1575`).
- **Fog.** `FogControl` updates static and dynamic fog inline, throttled on game time. Needed only once fog of war is built (deferred) (`game/FogControl.java:201-212,274,305-313`).
- **Formations.** `UnitGroup` computes formations inline instead of on an executor (`ai/UnitGroup.java:44`).
- **Ordered sets.** Use insertion-ordered sets for `Building.tmpTiles`, `Tile.tileSet`, `PowerNode.graphs` and `RtsAI.damagedSet`. They currently iterate in identity-hash order, which changes between JVM runs (`entities/comp/BuildingComp.java:1886-1903`).
- **Construction sounds.** Skip them when headless; they draw from the global random generator on a wall-clock schedule (`world/blocks/ConstructBlock.java:65,115,123-144`).
- **Random generators.**
  - Seed `Mathf.rand` after content initialization, because `Team` reseeds it randomly (`game/Team.java:44-53`).
  - Seed `GlobalVars.rand` and the physics separation generator (`async/PhysicsProcess.java:172`).
  - Replace `hashCode()` in the enemy-field seed (`ai/Pathfinder.java:557`).
- **Snapshot extras.** Store with each snapshot what the save omits: generator states, `Lightning.lastSeed`, `EntityGroup.lastId`, `Time`'s internal and global time, and `state.updateId`. Drop pending `Time.run` tasks on restore.

**Status.** With these patches, same-seed runs in separate JVMs matched over 7,200 ticks in three cases: with construction, with fog, and against an enemy RTS base. One snapshot loaded into two fresh JVMs also matched.

The gate is **not passed** yet:

- 1 in 3 to 1 in 10 same-seed runs still start from a different world state on the first frame; the cause is unknown.
- Restores within one JVM diverge.

**Snapshots are branch points, not pauses.** The save omits bullets in flight, AI state, pathfinder caches and pending `Time.run` tasks, so a restored game never continues exactly like the original. Exact replay means re-simulating from the episode start, or from a checkpoint loaded in a fresh worker.

## Sessions and episode lifecycle

Each MCP connection is bound to exactly one agent slot in one episode, so a playing agent never handles episode ids, other teams' credentials or admin functions.

**Concepts**

- *Episode*: one game created from a scenario spec or a campaign save, with a fixed seed, timing mode and budgets.
- *Slot*: a seat in an episode. It has a team, an optional role label (for example `economy` or `defense`), a tool allowlist and a visibility policy.
- *Slot token*: a bearer token minted per slot at episode creation. It is the only credential an agent receives.
- *Operator API*: a separate, non-agent interface for creating, listing, aborting and exporting episodes. It is never exposed on the agent endpoint.

**Transport**

- MCP over Streamable HTTP at `/mcp/v1`. The `Authorization: Bearer <slot token>` header selects the slot.
- A small stdio shim is shipped for clients that only speak stdio. It forwards to the HTTP endpoint.
- Only MCP *tools* are required. Reference material is also published as MCP resources, but every resource has a tool equivalent, because many clients ignore resources.
- Tool results return `structuredContent` with an `outputSchema`, plus a compact text rendering for clients that only show text.
- No reliance on server-initiated notifications, sampling or Tasks.

**Lifecycle**

1. *Created*: the operator submits a scenario spec. The service allocates a fresh engine worker process (one JVM per episode, because game state is global) and mints slot tokens.
2. *Loading*: the worker boots (about 1.8 s measured), loads the map and applies rules.
3. *Waiting for agents*: the game is paused at tick 0 until every slot has connected and called `get_briefing`, or the join timeout (default 300 s) expires. Unfilled slots are handled per the scenario: forfeit, built-in AI, or idle.
4. *Running*: the game advances only as the timing model allows (see Timing model).
5. *Finished*: the episode ends on any terminal condition: win, loss, tick limit, turn or token budget exhausted, all agents resigned, or operator abort. The final state is snapshotted and scored.
6. *Recycled*: the worker process exits. Nothing carries over to the next episode.

**Session tools** (always available)

| Tool | Returns |
| --- | --- |
| `server_info` | Engine version, commit, content hash, benchmark revision |
| `get_briefing` | Scenario text, objective, win and loss conditions, rule summary, budgets, your team, teammates and opponents |
| `episode_status` | Phase, current tick, turn number, remaining budgets, score so far (if the scenario exposes it) |
| `resign` | Ends participation for this slot; the team continues if teammates remain |

**Reconnects.** A dropped connection can reconnect with the same token and resume. In turn-based modes the game is paused while the slot owes a turn, so only the wall-clock safety deadline keeps running.

**Errors.** Every tool error carries a stable `code` (for example `not_your_turn`, `invalid_placement`, `insufficient_resources`, `out_of_range`, `not_permitted`, `budget_exhausted`) plus a human-readable message. Invalid actions never crash the episode.

## Timing model

The game is paused while agents think and advances only through `wait`. A turn ends early when a game event the agent asked about fires. Results therefore do not depend on model or provider speed, and, once the milestone 1 determinism fixes land, every episode can be replayed exactly.

**Core rule: validate now, apply at the next advance**

- Every mutating tool (build, configure, command, write processor) is validated against the current state as soon as it is called. It returns `accepted` with a pending-action id, or an error code.
- Accepted actions join the slot's *pending queue*. Observations during the turn list pending actions separately from the live state.
- When the game next advances, all slots' pending actions are applied at the same tick, in a fixed order: slots rotate first position each turn, and actions keep their call order within a slot. Each action is re-validated at apply time. One that has become invalid is dropped and reported in the next `wait` result.
- Once the engine is deterministic (milestone 1), the episode is fully determined by its seed, initial state and the per-turn action lists. That list is the replay format (see Logging, replays and spectating).

**`wait(max_ticks, until)`**

- Advances the game up to `max_ticks` (scenario bounds, default 30 to 3,600 ticks, which is 0.5 s to 60 s).
- Returns early when any `until` condition fires, but never before the turn's *minimum advance* (below) is reached.
- Conditions that always interrupt: game over, a core destroyed, sector captured or lost.
- Optional conditions: `core_damaged`, `building_destroyed`, `building_damaged(min_hp_fraction)`, `unit_lost`, `enemy_near(x, y, radius)`, `wave_spawned`, `wave_in(seconds)`, `build_queue_empty`, `item_at_least(item, amount)`, `power_balance_below(value)`, `objective_completed`, `team_message`, `research_affordable` (campaign).
- Returns ticks advanced, the events that fired (type, tick, position, entity), actions dropped at apply time, and a fresh status digest (see Observation tools).

**Costs that stop micro-management loops**

| Parameter | Default | Purpose |
| --- | --- | --- |
| `min_advance_ticks` | 30 | A turn always advances at least 0.5 s of game time |
| `action_cost_ticks` | 5 per mutating call | Added to the next turn's minimum advance, so each action costs game time |
| `max_actions_per_call` | 64 | Bounds the size of a batched action list |
| `max_calls_per_turn` | 50 | Bounds read and write calls between two waits |
| `max_ticks` per episode | scenario-defined | Episode time limit in game time |
| `max_turns` per episode | scenario-defined | Episode limit in decisions |
| `max_tool_calls` per episode | scenario-defined | Overall interaction budget |
| `turn_deadline_seconds` | 600 wall-clock | Safety net only: an expired turn is ended with `wait(min_advance)` and flagged in the log |

The defaults are starting values to tune with the scripted baselines and pilot runs. They are not measured results.

**Modes**

- **Lockstep** (v1, both leaderboards; spectators never slow it, see Logging). The game advances only through `wait`.
- **Several slots** (deferred with multi-agent).
  - The game advances to the earliest wake-up among all slots. Only slots whose condition fired, or whose `max_ticks` elapsed, get the next turn.
  - A slot still waiting while others act receives `{"status": "still_waiting"}` after 25 s of wall-clock time, which stays under common client tool-call timeouts. It then calls `wait()` with no arguments to keep waiting, and these follow-up calls are free.
- **Token clock** (optional, deferred; Models track only).
  - Lockstep, plus a charge of game ticks per output token reported by the reference harness: `ticks_per_1k_output_tokens`, default 60.
  - Verbose reasoning then costs game time without tying results to provider speed.
  - An MCP server cannot see token counts, so this mode is unavailable to arbitrary harnesses.
- **Real time** (optional, deferred; exhibition only). The worker holds 60 ticks per wall-clock second. It is not reproducible, so it is never scored.

## Observation tools

Agents see the game through a status digest, returned with every `wait`, plus targeted queries. Everything is computed headlessly from engine state and filtered by the slot's team visibility.

**Status digest** (returned by `wait` and `get_status`)

- Tick, wave number, seconds until the next wave, enemy count, and the composition of the next 3 waves, from `state.rules.spawns` with `SpawnGroup.getSpawned(wave)` and `getShield(wave)` (`game/SpawnGroup.java:25-77`).
- Cores: positions, health, item totals and per-item capacity (`team.items()`, `CoreBuild.storageCapacity`; `world/blocks/storage/CoreBlock.java:259,767-785`).
- Item rates per minute, computed by the API from deltas between turns. The engine's flow tracker is static and driven by the UI, so it cannot be used (`world/modules/ItemModule.java:23-27`).
- Power: one line per graph with produced, needed, stored and balance (`world/blocks/power/PowerGraph.java:15-130`).
- Units: counts by type and the unit cap (`entities/Units.java:119-125`).
- The slot's build queue with progress, alerts since the last turn (damaged or destroyed buildings, units lost), objectives, notes and team messages.

**Query tools**

| Tool | Returns |
| --- | --- |
| `get_map_info()` | Size, map name (as `untrusted_text`), spawn points, core positions |
| `observe_region(x, y, w, h, layers)` | A tile grid of floor, ore, block and team, at most 64×64 per call |
| `find_ores(item?, near?, radius?)` | Ore clusters from `tile.drop()` and `wallDrop()` (`world/Tile.java:580-589`) |
| `list_buildings(filter)` | Type, position, rotation, health, status, config, items, liquids, power status |
| `inspect(x, y)` | One tile or building in full, including `sense(LAccess)` values (`entities/comp/BuildingComp.java:2100-2155`) |
| `list_units(filter)` | Type, team, position, health, shield, controller, command and stance, items, build plans, payload |
| `power_graphs()` | Each graph's producers, consumers, batteries, balance and satisfaction |
| `wave_info(n)` | The next n waves by spawn point, ground or air |
| `minimap()` | PNG at 1 pixel per tile from `MapIO.generatePreview` (`io/MapIO.java:213-237`), with units drawn on top by the API |

**Conventions**

- Coordinates are tiles.
- A multi-tile block is addressed by its origin tile, `build.tile` (`world/Tile.java:220-230`). Even-sized blocks extend from x + sizeOffset (`world/Block.java:1450-1451`).
- Rotation: 0 = +x, 1 = +y, 2 = −x, 3 = −y.
- Buildings are listed from `team.data().buildings`, not `Groups.build`. `Groups.build` holds only updating, awake buildings, so walls and sleeping blocks are missing from it (`entities/comp/BuildingComp.java:656-663`).

**Fog of war (optional, deferred).** v1 runs with fog off and shows the whole map. Once fog is built, with `rules.fog` on:

- Enemy units are filtered with `unit.inFogTo(team)` and enemy buildings with `build.inFogTo(team)` (`entities/comp/UnitComp.java:232-248`, `BuildingComp.java:2231-2247`).
- Tiles never discovered are omitted (`game/FogControl.java:104-123`).
- Fog is computed on background threads with wall-clock throttling (`FogControl.java:23,199-211,274`). The worker must update it synchronously after each step.

**Headless gaps the worker must fill**

- **Minimap colours.** `Block.mapColor` needs `sprites/block_colors.png`, which the server jar excludes. Put it on the internal file path, then call `content.loadColors()` (`core/ContentLoader.java:140-157`).
- **Names and descriptions** need the English bundle loaded before content creation (verified; see Game reference).
- **Results.** `state.won` is never set when headless (`core/Logic.java:427-431`), so results come from `GameOverEvent.winner`.

## Action tools

Each slot is a real server-side Mindustry player with its own builder unit, and every action goes through the same handlers and validation as a networked client. Those checks run only when the engine is hosting (`net.server()`; `net/Net.java:190-193,397`), so the worker hosts through a stub network provider.

**Player representation**

- Each slot is created the way `NetServer` admits a joining player (`core/NetServer.java:291-318,999-1028`), with an explicit slot-to-team mapping. The team assigner is a public field and can be replaced (`NetServer.java:57-75`).
- Each player gets a no-op loopback `NetConnection`. With a null connection, `NetServer.sync()` disconnects the player (`NetServer.java:1312-1316`).
- Each slot gets a distinct uuid. Without one, agents share a single `"[LOCAL]"` identity and rate limiter (`entities/comp/PlayerComp.java:329-331`).
- The built-in anti-spam filter (25 actions per 6 s, kick at 60; `net/Administration.java:73-94`) is replaced by the turn budgets, because agents legitimately act many times per paused turn.
- Handlers are called directly with `ValidateException` caught. `Call.X` for client-targeted methods would run with the null `Vars.player` (`annotations/.../CallGenerator.java:273-274`).
- A dead player respawns from the nearest core after 60 ticks (`PlayerComp.java:233-242`).

**Tools**

| Tool | Behaviour |
| --- | --- |
| `move_unit(x, y)` | Moves the slot's builder unit at its normal speed. Building range is limited, so position matters. |
| `build(plans[])` | Block, x, y, rotation, optional config. Pre-checked with `Build.validPlace` (`world/Build.java:163-277`), because the engine's own path drops invalid plans silently (`NetServer.java:808-838`). Added to the unit's queue with `unit.addBuild`. |
| `build_line(block, from, to)` | Expands with `Placement.normalizeLine` (`input/Placement.java:104-135`). Conveyor auto-bridging crashes headless and is re-implemented in the API (`Placement.java:156,209`). |
| `build_schematic(base64, x, y, rotation)` | `Schematics.readBase64`, `rotate` and `toPlans` on the worker's own `Schematics` instance (`game/Schematics.java:294-301,553,712-735`). The API enforces `schematicsAllowed`, which the engine checks only in its UI. |
| `deconstruct(targets)` | Breaking plans checked with `Build.validBreak`. Refund = cost × `deconstructRefundMultiplier`, default 0.5 (`world/blocks/ConstructBlock.java:335-398`). |
| `cancel_plans(targets)` | Removes queued plans |
| `rotate(x, y)` / `configure(x, y, value)` | `rotateBlock` and `tileConfig` (`input/InputHandler.java:698-742`): same team, no range limit, as for human players |
| `command_units(units, command, target)` / `set_stance(units, stance)` | `commandUnits`, `setUnitCommand`, `setUnitStance` (`InputHandler.java:310-476`). Only units with a `CommandAI` controller respond. |
| `transfer_items(x, y, item, amount)` | `requestItem` and `transferInventory`, within 220 world units (27.5 tiles) (`InputHandler.java:506-543`) |
| `team_chat(text)` / `ping(x, y)` | Chat is at most 150 characters (`core/NetClient.java:332-391`) |

- **Commands:** move, repair, rebuild, assist, mine, enterPayload, loadUnits, loadBlocks, unloadPayload, loopPayload.
- **Stances:** stop, holdFire, pursueTarget, patrol, ram, boost, holdPosition, mineAuto, plus one item stance per item (`ai/UnitCommand.java:76-116`, `ai/UnitStance.java:84-103`).
- Units on AI teams get no `CommandAI` (`type/UnitType.java:283`).

**Construction rules** (all engine-enforced)

- Build range is 220 world units (`entities/comp/BuilderComp.java:94`).
- Items are drawn from the core gradually while building (`ConstructBlock.java:278-333`).
- Placement respects bans and whitelists, `blockLimits`, core protection radius (default 400 world units) and `placeRangeCheck` (`world/Build.java:185-277`).
- Blocks must be unlocked in the campaign (`BuilderComp.java:161`).
- Unit factories hold finished units at the unit cap (`world/blocks/units/UnitFactory.java:419,454-457`).

**Configuration values** accepted by `configure`

| Blocks | Value |
| --- | --- |
| Sorter, inverted sorter, unloader | An item, or null to clear |
| Power node | A list of target tiles (replaces all links) |
| Bridge conveyor, phase conveyor, mass driver | A target tile, or null to unlink |
| Unit factory | A plan index or unit type |
| Unit factory, reconstructor | A default command |
| Message | Text |
| Switch, door | Boolean |
| Illuminator | A colour |
| Processor | Use `write_processor` (see Mindustry Logic) |

See `world/blocks/` and `io/TypeIO.java:71-187`. A bridge built server-side does not auto-link; the client normally does that. The API therefore sets the link explicitly. Power nodes auto-link on placement (`world/blocks/power/PowerNode.java:400-410`).

**Rebuild plans and unit assemblers**

- **Rebuild plans.**
  - With `rules.ghostBlocks` on (the default), a destroyed block is queued in `TeamData.plans` (`core/Logic.java:40-49`, `game/Teams.java:288`) and saved with the map.
  - Only `BuilderAI` units such as poly rebuild it (`ai/types/BuilderAI.java:189-225`).
  - `deletePlans` is not a rule. It is a `@Remote` input method that removes queued team plans (`input/InputHandler.java:262-282`).
  - Scenarios either set `ghostBlocks=false`, or the API offers list and clear tools for team plans, so queued rebuilds don't collide with agent builds.
- **`UnitAssembler`.**
  - It takes no configuration. The number and tier of attached modules choose the product (`world/blocks/units/UnitAssembler.java:367-390`).
  - Inputs are items, liquids, and unit or block payloads delivered by payload conveyor or `payDrop` (`:726-740`).
  - The API therefore needs payload delivery, a command-position tool (`:748-757`) and a readout of the active plan.

## Game reference (knowledge tools)

The reference gives every model the same complete, offline knowledge of v160.7, so no agent needs the web. It covers every content entry with its numbers, the rules and formulas behind them, the tech tree, the mlog instruction set, and how to play through this API.

- **Generated, not copied.** Numbers come from the pinned engine at build time, so they cannot drift from the game being played. The hand-written mechanics manual cites source lines for every rule.
- **Identical for everyone.** One reference per release; `server_info` reports its hash.
- **Always on in v1.** A closed-book mode (`knowledge: closed`) is optional and deferred. It would disable every tool in this section except `mlog_reference` and `api_manual`.
- **Excluded:** strategy guides, schematic libraries, per-map solutions, and anything about benchmark scenarios or scoring beyond the briefing.
- **Web access** is a harness setting (see Fairness). The reference makes it unnecessary, and verified runs keep it off.
- **Campaign.** Locked content is still described, but records carry `unlocked` and `researchable` flags from the episode state.

### Tools

All are read-only and cost no game time. They count toward `max_calls_per_turn` and the episode tool budget. Every result is at most about 4,000 tokens, with a `cursor` for the rest. Names are internal names (`graphite-press`); English names and case-insensitive matches are accepted, and a miss returns `did_you_mean`.

| Tool | Parameters | Returns |
| --- | --- | --- |
| `reference_index()` | none | Manual sections (id, title, one-line summary), content counts by type, reference version and hash |
| `read_manual(section, cursor?)` | Section id such as `power.graphs` | Markdown text of that section |
| `lookup(name)` | Any content name | One content record (see Content records), including derived stats and the English description |
| `list_content(type, filter?, cursor?)` | `type`: block, unit, item, liquid, status, weather, sector, planet. `filter`: category, planet, `buildable_now` | Names with one-line summaries |
| `search_reference(query, limit?)` | Free text | Ranked manual sections and content records, each with an id and snippet; BM25 over a prebuilt index |
| `recipe_graph(name, depth?)` | Item or liquid; depth up to 3 | Producers and consumers, with rates per minute |
| `compare(names)` | 2 to 6 names of one type | Side-by-side key stats |
| `rules_summary()` | none | The episode's effective rules, each with a one-line meaning |
| `tech_tree(node?)` | Campaign only | See Campaign mode |
| `mlog_reference(instruction?)` |  | See Mindustry Logic |
| `api_manual(topic?)` | turns, coordinates, actions, errors, costs | How to play through this server; available in every mode |

### Content records and the generator

A build-time tool, `refgen`, runs against the pinned server jar and writes the reference:

1. Boot headless as the worker does. Load the English bundle **before** content creation; this order is verified to fill names and descriptions.
2. Walk every content type in `content.getContentMap()`. For each entry, emit common fields: `name`, English name, `description`, `details`, type and research requirements. Then add type-specific fields from an explicit allowlist of public fields, so a new engine field is never exported by accident.
3. Compute the derived stats listed below.
4. Write `content.jsonl`, the search index and a manifest with the content hash. The hand-written `manual/*.md` is checked in next to it.

The engine's own `Stats` are UI callbacks and cannot be serialized (`world/meta/StatValue.java:8-14`), so records read fields directly. The `Stats` keys still serve as a coverage checklist: every stat the game shows a player must map to a record field (to verify: `Block.checkStats()` runs headless).

| Type | Fields (engine names) |
| --- | --- |
| Item | `hardness`, `cost`, `flammability`, `explosiveness`, `radioactivity`, `charge`, `buildable` |
| Liquid | `heatCapacity`, `temperature`, `viscosity`, `flammability`, `explosiveness`, `gas`, `coolant`, `effect` |
| Block (all) | `size`, `category`, `requirements`, `buildCost` (derived build time), `health`, `armor`, `solid`, `rotate`, `itemCapacity`, `liquidCapacity`, consumers (items, liquids, power per second), placement limits (`requiresWater`, `floating`, `placeableLiquid`, `envRequired`, `envEnabled`), `canOverdrive` |
| Block families | Drill: `tier`, `drillTime`, `liquidBoostIntensity`. Crafter: `craftTime`, outputs. Transport: `speed`, `displayedSpeed`, bridge `range`. Power: `powerProduction`, `itemDuration`, `laserRange`, `maxNodes`, battery capacity. Turret: `range`, `reload`, `targetAir`, `targetGround`, ammo to bullet map, coolant. Unit factory: `plans`. Reconstructor: `upgrades`, `constructTime`. Logic: `instructionsPerTick`, `range`. Core: `unitType`, `unitCapModifier` |
| Unit | `health`, `armor`, `speed`, `hitSize`, movement class, `mineTier`, `mineSpeed`, `buildSpeed`, `itemCapacity`, `payloadCapacity`, `range`, weapons with bullet stats, abilities, commands, `fogRadius`, `targetAir`, `targetGround` |
| Status effect | `damageMultiplier`, `healthMultiplier`, `speedMultiplier`, `reloadMultiplier`, `damage`, `disarm`, reactions with other effects |
| Weather, planet, sector | Weather status and force; sector preset `captureWave`, `difficulty`, resources |
| Tech node | Parent, requirements after `researchCostMultiplier`, objectives |

**Derived stats.** Each record carries the numbers a player would otherwise compute by hand, using the formulas in the mechanics manual:

- items per second for drills (per ore and tile count) and for conveyors;
- crafter inputs and outputs per minute;
- net power per second;
- turret damage per second for each ammo;
- unit weapon damage per second;
- build time with the default builder.

### Mechanics manual

The manual is hand-written Markdown, one chapter per heading below, served by `read_manual`. This section is its required content: every rule with its source line. Per-entry numbers belong in content records, not prose. Every formula is also checked by a `refgen --verify` measurement. `api_manual` is written from this specification's Timing model, Observation tools and Action tools sections.

**Construction (`build`)**

- **Build time.** Build time in ticks = Σ(amount × `Item.cost`) × `Block.buildCostMultiplier`, or 20 for a block with no requirements (`world/Block.java:1453-1464`).
- **Build speed.** Progress per tick = builder `buildSpeed` × rule and team build-speed multipliers ÷ (build time × `rules.buildCostMultiplier`) (`entities/comp/BuilderComp.java:211`, `world/blocks/ConstructBlock.java:451`).
- **Paying for builds.** Items leave the core in proportion to progress, and a missing item stalls the build (`ConstructBlock.java:289-330`).
- **Deconstruction.** It runs at the same speed and refunds `deconstructRefundMultiplier` (default 0.5) of the cost, capped by core storage (`ConstructBlock.java:335-390`).
- **Replacing blocks.** A block replaces another of the same `group` and size; a larger one only within the same subclass or an `anyReplace` group. Conveyor upgrades work this way (`world/Block.java:795-800`).
- **Core upgrades.** A larger core placed over a core upgrades it instantly, if the core already holds the full cost (`world/blocks/storage/CoreBlock.java:180-215`).
- **Placement is rejected on:**
  - the enemy core radius (`enemyCoreBuildRadius`, default 50 tiles);
  - the wrong side of polygon core protection;
  - enemy turret range when `placeRangeCheck` is on;
  - deep water, unless the block is `floating`, `requiresWater` or `placeableLiquid`;
  - floors that forbid building, and dark or undiscovered tiles;
  - a solid block overlapping a unit;
  - `blockLimits`.

  Sources: `world/Build.java:183-277`, `world/Block.java:1044`.
- **Unit cap.** Unit cap = `rules.unitCap` + Σ `unitCapModifier` of the team's blocks (when `unitCapVariable` is on), counted per unit type (`entities/Units.java:116-125`).

**Item logistics (`logistics`)**

- **Conveyors.** A conveyor holds 3 items per tile and moves `displayedSpeed` items per second (`world/blocks/distribution/Conveyor.java:27-33`).
  - Armored conveyors accept only from conveyors or from behind (`ArmoredConveyor.java:31`).
  - Plastanium conveyors move stacks from a loading end to an unloading end (`StackConveyor.java:41-264`).
- **Junctions** pass items straight through, with a buffer per direction (`Junction.java:13-14`).
- **Routers** hand items round-robin to accepting neighbours, the source included unless it is an overflow gate (`Router.java:102-132`).
- **Sorters.** The selected item goes straight and others go left or right, alternating; the inverted sorter swaps this (`Sorter.java:111-143`).
- **Overflow and underflow gates.** An overflow gate tries the front first and the sides when blocked; the underflow gate is the reverse (`OverflowGate.java:51-81`).
- **Bridges** link in a straight line within `range`. They chain, and only the last bridge outputs. A bridge never accepts from the direction it sends to (`ItemBridge.java:148-170,454-505`).
- **Mass drivers** fire batches of up to `itemCapacity` every `reload` ticks to a linked driver within `range` (`MassDriver.java:30-190`).
- **Unloaders** pull `speed` items from adjacent containers or cores, moving from the fullest to the emptiest. Their config is an item, or none to rotate through items (`world/blocks/storage/Unloader.java:28-200`).
- **Core storage.**
  - Containers and vaults touching a core merge into it (`StorageBlock.java:51-80`).
  - Core capacity = core `itemCapacity` + merged storage (`CoreBlock.java:767-785`).
  - With `coreIncinerates` (default on), overflow is burned (`CoreBlock.java:753,910`).
- **Erekir ducts** move 60 / `speed` items per second, and armored ducts accept only from behind (`Duct.java:27-62`).

**Production (`production`)**

- **Drills.**
  - Ticks per item = (`drillTime` + 50 × item hardness) ÷ the per-item multiplier.
  - Items per second = 60 × ore tiles under the drill × boost ÷ ticks per item. The boost is 1, or `liquidBoostIntensity`² at full warmup with water (`world/blocks/production/Drill.java:28,170,188,296-321`).
  - A drill mines only items with hardness ≤ `tier`. Over mixed ores it mines the ore with the most tiles, and sand loses ties. It stops when full (`Drill.java:215-234`).
- **Pumps** produce `pumpAmount` per tile per tick and need a single liquid under them (`Pump.java:46-91`). Water and oil extractors scale with the sum of floor attributes; sand lowers water output (`SolidPump.java:70,124-128`).
- **Crafters.**
  - A crafter makes one craft per `craftTime` ticks at full efficiency and stops when an output is full (`GenericCrafter.java:205-290`).
  - Separators pick a random output weighted by `results` (`Separator.java:140-165`).
  - Attribute crafters such as the cultivator run at efficiency = base + min(`maxBoost`, `boostScale` × Σ floor attribute) (`AttributeCrafter.java:73-100`).
- **Efficiency** multiplies every rate: power satisfaction, optional boosters, overdrive (`world/consumers/ConsumePower.java:38`).

**Power (`power`)**

- **Power graphs.** Each tick a graph sums production and demand. Batteries cover shortfalls and store surplus. Consumers run at satisfaction = min(1, supply ÷ demand), and an unpowered block does nothing (`world/blocks/power/PowerGraph.java:86-255`).
- **Nodes** link up to `maxNodes` blocks within `laserRange` tiles, measured edge to edge, and auto-link on placement (`PowerNode.java:33-34,162,216-232`).
- **Diodes** move charge from back to front until both sides' battery percentages are equal (`PowerDiode.java:50-90`).
- **Generators.**
  - Item burners produce `powerProduction` × item efficiency (flammability for combustion) for `itemDuration` ticks per item (`ConsumeGenerator.java:19-148`).
  - Solar output scales with light (`SolarGenerator.java:28`).
  - Thermal output scales with floor heat (`ThermalGenerator.java:80-88`).
- **Thorium reactor.** Power is proportional to fuel fullness. Heat rises with fullness and coolant removes it. The reactor explodes at full heat, or when destroyed while hot or fuelled (`NuclearReactor.java:115-171`).
- **Impact reactor.** It warms up only with at least 99% power satisfaction and all its inputs, and outputs `powerProduction` × warmup⁵ (`ImpactReactor.java:88-109`).

**Liquids (`liquids`)**

- **Flow** to the next block = min(clamp(own fill × `liquidPressure` − next fill) × own capacity, own amount), limited by free space (`entities/comp/BuildingComp.java:943-957`).
- **Conduits** accept only the liquid they hold, or any liquid when nearly empty (`Conduit.java:241-245`).
- **Leaks.** Open conduit ends leak puddles; plated conduits don't (`BuildingComp.java:928-940`).
- **Mixing.** Hot and flammable liquids meeting damage both blocks and start fires. Hot and cold liquids meeting boil off (`BuildingComp.java:958-979`).
- **Turret coolant** adds reload progress proportional to amount × `heatCapacity` × `coolantMultiplier`. Any liquid with flammability < 0.1 and temperature ≤ 0.5 is a coolant (`ReloadTurret.java:28-39`, `type/Liquid.java:116`).

**Support blocks (`support`)**

- **Menders** heal `healPercent` of max health every `reload` ticks within `range`. Silicon or phase fabric raises healing and range (`MendProjector.java:96-113`).
- **Overdrive** multiplies building speed by `speedBoost`, plus a phase bonus. Overlapping overdrives don't stack; the highest wins (`OverdriveProjector.java:106-124`, `BuildingComp.java:467-473`).
- **Force projector.** Bullets fill `buildup` up to `shieldHealth` plus the phase boost. At the cap the shield breaks until buildup drains to 0 at `cooldownBrokenBase`. Coolant drains it faster (`ForceProjector.java:68,116,224-245`).
- **Repair points** heal the nearest damaged friendly unit within `repairRadius` (`RepairTurret.java:89,193-216`).

**Damage (`combat.damage`)**

- **Armor.** Damage taken = max(damage − armor, 0.1 × damage) (`entities/Damage.java:664`, `Vars.java:133`). Pierce damage skips armor.
- **Unit damage** is then divided by the status `healthMultiplier` and the team's unit health multiplier. Shields absorb damage first (`entities/comp/ShieldComp.java:25-60`).
- **Bullets hitting buildings** deal damage × `buildingDamageMultiplier`, minus block armor scaled by the bullet's armor multipliers, unless `pierceArmor` is set (`entities/comp/BuildingComp.java:1757-1770`).
- **Rule multipliers** cover unit damage, health, cost, build speed and mining speed; block health and damage; and build speed, build cost and refund (`game/Rules.java:83-123,299-331`).
- **Death explosions** scale with carried items' flammability and explosiveness and with stored power. They happen only when `rules.damageExplosions` is on (`entities/comp/UnitComp.java:892`, `BuildingComp.java:1518`).

**Status effects (`combat.status`)**

- Effects multiply damage, health, speed, reload and build speed, and may deal damage per tick (`type/StatusEffect.java:19-67`).
- **Reactions:**
  - a shock on a wet unit deals 14 extra damage;
  - tar extends burning (up to 300 ticks) and melting;
  - opposites cancel: burning against wet or freezing, slow against fast.

  Source: `content/StatusEffects.java:20-150`.

**Turrets (`combat.turrets`)**

- **Targeting** follows `targetAir`, `targetGround` and `unitSort`. The default sort is closest; the others are farthest, strongest, weakest, most or least armor, most or least shield, and grouped (`world/blocks/defense/turrets/Turret.java:95-117,641-665`, `entities/UnitSorts.java:11-19`).
- **Reload.** A counter grows by delta × ammo reload multiplier × base reload speed, and the turret fires when it reaches `reload`. Coolant raises the base speed (`Turret.java:731-742`).
- **Item ammo.** Each item adds `ammoMultiplier` shots (default 2), up to `maxAmmo`. The most recently added ammo type fires first (`ItemTurret.java:54,138-176`).
- **Liquid turrets** put out fires on their own team's blocks before targeting enemies (`LiquidTurret.java:19-103`).

**Units (`units`)**

- **Movement.**
  - Mechs and legged units are blocked by solid tiles and deep water. Legged units with `allowLegStep` cross most walls.
  - Naval units need liquid floor.
  - Flying units ignore terrain.

  Source: `entities/EntityCollisions.java:131-141`.
- **Mining** needs `mineTier` ≥ the item's hardness (`entities/comp/MinerComp.java:22-89`).
- **Payloads.** A unit can carry another same-team, AI-controlled unit if used capacity + hitSize² ≤ `payloadCapacity`. It can carry a block if size² × 64 ≤ capacity (`entities/comp/PayloadComp.java:78-87`).
- **Factories** build from plans (unit, time, items). Reconstructors upgrade \[from, to\] pairs in `constructTime`. Output starts with the factory's configured command (`world/blocks/units/UnitFactory.java:211-227`, `Reconstructor.java:36-37,164`).
- **Commands:** move, repair, rebuild, assist, mine, enterPayload, loadUnits, loadBlocks, unloadPayload, loopPayload (`ai/UnitCommand.java:76-115`).
  - Every unit gets move.
  - Builders get rebuild and assist.
  - Miners get mine.
  - Healers get repair.
  - Payload carriers get the payload commands.

  Source: `type/UnitType.java:1066-1106`.
- **Stances:** stop, holdfire, pursuetarget, patrol, ram (ground units), boost (units that can boost), holdposition, mineauto, plus one stance per item for mining (`ai/UnitStance.java:84-110`, `UnitType.java:1109-1121`).
- **Move queues and formations.** Move targets queue up to 50 points, and patrol loops through them (`ai/types/CommandAI.java:19-24,478-515`). Groups move in formation (`input/InputHandler.java:369-396`).

**Waves and enemy AI (`waves`)**

- **Countdown.** The first countdown is 2 × `waveSpacing` unless `initialWaveSpacing` is set. It pauses while enemies are alive if `waitEnemies` is on, or once `winWave` is reached (`core/Logic.java:272,315-323,586-601,624-626`).
- **Group size.** At wave index w, group size = min(`unitAmount` + floor((w − `begin`) ÷ `spacing` ÷ `unitScaling`), `max`). A group spawns only when `begin` ≤ w ≤ `end` and (w − `begin`) is divisible by `spacing`. Shield = `shields` + `shieldScaling` × (w − `begin`) (`game/SpawnGroup.java:62-95`).
- **Drop zones.** A landing ground wave destroys everything that is not the wave team's within `dropZoneRadius` (default 37.5 tiles), and player units are pushed out of drop zones (`ai/WaveSpawner.java:110-120`, `entities/comp/UnitComp.java:790-800`).
- **Enemy AI.** Ground units follow the flowfield to the nearest core. Flying units pick targets from their `targetFlags` (`ai/types/GroundAI.java`, `ai/types/FlyingAI.java:42-72`).
- **Generated waves.** Maps without waves use `Waves.generate` (`game/Waves.java:258-440`). Campaign difficulty scales enemy health, spawn count and wave time (`game/Difficulty.java:6-10`).
- **Enemy bases** run `buildAi` (rebuilds and expands) and `rtsAi` (squads of 4 to 50 units sent at weighted targets) (`game/Rules.java:353-380`, `ai/RtsAI.java`).

**Fog of war (`fog`; deferred with fog)**

- `fog` hides enemy units and buildings outside your vision, and `staticFog` keeps undiscovered terrain dark (`game/Rules.java:200-206`).
- **Vision** comes from:
  - units, by `fogRadius`;
  - blocks with a `fogRadius`, such as the radar;
  - turrets, out to their range.

  Sources: `type/UnitType.java:989-992`, `world/Block.java:353`, `Turret.java:426`.
- Units that are shooting are revealed (`entities/comp/UnitComp.java:221-241`).
- Erekir always has fog.

**Erekir (`erekir`; deferred with the Erekir campaign)**

- **Heat.** Heat crafters need `heatRequirement`. Efficiency = min(min(heat ÷ requirement, 1) + `overheatScale` × max(heat − requirement, 0) ÷ requirement, `maxEfficiency`) (`world/blocks/production/HeatCrafter.java:14-90`).
- **Beam nodes** power the first block in each of the 4 directions within `range` tiles (`world/blocks/power/BeamNode.java:29,79`).
- **Environment.** A block works only where its `envRequired`, `envEnabled` and `envDisabled` match the planet (`world/Block.java:1054`, `world/meta/Env.java`).
- **Planet rules.** Erekir uses enemy team malis and fog. Cores only take deposits, and a destroyed core's buildings are cleared (`content/Planets.java:70-84`).

**Campaign (`campaign`)**

- **Block research cost** per requirement = round(60m + amount^1.11 × 20 × m × item multiplier, to 10), where m = `researchCostMultiplier` (`world/Block.java:1284-1294`). Unit research multiplies each requirement by the unit's multiplier, default 50 (`type/UnitType.java:1405-1420`).
- **Objectives:** Research, Produce, SectorComplete, OnSector, OnPlanet (`game/Objectives.java`).
- **Turns.** Each campaign turn, 2 minutes of game time, adds every other base's mean production to its storage. Attacked sectors are frozen (`game/Universe.java:151-230`, `Vars.java:127`).
- **Invasions.** With `sectorInvasion`, a sector captured more than 20 minutes ago next to enemy bases can be invaded each turn. The chance is 0.01 × (0.8 + 0.3 × (bases − 1)) (`Universe.java:230-256`).
- **Generated sectors.** Sector threat sets their waves (`maps/planet/SerpuloPlanetGenerator.java:751`).

**Game text shipped with the reference.** The English names, descriptions and details of all content, and the 40 `hint.*` tutorial prompts, from `core/assets/bundles/bundle.properties`.

### Validation and anti-gaming

- **Measured, not trusted.** `refgen --verify` checks every derived formula in the engine. It places the block or unit on a test map, runs it for a fixed number of ticks, and compares measured output with the record, within 2%. Examples: mechanical drill on 4 copper ore tiles; graphite press throughput; conveyor items per second; duo damage per second against a wall.
- **Coverage.** Every content entry has a record, and every manual section cites at least one source line.
- **Frozen per release.** The reference is regenerated only on a 160.x bump; the diff is reviewed and published with the release.
- **No leakage.** The reference never contains scenario maps, hidden tests, opponent information or scoring details beyond the briefing.
- **Logged.** Reference calls are logged like any other tool, so reports can show how much each model relied on lookup.

## Mindustry Logic (mlog)

Agents can program the processors they build, with exactly the limits a human player has. Programs keep running between turns, which gives agents tick-level reactions without real-time play. An mlog-only track that scores programs against hidden tests is optional and deferred.

**Tools**

| Tool | Behaviour |
| --- | --- |
| `write_processor(x, y, code, links?)` | Validates (pipeline below), then installs code into a processor owned by the slot's team |
| `link_processor(x, y, targets)` | Adds or removes links; targets must be same-team and in range |
| `read_processor(x, y)` | Counter, bound unit, non-constant variables, text buffer and instructions per tick, for debugging |
| `validate_mlog(code)` | Parse and lint only; no game effect and no tick cost |
| `mlog_reference(instruction?)` | Syntax and arguments of one or all instructions |

**Validation pipeline.** The engine hides most mistakes: a parse exception silently replaces the program with empty code (`world/blocks/logic/LogicBlock.java:428-431`). Unknown or privileged instructions silently become `noop` (`logic/LParser.java:182-192`), and statements after the 1,000th are silently dropped (`LParser.java:225`). The tool therefore checks everything first and reports errors with line numbers:

1. Parse with `LAssembler.read(code, false)`. Report thrown errors:
   - more than 16 tokens on a line;
   - an unterminated string;
   - more than 500 labels, or a duplicate or undefined label.
2. Reject programs over 1,000 statements. Report every line that became `noop` as a warning.
3. Canonicalise with `LAssembler.write`.
4. Compress with links (`LogicBlock.compress`) and require at most 16,000 bytes. That limit is enforced only by the client UI (`LogicBlock.java:37,193`), so the server must apply it itself.
5. Apply as the slot's player through the normal `tileConfig` path (`input/InputHandler.java:717-741`), which checks interaction rights. Every install resets the processor's variables.

**Processors available to agents** (`content/Blocks.java:6887-7031`)

| Block | Instructions per tick | Link range | Notes |
| --- | --- | --- | --- |
| micro-processor | 2 | 10 tiles |  |
| logic-processor | 8 | 22 tiles |  |
| hyper-processor | 25 | 42 tiles | Needs cryofluid; stops without it |

- World processors are privileged and are never available to agents. Scenarios may use them for scripting.
- Speed scales with the building's efficiency and overdrive (`entities/comp/BuildingComp.java:1929-1936`).
- Storage and output: memory cell 64 values, memory bank 512, message block 400 characters.

**Instruction set.** 53 statements are registered; 28 run in normal processors:

- `read`, `write`, `draw`, `print`, `printchar`, `format`, `drawflush`, `printflush`, `getlink`, `control`, `radar`, `sensor`
- `set`, `op`, `select`, `lookup`, `packcolor`, `unpackcolor`, `wait`, `stop`, `end`, `jump`, `setrate`, `noop`
- `ubind`, `ucontrol`, `uradar`, `ulocate`

The other 25 are world-processor only, for example `setblock`, `spawn`, `setrule`, `fetch` and `sync`.

**Unit control from logic.** `ubind`, `ucontrol` and `ulocate` need `rules.logicUnitControl` (default true). Building needs `logicUnitBuild` (default true) and deconstructing needs `logicUnitDeconstruct` (default false) (`game/Rules.java:101-105`). A logic-controlled unit is released after 600 ticks without commands (`ai/types/LogicAI.java:18`). Units under a player command, or controlled by a player, cannot be bound (`ai/types/CommandAI.java:108`).

**Determinism.** The `rand` operation uses a separate, randomly seeded generator (`logic/GlobalVars.java:28`), so the worker seeds it per episode. `@time` and `@tick` read `state.tick`, which needs the wall-clock fix described under Engine worker.

**mlog track (optional, deferred).** Each task is a small map with a processor and fixture blocks, plus hidden test cases as initial states. A test checks memory cells, message text, block states or unit positions after N ticks. Pure-computation tasks can run without a world through `LExecutor.runLogicScript(code, maxInstructions, loop)` (`logic/LExecutor.java:77-95`).

**Rules, fog and displays**

- **`ucontrol build` is rule-checked, but late.**
  - The plan is queued with no placement check (`logic/LExecutor.java:448-468`).
  - Bans, the whitelist and block limits are enforced when the unit starts building (`entities/comp/BuilderComp.java:160-164`, `world/Block.java:1035`, `world/Build.java`).
  - A rejected plan fails silently, so the API reports plan outcomes afterwards.
- **Fog (deferred).** `ulocate`, `radar` and `sensor` ignore fog (`logic/LExecutor.java:251-281,684-710,813-829`). When fog is built, fog scenarios must ban logic blocks or accept the leak.
- **Logic displays (optional, deferred).** `draw` returns immediately on a headless server (`logic/LExecutor.java:936`). Tasks use `printflush` to message blocks instead.

## Game modes and scenario specification

A scenario is a YAML file naming a map, rule overrides, slots, budgets and a scoring rule. It is validated against the v160.7 `Rules` schema, and every scenario family is built on the engine's own modes.

**Engine modes** (`game/Gamemode.java:10-41`)

| Mode | Sets | Game over (`core/Logic.java:356-371`) |
| --- | --- | --- |
| survival | Waves and wave timer; needs enemy spawn points | Loss when the default team has no core. Win when `winWave` is reached with no enemies left. |
| attack | `attackMode`, wave timer, 2-minute wave spacing | Last team with a core wins |
| pvp | `pvp`, `attackMode`, enemy-core build radius 600, unit build speed ×2 | Last team with a core wins |
| sandbox | Infinite resources, no wave timer | As survival |

`rules.canGameOver` must be true for any of these to end the game.

**Example scenario**

```yaml
id: survival/ground-zero-15
map: serpulo/groundZero
mode: survival
rules: {winWave: 15, waveSpacing: 3600, bannedBlocks: [lancer], fog: false}
slots:
  - {team: sharded, role: commander, tools: default}
timing: {mode: lockstep, max_ticks: 108000, max_turns: 400}
scoring: {metric: waves_survived, target: 15}
knowledge_tools: true
briefing: Survive 15 waves on Ground Zero.
```

**Rules scenarios use most** (all from `game/Rules.java:25-251` and `TeamRule` at `:351-402`)

- **What can be built:** `bannedBlocks`, `blockWhitelist`, `blockLimits`, `bannedUnits`, `unitWhitelist`, `unitCap`, `schematicsAllowed` (API-enforced)
- **Economy:** `loadout`, `infiniteResources`, `buildCostMultiplier`, `buildSpeedMultiplier`, `deconstructRefundMultiplier`, and the unit cost, health and damage multipliers
- **Waves:** `waves`, `waveTimer`, `waveSpacing`, `initialWaveSpacing`, `spawns`, `winWave`, `waitEnemies`, `airUseSpawns`, `wavesSpawnAtCores`
- **Map and vision (fog toggles reserved, deferred):** `fog`, `staticFog`, `limitMapArea`, `enemyCoreBuildRadius`, `polygonCoreProtection`, `placeRangeCheck`
- **Logic:** `logicUnitControl`, `logicUnitBuild`, `logicUnitDeconstruct`
- **Per team:** `buildAi`, `rtsAi`, `cheat`, `infiniteResources`, `fillItems`, team multipliers

**Objectives.** Maps can carry `MapObjectives` of 13 types: Research, Produce, Item, CoreItem, BuildCount, UnitCount, DestroyUnits, Timer, DestroyBlock, DestroyBlocks, DestroyCore, CommandMode, Flag (`game/MapObjectives.java:50-64`).

- No event fires on completion, so the API polls objectives after every tick.
- `CommandMode` objectives complete automatically when headless (`MapObjectives.java:673-674`).

**Built-in opponents** (`core/Logic.java:552-585`)

- *Waves*: ground and air AI attacking the core.
- *buildAi*:
  - It cheats: it fills its core with every item each tick and spawns a builder every 6 s.
  - It places random base schematics (`ai/BaseBuilderAI.java:54-61,150-180`).
  - It is disabled in PvP.
- *rtsAi*: groups idle units into squads and attacks; it builds no economy (`ai/RtsAI.java:80-139`).
- *prebuildAi*: marked non-functional in the source.
- **No built-in AI plays a full PvP game.** "Agent vs built-in" therefore means waves or attack maps; PvP is agent vs agent or vs scripted bots the benchmark provides.

**Scenario families**

- Lab: reach a production or power target from a fixed loadout.
- Survival: built-in and custom maps.
- Attack: enemy base running buildAi + rtsAi.
- Campaign: Serpulo.
- PvP (optional, deferred).
- mlog (optional, deferred).

**Engine quirk.** The attack mode sets the wave team's `infiniteResources` through `Team.rules()`, which resolves through the *current* `state.rules` (`game/Gamemode.java:25-31`, `game/Team.java:88-90`). Meanwhile `Map.applyRules` builds a new `Rules` object (`maps/Map.java:86-93`), so the flag lands on rules that are about to be replaced. A follow-up code read confirmed this; a runtime check is still pending. Scenarios therefore set team rules explicitly.

## Campaign mode

The official campaign can be played headlessly, but the game runs the campaign itself from client-only classes, so the worker must re-implement that part. This covers starting sectors, sector saves, research spending, automatic unlocks and launching. The world, rules and turn logic they call into are core code and already run headless.

**What v160.7 contains**

| Planet | Sectors | Presets | Starting sector | How a sector is captured |
| --- | --- | --- | --- | --- |
| Serpulo | 272 | 29 named + 49 hidden community presets | groundZero (sector 170) | Survive the preset's capture wave, or destroy all enemy cores on attack maps |
| Erekir | 92 | 17 | onset (sector 10) | Destroy enemy cores. Most sectors have no waves; fog and RTS AI are on; a lost sector is cleared |

Sources: `content/Planets.java:46-155`, `content/SectorPresets.java:22-239`, `maps/SectorSubmissions.java:27-101`. Serpulo sector ids come from `core/assets/planets/serpulo.json`, not from the numbers in `SectorPresets.java`.

**Serpulo named presets** (capture wave / difficulty; "attack" means destroy the enemy base)

- groundZero 10/1, frozenForest 15/2, crateredBattleground 20/2, biomassFacility 20/3, ruinousShores 30/3, windsweptIslands 30/4, stainedMountains 30/3, facility32m 25/4, taintedWoods 33/5, testingGrounds 33/7, coastline 30/5, weatheredChannels 40/9, tarFields 40/5, sunkenPier 50/8, impact0078 45/7, desolateRift 18/8, nuclearComplex 50/7
- Attack: saltFlats 5, perilousHarbor 4, extractionOutpost 5, navalFortress 8, frontier 4, fungalPass 2, infestedCanyons 4, atolls 7, mycelialBastion 8, overgrowth 5, littoralShipyard 9, planetaryTerminal 10 (the final sector)

**Erekir presets:** onset, aegis, lake, intersect, atlas, split, basin, marsh, peaks, ravine, caldera-erekir, stronghold, crevice, siege, crossroads, karst, origin (the final sector).

**Client-only campaign code the worker re-implements**

| Function | Client source | Worker replacement |
| --- | --- | --- |
| Start or continue a sector | `Control.playSector` / `playNewSector` (`core/Control.java:428-591`) | `enter_sector`: `world.loadSector` + preset rules + loadout, or load the sector save |
| Sector saves | `Saves` needs `Core.assets` and the renderer for previews (`game/Saves.java:39,330-355`) | A save manager writing `saves/sector-<planet>-<id>.msav` and setting `sector.save`. Capture checks depend on it (`game/Objectives.java:75-77`), and `Logic.sectorCapture` skips saving when headless (`core/Logic.java:421-423`). |
| Automatic unlocks | `Control.checkAutoUnlocks`, core-item unlocks in `Control.update` (`Control.java:350-358,719-722`) | Same logic after every turn and capture |
| Research | `ResearchDialog` spending (`ui/dialogs/ResearchDialog.java:212-299,551-625`) | `research(node)`: pools resources across sectors with bases and pays proportionally, with partial payments kept in settings |
| Launching | `PlanetDialog` gating and loadouts, `LaunchLoadoutDialog`, `Accelerator`, launch-pad destination | `launch(target, loadout)` with the same gating and capacity (launch capacity multiplier × core capacity) |
| Game over | `Control.java:132-137,187-196` | Mark the sector lost; the agent chooses where to go next |
| Difficulty and campaign rules | `CampaignRulesDialog` | Fixed per benchmark: difficulty *normal*, sector invasions off (the game's default) |

**Campaign tools** (in addition to all in-sector tools)

| Tool | Returns or does |
| --- | --- |
| `campaign_overview()` | Planets; sectors with bases, their resources and production per minute; captured and lost sectors; the current sector; campaign game time |
| `sector_info(id)` | Preset name, capture condition, difficulty, resources, neighbours, whether a launch is possible |
| `tech_tree(filter)` | Nodes, costs, partial progress, objective status (`content/TechTree.java:78-202`) |
| `research(node)` | Spends pooled resources if every objective and the parent are complete |
| `launch(target, loadout)` | Moves to a new sector from an eligible core or launch pad. Numbered Serpulo sectors need an adjacent base with a core of size 4 or more (`maps/planet/SerpuloPlanetGenerator.java:92-98`). |
| `travel_to_planet(planet)` | Optional, deferred with the Erekir campaign |

**Time.** `Universe` runs a campaign turn every 2 minutes of game time on the active sector, adding other sectors' production (`game/Universe.java:63-85,151-267`). No damage to off-screen sectors is simulated. Enemy factory activation reads `state.tick`, so the wall-clock fix under Engine worker is required here too (`game/Team.java:127-129`).

**Persistence and isolation.** Research, unlocks, sector info, campaign rules and universe counters live in `Core.settings` and are read once at startup (`ctype/UnlockableContent.java:94`, `type/Planet.java:447-475`).

- Each campaign episode gets its own data directory.
- A checkpoint is a copy of the settings file plus `saves/`.
- Restoring a checkpoint restarts the worker JVM on that copy.

**Episodes and scoring**

- **Full campaign:** from a fresh data directory, with a game-time budget (for example 20 game hours) plus turn and tool budgets. The score is a weighted ladder of captured named presets, plus the fraction of the tech tree researched. Ties are broken by game time used.
- **Chapters:** start from a published checkpoint, such as "capture nuclearComplex from this save", to test one stage in isolation.
- **v1 is Serpulo only.** The Erekir campaign is optional and deferred: its planet rules force fog on (`content/Planets.java:74-84`), and its capture rules still need checking.

**Details for the port**

- **Hidden community presets.** They are registered in `maps/SectorSubmissions.java` with `requireUnlock = false` and no tech-tree node, and appear as enemy-base sectors. No campaign-completion code reads them. Recommendation: exclude them from the main score. There are 46 map files in `maps/serpulo/hidden/`; reconcile this with the 49 counted earlier.
- **Sector loss.** `SectorLoseEvent` is declared but never fired in v160.7, so the worker detects sector loss itself.

* **Where campaign state lives.**
  - The stock server's data directory is `./config` (`server/src/mindustry/server/ServerLauncher.java:43`).
  - Campaign state is `settings.bin` plus `saves/sector-<planet>-<id>.msav`. One data directory per episode isolates it completely.
  - `settings.bin` keys include `<content>-unlocked`, `<planet>-s-<id>-info`, `<planet>-campaign-rules`, `<planet>-campaign-stats`, `<planet>-last-sector`, `launch-resources-seq`, `lastloadout-*`, `utimei`, `turn` and research progress.
* **Capture.**
  - `Logic.checkGameState` handles both planets (`core/Logic.java:327-373`). A sector is captured at `winWave` with no enemies left, or on attack maps when the wave team has no cores.
  - Erekir: most presets have `captureWave = 0` (attack or objective maps). ravine (24), crevice (46) and karst (10) are wave maps. intersect has `captureWave = 9` with `attackAfterWaves`.
  - Erekir sets `clearSectorOnLose` (`content/Planets.java:65`).
* **Headless capture does not save.** `Logic.sectorCapture` calls `saveSector` only when not headless (`core/Logic.java:421-422`), so the worker saves on `SectorCaptureEvent` itself.
* **Core items work headless unchanged.** Only the effects are client-side (`world/blocks/storage/CoreBlock.java:747-913`).
* **Code to port:**
  - `ResearchDialog.spend` and `unlock` (`ui/dialogs/ResearchDialog.java:567-608`).
  - `Control.checkAutoUnlocks` (`core/Control.java:350-357`).
  - `Control.playSector` and `playNewSector` (`core/Control.java:428-470,569`).
  - The launch path in `PlanetDialog` (around `ui/planet/PlanetDialog.java:1395-1425`).

## Multi-agent

**Optional, deferred.** v1 runs one agent slot per episode against built-in opponents. When built, multi-agent play needs no engine change, because Mindustry teams already let many players share one core inventory. The API adds slot roles, deterministic action ordering and logged team chat.

| Configuration | Setup |
| --- | --- |
| Shared team (swarm) | N slots on one team, each with its own builder unit, sharing the core's items |
| Role-scoped team | As above, plus per-slot tool allowlists enforced by the API. For example, only *economy* may build production blocks and only *military* may command units. |
| Agent vs agent | Separate teams in `pvp` mode with lockstep turns. Teams are assigned per slot instead of by the engine's fewest-players rule (`core/NetServer.java:57-75`). |
| Agent with built-in AI | Agent team vs waves or an attack base, or an agent with an `rtsAi` teammate |

**Mechanics**

- Simultaneous lockstep with rotating action order (see Timing model). Two plans for the same tile in one turn: the later one is dropped with code `conflict`.
- `team_chat` is the only agent-to-agent channel. Messages are logged and wake teammates waiting on `team_message`.
- The engine lets any player command any unit on its team. Scenarios can give each slot ownership of particular units, enforced by the API.
- PvP auto-pauses while fewer than two teams have players (`core/NetServer.java:1030-1069`). The worker keeps every slot's player connected or disables `pvpAutoPause`.
- Swarm experiments compare 1 agent with N agents at the **same total budget** of turns, tool calls and tokens.
- PvP ratings use Bradley-Terry over all pairings, with sides swapped and mirrored maps preferred.

## Scoring and metrics

Every scenario reports one primary score normalized to 0-1 against two scripted baselines, plus efficiency metrics that are reported but not folded into the score. Headline numbers are means over seeds with 95% bootstrap confidence intervals.

**Normalization**

```latex
\text{score} = \mathrm{clamp}_{[0,1]}\left(\frac{x_{\text{agent}} - x_{\text{idle}}}{x_{\text{reference}} - x_{\text{idle}}}\right)
```

- *x* is the scenario's raw metric.
- *Idle* is an agent that only calls `wait`.
- *Reference* is a scripted bot written for that scenario through the same MCP tools. Scores above the reference are reported unclamped as a separate *superhuman-margin* column.
- Human play-testers also play each scenario through the same tools, so human results are published alongside but do not set the scale.

**Primary metric by mode**

| Mode | Raw metric | Tie-breaks |
| --- | --- | --- |
| Survival | Waves survived before every core is destroyed, capped at the scenario's target wave | Core health remaining, then building value lost |
| Attack | Win, plus game ticks to destroy all enemy cores; partial credit is the fraction of enemy core health removed | Own building value lost |
| Production (lab) | Items of the target type delivered to cores per game minute over the last 5 minutes, or ticks to reach a target rate | Power and resources wasted |
| PvP | Deferred. Match result (win, loss, or draw at the tick limit), rated with Bradley-Terry across all pairings | Draws are scored by core health, then building value |
| Campaign | Milestones reached and game time used (see Campaign mode) | Research completed |
| mlog | Fraction of hidden test cases a program passes | Instructions executed |

**Efficiency metrics** (reported per episode)

- Turns, tool calls, and game ticks used
- Output tokens, when the harness reports them (always on the Models track)
- Invalid-action rate: mutating calls rejected at validation or dropped at apply time, divided by all mutating calls
- Actions per game minute
- Wall-clock time, for information only; it never affects scores in lockstep modes

**Reporting rules**

- At least 5 seeds per scenario and model. PvP uses at least 20 matches per pairing, with sides swapped half the time.
- Systems-track rows carry *model + harness + version*. Models-track rows carry *model + reasoning setting*.
- Every score links to its episodes' action logs, so anyone can replay it with `mdb replay`.

## Fairness, sandboxing and anti-cheat

Every rule is enforced in the game API service and the engine worker, never in the MCP adapter or the harness. An agent that bypasses MCP therefore gains nothing.

**Engine integrity**

- The worker loads no mods or plugins. The server console's `js` command and socket input are not present, because the worker does not instantiate `ServerControl`.
- The worker binds to an internal network only; agents cannot reach it directly.
- At startup the worker checks its content hash against the pinned value (see Version pinning) and refuses to run on a mismatch.

**Information limits**

- Observations are filtered by the slot's team. Fog of war is deferred, so v1 shows the whole map, as the game does with fog off.
- The knowledge tools return only public game data, identical for every agent.
- In PvP (deferred), the opponent is shown only as `Opponent` (team colour and slot number), never as a model or harness name.

**Harness setup**

- **Models track: no sandbox.** The reference harness exposes only the MCP tools and enables no provider-side web or code tools, so models cannot browse.
- **Self-run, any harness: no sandbox.** Users configure their own harness, for example turning web search off, and declare the setting. Results are labelled self-reported with the declared web setting. They join the verified leaderboard only if the operator re-runs them.
- **Verified Systems-track runs** (run by the operator) use Inspect's standard Docker sandbox through `inspect_swe`, so the benchmark builds nothing extra.
  - Network egress is limited to the MCP endpoint and the model provider's API.
  - This also keeps shell-capable agents away from the host's files, such as scenario definitions and the private pack.
  - Each slot gets a private scratch directory, reset every episode.
- **Private scenario pack:** run only by the operator, never on a machine where the agent can read files.

**Prompt-injection surfaces.** Map names, message blocks, chat and processor printouts are written by map authors or opponents.

- Tool results put such text in fields marked `untrusted_text` and cap it at 500 characters per item.
- In PvP, chat is team-only by default, and enemy message blocks are not shown.
- The reference harness's system prompt says that `untrusted_text` is game data, not instructions.

**Contamination.** Built-in maps and the official campaign are public, and players have published strategies for them. That is acceptable: those tasks measure applied knowledge.

- Headline leaderboards also use a *private scenario pack* of custom maps, rules and seeds. It is never published and is rotated with each benchmark revision.
- Public development scenarios are clearly separated from the private pack.

**Audit.** Once episodes are deterministic (milestone 1; see Engine worker), every scored episode can be replayed from its action log. The operator re-simulates a random 10% of submitted episodes, and any episode on request, and rejects scores that do not reproduce.

## Logging, replays and spectating

Every episode produces a transcript, an action log and keyframe snapshots. Operators can watch any episode live with the official client.

- **Logs:** `transcript.jsonl`, `actions.jsonl`, `episode.json` and `metrics.json` (see Reference harness and run tooling).
- **Replay format:** the initial save, seed and per-turn action lists.
  - Once milestone 1 passes, exact replay re-simulates from tick 0. At 1,000 units that takes about 4-8 minutes per game hour.
- **Keyframes:** a `SaveIO` snapshot with a state hash every 10 turns and at episode end, about 85 KB each.
  - Viewers use them to seek.
  - A restored keyframe is approximate, because the save omits bullets and AI state (see Engine worker).

### Live spectating

The live episode always runs at full speed, and spectators never connect to it. A separate **mirror worker** replays the episode for them and catches up at watchable speed.

- **Mirror worker.**
  - It loads the episode's initial save and seed. It then applies the action log as it streams from the live worker, at the same ticks, at `speed` × real time (default 1×).
  - It trails the live game and waits when it catches up. Catching up is common, because the live game pauses while the model thinks.
  - One mirror runs per watched episode. It starts on demand, stops when the last spectator leaves, and costs about one more core.
- **Staying in sync.**
  - At every keyframe the mirror compares its state hash with the live one. On a mismatch it reloads the live keyframe, which shows as a small jump.
  - The mirror is exact once milestone 1 passes. Until then the hash checks keep it close.
  - Scores never depend on the mirror.
- **Joining.**
  - Spectators use the unmodified official v160.7 client and one address: a **lobby server**.
  - The lobby answers LAN discovery, so on a local network it appears in the client's Join list with no typing (`net/ArcNetProvider.java:115-121`, `net/NetworkIO.java:188-208`).
  - Picking an episode in the lobby menu redirects the client to that episode's mirror with `Call.connect(ip, port)` (`core/NetClient.java:393-394`).
- **Harmless spectators.**
  - Spectators join a team with no core, so they have no unit.
  - An action filter rejects every action they send (`net/Administration.java:163,764`).
  - Their chat reaches only other spectators.
- **In-game UI.** v160.7 has a server-driven UI builder that renders on a vanilla client: `Call.menuBuilder` with tables, labels, buttons, sliders and text fields (`ui/Menus.java:48-131`, `ui/builder/`). It also has classic menus, HUD text, world-anchored labels and world markers (`ui/Menus.java:142-345`, `logic/LExecutor.java:2355-2384`). v1 uses them for:
  - **Lobby menu:** running and finished episodes with scenario, model, wave and status.
  - **Playback controls**, shared by everyone on a mirror: 1×, 2× or 4× speed, pause, and jump to live (load the latest live keyframe).
  - **Follow the agent:** the camera tracks the agent's builder unit by resending `Call.setCameraPosition` (`core/NetClient.java:509`).
  - **HUD text:** tick, wave, budgets left, and the agent's last few tool calls and team messages (as untrusted text).
  - **World labels and markers** on pending build plans and unit command targets.
- **Polished UI (optional, deferred):** richer overlays such as a reasoning panel, a turn timeline and resource graphs, and a web dashboard for browsing and managing episodes.

## Reference harness and run tooling

The reference harness is a deliberately minimal MCP client that every model plays through on the Models track. Model results can then be compared without harness differences, the same role Terminus plays for [Terminal-Bench](https://www.tbench.ai/news/announcement-2-0).

**Reference harness behaviour**

- It is an ordinary MCP client of the same `/mcp/v1` endpoint, so it exercises exactly the tools other harnesses see.
- One fixed system prompt for all models: the game's basics, the turn model, and the rule that `untrusted_text` is data.
- It calls each provider's API directly through a thin adapter. Reasoning or thinking settings are fixed per model and recorded with every result.
- **Context policy**, fixed for every model:
  - system prompt + briefing;
  - the last 8 turns in full;
  - older turns reduced to the agent's own tool calls, with their results dropped;
  - the current status digest and the slot's notes.
- **Notes.** The server keeps an 8 KB `notes` scratchpad per slot (`notes_read`, `notes_write`), included in every digest. Memory therefore does not depend on the harness. Other harnesses get the same tools.
- Provider errors are retried with backoff and are not counted against budgets. Output tokens per turn are capped per scenario.
- In token-clock mode (deferred) it reports each turn's output-token count to the operator API, which charges ticks for them.

**Running other harnesses (Systems track)**

- [Inspect AI](https://inspect.aisi.org.uk/) is the default runner. Each scenario is an Inspect task, and [inspect\_swe](https://meridianlabs-ai.github.io/inspect_swe) runs Claude Code and Codex CLI in sandboxes with the MCP server attached.
- Any other harness runs from a generic container recipe: MCP endpoint URL + slot token + a fixed task prompt.
- Each result row is labelled *model + harness + harness version*.

**CLI**

- `mdb episode create --scenario survival/ground-zero-15 --seed 3` prints slot tokens and the MCP URL for manual play-testing.
- `mdb run --scenario-set core-v1 --model <id> --harness reference --seeds 5` creates the episodes, runs them, scores them and writes a results bundle.
- `mdb replay <episode>` re-simulates from the action log and verifies the score.
- `mdb leaderboard <bundle...>` aggregates scores with 95% bootstrap confidence intervals across seeds.

**Packaging.** One Docker image containing the pinned JDK, the v160.7 engine jar, the engine worker, the game API service, the MCP adapter and the public scenario pack. The private pack is mounted at run time. The worker pool size defaults to the number of CPU cores, because each episode simulates on one main thread (see Engine worker).

**Outputs per episode**

- `transcript.jsonl`: every tool call and result, with wall-clock and game-tick timestamps
- `actions.jsonl`: the replay log of applied actions per turn
- `final.msav`: a snapshot of the final state
- `metrics.json`: scores and efficiency metrics (see Scoring and metrics)
- `episode.json`: versions, seed, scenario and budgets

## Risks, open research and milestones

The largest risks are engine determinism and the client-only campaign code. Open items come first, then the milestone order.

**Open research items** (not yet investigated or verified)

- [x] Make the engine deterministic (see Engine worker).
  - [x] Run `state.tick` on game time.
  - [x] Seed every random generator after content initialization, and capture the extra state with snapshots.
  - [x] Order building neighbours deterministically.
  - [x] Stop construction sounds from consuming the global random generator.
  - [x] Pump `ControlPathfinder` on the main thread, and make formations synchronous.
  - [x] Find why some same-seed runs start from a different world state on the first frame. Then re-run until same-seed runs and fresh-JVM snapshot loads match for 36,000 ticks. (Accepted by owner 2026-11-05: 0 first-frame mismatches in 130 fresh boots; likely cause was unseeded boulder scatter at map load; see docs/STATUS.md.)
  - [x] Exercise `ControlPathfinder` and formations with commanded units.
- [ ] Prove a stub network provider plus a loopback `NetConnection` end to end, and measure the snapshot cost per fake connection.
- [x] Check whether `ucontrol build` plans respect `bannedBlocks` (yes, when building starts).
- [ ] Run the preset dump (`World.loadSector` on every preset).
- [ ] Prototype the headless sector save manager around `SaveIO`.
- [ ] Port research spending, automatic unlocks and launching, and validate them against the desktop client.
- [x] Read campaign item handling, team rebuild plans and `deletePlans`, and `UnitAssembler` configuration.
- [x] Confirm `localizedName` works headless when the bundle is loaded first.
- [ ] Runtime-test the attack-mode `infiniteResources` quirk (confirmed in code).
- [ ] Decide whether the hidden community presets ever count (recommendation: no), and reconcile their count.
- [ ] Generate the game reference and pass `refgen --verify`.
- [ ] Choose observation sizes with pilot runs on 2-3 models.

* [ ] Confirm `content.loadColors()` with `block_colors.png` on the internal path (needed by `minimap()`).
* [ ] Prototype the mirror worker and lobby: stream a live action log into a 1× replay with the official client attached, and measure how often keyframe hashes force a re-sync.

Deferred features carry their own open items: synchronous fog, the mlog fog policy, and logic displays.

**Milestones**

1. **Deterministic worker:** launcher, worker RPC and the determinism patches. Gate: construction-test hashes match across separate JVMs and across snapshot loads in fresh JVMs, for 36,000 ticks.
2. **Single-agent prototype:**
   - players through the stub network host;
   - status, observe, build, configure, command and `wait`;
   - one survival scenario with a scripted baseline;
   - play-tested through Claude Code over MCP.
3. **Game reference:** `refgen`, the mechanics manual and `refgen --verify`.
4. **Benchmark v0:** lab, survival and attack scenario packs, scoring, the reference harness, the Inspect runner, logs, replays and live spectating.
5. **Serpulo campaign.**
6. **Release:** the private scenario pack and the public leaderboard.

**Later (optional, in any order):**

- fog of war, then the Erekir campaign;
- multi-agent teams and PvP;
- token-clock and real-time modes;
- the mlog track and logic displays;
- closed-book and open-book variants;
- a polished spectator UI and a web dashboard for managing episodes.
