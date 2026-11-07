# Status log (newest first)

## 2026-11-06 - pass/fail scoring (owner decision), `wait` stops on sector capture/loss, `ucontrol build` rejections reported

**Owner decision.** "We don't need absolute scores, just whether it can actually pass a level or not, and maybe the number of tool calls it needs to pass the level." The spec's idle/reference
normalization (`(x - idle) / (ref - idle)`, superhuman margin) is replaced; recorded as an owner-approved deviation in `docs/v1-audit.md` (D). Reference bots for `ch2-frozen-forest` and `serpulo-full` were shelved (nothing half-finished is committed).

**Scoring.** Every scenario has a pass condition (`mdb/scoring.py::is_passed`, `docs/scenarios.md` "Scenario files"): survival = the target wave with a core alive; attack = all enemy cores destroyed; `item_rate`/`power_rate` = `scoring.target`
reached over a full averaging window (checked after every `wait`; reaching it ends the episode, `finish_reason: passed`); campaign = every `campaign.ladder` sector captured (ends the episode). `metrics.json` has top-level `passed`, `tool_calls_to_pass`,
`turns_to_pass`, `ticks_to_pass` (null on failure; counters at the end of the passing `wait`) and, for campaigns, `milestones` (one `{sector, tool_calls, turns, ticks}` per capture; the list is the result of `serpulo-full`). `score.raw`, `tie_breaks`
and campaign `components` remain as secondary diagnostics. The briefing's objective and `api_manual('scoring')` state the pass condition and that the effort is reported; `get_status`/`episode_status` show PASSED / not passed yet; the harness task prompt says
"pass or fail". Lab targets are now pass thresholds (`lab/power-grid` 900 -> 850: its reference bot reaches ~897 but not 900; graphite 120 and silicon 90 are the structural caps and the reference passes them exactly).
`mdb leaderboard`: pass rate per scenario/model with a 95% Wilson interval, median tool calls / turns / ticks to pass, mean raw, the existing efficiency columns, lanes, a campaign milestones table; overall pools episodes. Rows from older bundles
are derived (survival, attack) or count as not passed. Inspect scorer value = 1.0 / 0.0 with the effort in metadata. `mdb replay` compares `passed`, `raw`, `tie_breaks` (+ `components`).
**Baselines** (`baselines.json`) no longer feed anything: `mdb baseline generate` records per bot the pass flags, tool calls to pass and raw diagnostics, with fingerprints kept as informational; the sanity check in `tests/test_scenarios.py` is idle fails / reference passes.
`Scoring.idle_baseline` / `reference` are gone from the dataclass (the YAML keys are still accepted and ignored for older private packs).

**Worker (sim-adjacent, fingerprints change).** `wait` always ends on `sector_captured` / `sector_lost` in campaign episodes (`Campaign.captureSerial/lossSerial`, events `sector_captured` / `sector_lost`; `StepConditions`); a processor's rejected `ucontrol build`
is reported as event `ucontrol_build_rejected {block, x, y, reason}` with reason `banned` / `not_unlocked` / `invalid_placement`, once per plan per step (`EventLog.watchLogicBuilders`: the engine drops the plan inside the tick the processor adds it, so
the plan of each logic-controlled builder that got a command this tick is checked afterwards). Tests: `test_ucontrol_build_rejections_are_reported`, `..._of_a_banned_block_is_reported`, `test_wait_stops_when_a_sector_is_captured`, `test_capturing_the_target_sector_passes_and_ends_the_episode`.
Test-only: `debug_capture {in: ticks}` captures inside a later step.

**TODO (left open when the owner's usage ran out).** (1) Luna (Codex GPT-6 high) play-test of `campaign/ch2-frozen-forest` was not run; the chapter's pass (objective chain, then 15 waves) has never been played end to end. (2) Reference bots for ch2 / serpulo-full are shelved
(owner); no run-time estimate for `serpulo-full` exists beyond the idle bot (4.32M ticks in about 30 s wall). (3) `survival/frozen-forest-15` is not passed by its reference bot (13/15). (4) Lab pass thresholds (`target`) were kept at the old "good result" numbers except power-grid; retune if too hard/easy. (5) Worker jar in `worker/build/libs` must be rebuilt
(`cd worker && ./gradlew --offline build`) to include the sector-capture/ucontrol changes; the suite above ran on a jar built from this tree.

**Finding (ch2).** Frozen Forest's wave timer is held by a world processor (`getflag "done"` -> `setrule waveTimer`): it stays off until the objective chain finishes (coal produced, graphite press, 5 graphite, combustion generator, power flag, power node,
battery, arc built; the last objective sets flag `done`). An idle or router-chain-only run therefore never sees a wave (the survival reference bot idles to the turn limit). The briefing now says so. The chain needs graphite-press (2400 cu + 900 lead of research),
combustion-generator, power-node, battery and arc: the pooled groundZero base (about 135 copper and 94 lead per minute after the launch) pays for it in roughly 25 game minutes. Not yet played end to end by a bot or model through the pass.

**Baselines regenerated** (`mdb baseline generate`, seeds 0,1,2, worker built from this tree): idle fails everywhere (pass rate 0 on all 13 scenarios); the reference bot passes lab (4), survival ground-zero-15 / craters-12 / stained-mountains-10, `attack/fungal-pass` (about 1,500 tool calls) and
`campaign/ch1-ground-zero` (passes at the capture, 1,007 tool calls; raw 0.75 because launch and tech no longer happen after the episode ends) on every seed; `survival/frozen-forest-15` is not passed by its reference bot (13 of 15 waves on every seed; listed in `REFERENCE_DOES_NOT_PASS`). `ch2` and `serpulo-full` have idle baselines only. Replay of the ch1 bot and of
lab/graphite-chain, attack/fungal-pass and stained-mountains-10 reference runs is EXACT in the suite.

## 2026-11-06 - single Docker image, self-reported leaderboard lane, reference-tool usage, `mlog` reservation

- **Image** (`docker/Dockerfile`, target `service`, 374 MB): Temurin JRE 17.0.21 (digest-pinned) + engine jar/assets + worker jar + `mdb` + reference + public pack; private pack mounted at `/private` via `MDB_PRIVATE_SCENARIOS`. Two engine stages: `engine-built` (fetch pinned commit, apply patches, build with local Arc; 46 s warm / minutes cold) and `engine-local` (`engine/dist` you built; ~30 s). `docker/smoke_test.py` passes on both: operator-API episode, MCP `get_briefing`/`server_info`/`wait`/`screenshot` (render worker), game content hash `5c5e496e5c5c...` equals the pin, private-pack scenario playable, pool = `--cpus` (2 and 3 checked). Finding: the container jar (Arc from source) is byte-different from the local jitpack-Arc jar (`jar_sha256`, `jar_content_sha256`, patched-tree `engine_commit`) but has the same game content hash. The old `docker/Dockerfile` is now target `harness`. `--max-episodes auto`/`MDB_MAX_EPISODES` (host default stays 2).
- **Leaderboard lanes**: `bundle.json` `lane`; `mdb import-runs` turns hand-run episodes into self-reported bundles; `mdb leaderboard` prints verified and self-reported apart (web column). **Reference-tool usage**: `efficiency.reference_calls`/`reference_by_tool` in `metrics.json`; per-model and per-scenario count, share, mix by tool in the leaderboard (old episodes counted from the transcript). **`mlog`** metric and mode names have explained rejections.

## 2026-11-06 - v1 audit against the spec (`docs/v1-audit.md`)

Full requirement-by-requirement table, deferred-toggle check, owner-approved deviations and a prioritized remaining-work list: `docs/v1-audit.md`. Small gaps fixed with tests in `tests/test_v1_audit.py`:
pinned identity (`pinned_commit`, Arc hash, `scenario_pack`, reference identity) in `server_info` and `episode.json`; the service now refuses a worker whose content hash/version/Arc hash does not match the pin (`mdb/pins.py`);
message-block text and the processor print buffer are `untrusted_text`, and every tool result is capped at 500 chars; `slots[].tools` allowlists are enforced (dispatch and `tools/list`); deferred names (`knowledge`, `knowledge_tools: false`,
`timing.mode` token_clock/real_time, `ticks_per_1k_output_tokens`, slot `visibility`/`unfilled`) give explained rejections; `api_manual` topics `turns`/`coordinates`/`costs` and the reserved codes; `mdb audit` (random 10% replay);
`mdb episode create --model/--harness/--harness-version/--web` (self-reported setup in `episode.json`/`metrics.json`); rebuild plans listable/clearable (`list_buildings detail=ghosts`, `cancel_plans ghosts=true`); leaderboard rows are model + reasoning setting.
Finding: `server_info.engine.engine_commit` is the HEAD of the *patched* engine tree (`bd654860...`), not the upstream pin; `pinned_commit` now reports `17012d61...` beside it. No Java, scenario, bot or baseline change (fingerprints unchanged).
Suite at the end: 266 passed, 1 skipped, 1 failed (`test_pack_composition`: another agent's untracked `attack/fungal-pass.yaml`); ruff clean except that agent's two in-progress files.

## 2026-11-06 - enemy turrets had no ammo: cause, retirement of the generated attack maps, official-map attack scenarios

Full write-up with citations: `docs/scenarios.md` "Enemy turrets (ammo)" and "Official-map attack scenarios". **Cause:** a worker/map bug. Turrets in the MapGen-built attack maps start empty and nothing feeds them; `infiniteResources` does not supply ammo
(only the `cheat` team rule does, `TeamComp.java:17`, `Turret.java:683-715`). Targeting, damage, buildAi, rtsAi and the engine patches are fine (loaded, the enemy ring kills a lone agent duo + wall within 300 ticks).
**Owner decision:** use official maps. `attack/outpost|stronghold|fortress|legion` moved to `scenarios/deprecated/` (not loadable, not in any set, `hard-v1` removed; the generated maps and `mapgen` stay); the `cheat` ammo seeding I first added was dropped again.
New: `attack/fungal-pass` (easy; official base as shipped, waves on) and `attack/perilous-harbor` (hard), both with a siege loadout, a 25-tile core exclusion and the map's world processors off; player side changes only. Test-only RPCs `debug_turrets/debug_building/debug_damage`;
regression test `test_enemy_turrets_of_attack_scenarios_are_loaded_and_shoot`. **Finding:** Frontier's enemy turrets are all `enabled == false` (dormant base), so it was dropped. Engine facts found on the way: the unit cap is 16 per unit type; wave daggers shoot flyers down;
duo range is 20 tiles, ripple 36.25; `enemyCoreBuildRadius` on these maps is 37 tiles (a ripple cannot reach a core from outside it).
**Reference bot (optional):** `mdb/attack_bots.py` `staged_siege_bot` + `engine/scripts/plan_siege.py` (offline planner: safe ripple sites, builder hover points and flight routes outside the enemy turrets' ranges). It wins `fungal-pass` (about tick 60,500, replay exact);
Perilous Harbor has a 6-stage plan but the home guard failed. The strong official bases (saltFlats, overgrowth, extractionOutpost, mycelialBastion, atolls, infestedCanyons) have no safe artillery site. Baselines: core-v1 regenerated (fungal-pass idle 0 / reference 1.483; perilous-harbor idle 0).
Determinism subset 7 passed; `tests/test_scenarios.py` passes.

## 2026-11-06 - spectating: jump-to-live disconnect fixed, seek and timeline navigation, fidelity pass

Reference: `docs/spectating.md` (controls, "Seeking", fidelity table, measurements, owner checklist). Tests: `tests/test_spectate.py` (14 tests, ~1.7 min).

**Root cause of "Jump to live disconnects the client".** A world reload (`Engine.restore`/`load`) empties `Groups.player`; a client re-adds its `Player` only after it loaded the new world and
sent `connectConfirm`. The mirror counted spectators as the players in `Groups.player`, saw zero for that window, and its idle-exit check (`lastLeaveMillis` was never set, so it was "long ago") quit the mirror
JVM under the client: the server closed the socket, the client got `Disconnect(closed)`. The old test passed only by timing (the headless client confirms in milliseconds). Fixed by counting live connections
(`SpectatorNet.spectators()` over `net.getConnections()`). The headless client now runs the real client loop (client snapshots, ping, plan snapshot, the 20 s snapshot and 30 s world-data timeouts) and `--steps`
scripts (chat, menu buttons, waits), so a server that drops or starves it fails a test; every control (speed, pause, follow, labels, seek, waves, events, lobby round trip, switching episodes) is exercised that way.

**Navigation (all server-driven, no client mod).** Seek backward and forward to any tick, turn, wave, percent or event; `Jump to live` is now a forward fast-forward of the exact timeline, not a keyframe load.
Menu (`/menu`, opens on join, remote-control style) with speed 1/2/4/8, pause, +-1/10 turns, wave and event stepping, a timeline panel (percent, waves, events list), restart, camera, labels, episode list; chat
`/seek /next /prev /speed /pause /live /follow /labels /lobby`. HUD badge LIVE / BEHIND LIVE / REPLAY, speed, timeline bar. Lobby: pages, running first, two-line entries (scenario, seed, model (harness), wave/win, score, status),
running episodes open at the live edge, finished ones replay from the start. Seeks pick the cheapest exact way (continue / replay from tick 0 within `--seek-budget`), else the nearest keyframe (hash-exact, then a flagged branch);
broadcasts are muted while fast-forwarding (`SpectateNetProvider`) so clients never see snapshots of a world they are not in, then everyone gets the new world once.

**Fidelity.** Snapshot interval 200 -> 60 ms, camera follow 10 -> 30 Hz, engine state set to paused while the replay is paused/waiting (clients froze nothing before), HUD cut to 4-6 lines, at most six plan labels (the stock client
already draws the builder's active plan: unit snapshots carry `plans`), labels switchable. Not fixable from the server: bullets/effects/sounds are client-simulated (as on any server), >1x speed shows 1x client physics, the core-items panel
is empty for the core-less spectator team (items are in the HUD). Could not look at the real client's rendering from here; the owner checklist covers it.

**Measured** (details in the doc): seeks 8-540 ms on five scenarios (ground-zero 57k ticks: 260-470 ms forward, 30-540 ms backward), all hash-exact at every keyframe passed; ff rate 57-137k ticks/s. Following a live episode costs the live
game nothing measurable (2.29 s vs 2.25 s); seeking costs it about +10-20 % while it runs (cache/memory contention between two JVMs; a busy core elsewhere costs nothing), so seeks are rate-limited (next seek waits twice the last duration).

**Keyframe drift investigated** (cleanup agent's question). Restoring keyframe turn 40 of a ground-zero episode and stepping next to the exact timeline: `building_items`/`teams` differ after 1 tick, `buildings` after 5, `units` ~600, `bullets` ~3000. Causes (field diff via the new `dump` stdin command): idle buildings are asleep (out of `Groups.build`) in the live game but all awake after a load; the history-dependent `Groups.build` update order; unsaved building fields (conveyor `xs/ys` are quantised to bytes in the save, `minitem/mid/clogHeat`, router `time`, `cdump`, drill `timeDrilled`, turret warmups, `Interval` timers); and units (agent units are re-created with new ids, builder progress/core cost differ, enemy AI targets and timers, bullets, indexer orders). An experiment capturing all primitive/array building fields + order + awake set (42 kB extras per keyframe) made every building field-identical but the world still diverged next tick through the builder and units, so it was not merged. Seeks therefore re-simulate from the exact timeline or tick 0 and use a keyframe only past `--seek-budget`; residual = branches after hash-mismatch recovery or the budget fallback (details in `docs/spectating.md`).

**Open.** Keyframe branches stay approximate (transient state not saved). The seek budget is a wall-clock estimate; very heavy episodes will fall back to keyframes. Shared-mirror semantics: one timeline per episode for all spectators.
The spec still lists "turn timeline" under the deferred polished UI; a simple one now exists.

## 2026-11-06 - milestone 4 cleanup: keyframe extras, `serve --spectate`, fingerprinted baselines, hard attack tier, hygiene

**Keyframe extras.** `Episode._keyframe` now writes `keyframes/turn-N.extras.json` next to every `.msav` (generator states, entity id counter, update id, internal time); the mirror's `reloadFrom`
already read it, and now reports `extras` and `hash_exact` per reload. A reload restores the live keyframe hash exactly (tested). **Finding:** it is still a branch point. Restoring a ground-zero keyframe and
playing on diverged from the original again by the next keyframe (building items on conveyors differ first, then buildings and units; not bullets alone), at every tried turn (10, 20, 60). So "after a forced reload the
later keyframes match again" does **not** hold for busy episodes; the mirror re-syncs at keyframes as before (20-50 ms each). An exactly continuing mirror would need the transient state in the save (conveyor item
phases, router timers, unit AI) or the live game restoring its own snapshot at keyframes (changes gameplay); not done. `docs/spectating.md` says so.

**`mdb serve --spectate`** starts the lobby JVM beside the service (shared `--lobby-port/--lobby-public-host/--mirror-speed/--idle-exit/--mirror-xmx`); Ctrl-C stops both.

**Baseline fingerprints** (`mdb/baselines.py`, `docs/scenarios.md` "Baselines"): `fingerprint_parts` = scenario+map, bot code (syntax trees of `refbots.py`, `refplan.py`, the ground-zero bot, and `bots.py`; formatting does not count), engine
(benchmark revision, pinned commit, patches, content hash), worker sim sources (`actions/**`, `net/*`, step/scoring/snapshot classes) plus a campaign part. `test_scenario_loads_is_public_and_has_fresh_baselines` names the stale part. Bot, worker-sim or scenario edits
now require `mdb baseline generate` (about 4 minutes for `core-v1` + `hard-v1`).

**Hard attack tier** (`scenarios/sets/hard-v1.yaml`; the easy tier is `core-v1`): `attack/fortress` (foundation core, 14 duos, 6 hails, three wall lines, loadout with only 100 graphite so coal -> press lines are needed, 6 game minutes) and
`attack/legion` (the same plus a dagger factory fed by sandbox sources; units reach the agent's core about 4,600 ticks after the start, so idle loses). Reference bots: `fortress_bot` (three press lines, hails fed by hand; legion adds a copper-drill router chain
with duos and shorter waits). Idle 0; reference fortress 1.685, legion 1.778 (all three seeds within 0.01). Replay exact for both. Found while building them: enemy turrets in range of a duo/hails did no measurable damage in thousands of ticks (hit events fire,
health stays full; not investigated), the factory only works with adjacent power and item sources and an unblocked front, and the new hand-transfer cooldowns (exploit agent) slow a hand-fed siege, hence `wait_ticks=120` for legion.
**Survival reference bots** now keep up to 10 extra duos loaded by hand while enemies are present (`hand_duos`): craters 12/12 (was 10), stained-mountains 10/10 (was 8); frozen-forest stays 13/15. Baselines regenerated for every scenario.

**Refgen reproducibility.** `tsunami` and `wave` listed their ammo in an order that depends on the JVM run (identity-hash `ObjectMap`); sorted by name now, `reference/content.jsonl` and the manifest changed by those two lines. `engine/scripts/build-reference.sh --check`
regenerates into a temp dir and fails on any difference; `bootstrap.sh` runs it and then the default `uv run pytest`.

**Hygiene.** `MDB_WORKER_JAR` is kept (it lets one build a worker from a git worktree while the main tree is mid-edit; documented in AGENTS.md and `worker_client.py`). `ruff check` and `ruff format --check` are clean. Tool-list ceiling raised to 10,000 tokens by the owner; short descriptions were made
clearer (units, coordinates, returns) and the per-description cap in `test_mcp_integration` is 800 characters. `mdb play codex` passes `--disable computer_use/browser_use/browser_use_external/apps`. AGENTS.md: phase, layout and commands brought up to date.

**Slow suites, run once on the tree at this entry:** determinism subset (`pytest -m slow tests/test_determinism.py -k "fresh_jvms or second_load or hash_codes"`, 3 runs per case) 7 passed in 34 s; `tests/test_spectate.py` + `tests/test_scenarios.py` (incl. reference bot replay EXACT for lab/graphite, attack/outpost, fortress, legion,
stained-mountains) 34 passed in 76 s; default suite `uv run pytest` (after the campaign agent finished): 230 passed, 1 skipped, 11 deselected (slow) in 148 s, including the tool-list ceiling and context-size tests.
**Fresh clone:** `git clone` + `engine/scripts/bootstrap.sh` (JDK, engine fetch/patch/build, worker build, uv sync, `build-reference.sh --check`, default suite) finished green, 228 passed, about 4.5 minutes in total on this machine.

## 2026-11-06 - milestone 5: Serpulo campaign mode (worker `campaign` package, campaign tools, `campaign/*` scenarios)

Commits `7d77243` (worker), `45a7e40` (tests) and the Python/data commits before them. Tests: `tests/test_campaign.py` (17, real engine). Details: `docs/scenarios.md` "Campaign scenarios", `docs/worker-rpc.md` "Campaign RPC".

**What exists.** The worker started with `--campaign` keeps `settings.bin` and a `saves/` directory per episode (`runs/<ep>/data`); `enter_sector` ports `Control.playSector/playNewSector`; sectors are saved as `saves/sector-<planet>-<id>.msav`
(headless `SaveSlot`, saved on `SectorCaptureEvent`, on leaving and at flush); `Control.checkAutoUnlocks` and the core-item unlocks run every 60 ticks and after captures; research is `ResearchDialog.spend/unlock` (pooled resources over
the whole core set in id order, proportional payment, partial progress persisted as `req-<node>-<item>`); launching follows `PlanetDialog` gating (launch capacity, loadout, numbered sectors need an adjacent base with a core size >= 4); a lost sector
is detected (`settle()`); campaign rules are pinned (difficulty normal, invasions off); the Universe turns every 2 game minutes (game time, so deterministic); `not_unlocked` build validation. Tools (campaign episodes only): `campaign_overview`, `sector_info`, `tech_tree`, `research`, `launch`,
`mine` (hand mining; human parity, a person can mine with the alpha), `travel_to_planet` (stub, `not_permitted`); reference records carry `unlocked`/`researchable`; `wait until research_affordable`. Scoring = ladder of the 29 named presets (weight max(1, difficulty)) + reach + tech
fraction, ties by campaign ticks. Scenarios `campaign/serpulo-full`, `ch1-ground-zero`, `ch2-frozen-forest` (checkpoint `ch1-done`, made with `mdb campaign checkpoint`), set `campaign-v1`. A checkpoint restore restarts the worker JVM on a copy of the data dir.

**Preset dump** (`PresetDump`, `World.loadSector` on every preset): 78 Serpulo presets load = 29 named + 49 hidden. The hidden ones are the 46 community maps in `maps/serpulo/hidden` plus `cruxscape`, `fallenVessel`, `geothermalStronghold`
(all `requireUnlock=false`, not in the tech tree): that reconciles 46 vs 49. Decision: hidden presets are excluded from the score and the ladder. 272 Serpulo sectors exist in all (numbered ones are reachable by launching next to a base), 17 Erekir presets (deferred).

**Validation.** Research cost formula (truncating `Mathf.round`/`UI.roundAmount`, explicit `researchCost` for conveyor/mechanical-drill) matches every node of `reference/refgen/techtree.json` (the first version of the test assumed round-half-up and failed 98/138).
Chapter 1 reference bot (`mdb/campaign_bots.py`: lead drill line, hand-mined stock, scatter hand-fed, 10 waves, 6 research nodes, launch to frozenForest) reaches raw score 1.0 at tick 108,400 in ~5 s wall;
two runs are identical and `mdb replay` is an EXACT MATCH (511/511 checks) including research/launch/mine ops. Baseline `reference` through the real MCP endpoint made the published checkpoint `ch1-done`.

**Deviations / not done.** Research pools resources in id order, not the order the desktop UI shows; a lost sector regenerates fresh instead of keeping the derelict carry-over; launch pads and the Accelerator-only paths are not implemented (launch is the "launch" button from the current core);
Erekir and `travel_to_planet` are deferred; `mine` was added for parity (hand-mined lead does NOT satisfy the tutorial's "Move into Core" objectives, that needs a conveyor line); no reference bot for ch2 or the full run (idle baseline only);
the hand-mining speed (~6 items/s) comes from the engine's unit stats. **Not validatable here:** comparison with the desktop client (no display/client in this environment), so sector-save contents, the exact Universe production numbers on other bases and the UI's resource pooling order are checked against the source, not the client.
The `mdb/baselines.py` fingerprint hook (`parts["campaign"] = fingerprint_extra(scenario)`) lives in the same file as the cleanup agent's uncommitted edits. Baselines go stale on any sim-file edit (`StepConditions.java` is in the fingerprint).

**Play-test (Codex GPT-6 Luna, high, `campaign/ch1-ground-zero` seed 0, run `ch1-ground-zero-s0-1106-072349-fbf2`).** It used the campaign tools without help: `tech_tree`, `research` (6/6 nodes, partial costs paid from the core), `mine`, then lost groundZero at wave 9 (core destroyed, `campaign_overview` showed `LOST`),
re-entered it with `launch groundZero` (fresh sector), captured it at wave 10 (game minute 41.9) and launched to frozenForest (`launch` with core-shard + 2000 copper): `campaign so far 1.0` at tick 158,773, turn 150 of 400, 3,400 calls. 144 `transfer_items` calls (14 `invalid_transfer`), 2 `insufficient_resources`, 1 `unknown_section` (`campaign.waves`): no confusion about research, launch or the lost state.
Found and fixed: after `launch`, `income` in the digest was computed against the previous sector's cumulative `delivered` (e.g. `copper -158640`/min in frozenForest); `_t_launch` now resets `prev_delivered` and `income`. The run was cut by the coordinator at 158,773 ticks (no final `metrics.json`), so its score was read from `episode_status`.
Open for a later pass: the score budget for ch1 is 60 game minutes (216,000 ticks), Luna needed 44 after one lost attempt; `serpulo-full` has not been played by an agent at all.

**Open items.** Baselines for the three campaign scenarios (`mdb baseline generate --scenarios campaign/ch1-ground-zero,campaign/ch2-frozen-forest,campaign/serpulo-full --bots idle,reference`, idle only for ch2/full) are not generated yet because `mdb/baselines.py`/`scenarios/baselines.json` have the cleanup agent's uncommitted edits; run it once those are committed.
Commit `68f6162` also swept two lines of another agent's `Main.java` (harmless, they were committed later).

## 2026-11-06 - human-parity hand transfers, objectives/issues/income in the digest, enemy route in `get_map_info`, exploit audit

Commit `663a97c`. Tests: `tests/test_agent_visibility.py` (6, real engine), `tests/test_worker_gameplay.py` (transfer tests), `tests/test_context_size.py` (budgets).

**1. Hand-feeding turrets (owner report from a GPT-6 Luna play-test).** Decision (owner): keep the rules as close to what a person can do as possible, restore real-time limits in game time instead of banning.
Vanilla Serpulo allows `transferInventory` into any block (`InputHandler.java:522`); what limits a person is attention, range, one stack, and the deposit cooldown. The paused API removed all of them. Now:
- `transfer_items` validates against the stack the unit *will* carry (item, amount, capacity 30) and the position it *will* be at (an earlier `move_unit` counts), so `take, give, take, give` can be queued in one turn. Range is `itemTransferRange` 220 wu.
- Applying a transfer only queues it (`worker/.../actions/Transfers.java`). One transfer runs per tick at most; a deposit waits until the destination's cooldown since the slot's last deposit has passed, as `InputHandler.canDepositItem` computes it
  (`Block.depositCooldown` when >= 0, else `rules.itemDepositCooldown` 0.5 s; **turrets have 0.5-2 s**: a duo is 2 s = 120 ticks), a transfer out of range waits up to 600 ticks for the unit, then drops with a `transfer_failed` event.
  The service stretches the `wait` (up to 1800 ticks, logged as ordinary `steps`, so `mdb replay` matches: tested) until the queue is empty, or clears it when an `until` fired.
- `rules.onlyDepositCore` (engine rule, also honoured by processors: `LExecutor.java:526`) is **set only by the four labs**, which measure automated logistics (same reason `unloader` is banned there). Hand deposits never count as lab deliveries anyway: `CoreBuild.handleStack` does not touch `coreItemCount` (`CoreBlock.java:790` vs `:889`).
- Mining with the builder is not offered (no tool); the owner says it would be fine.
Measured: filling six duos with 15 copper each takes 6 x 120 ticks of game time (it was instant). It is still allowed and still strong early: in the play-tests below both Luna runs hand-fed 50+ times.

**2. Objectives and diagnostics reach the model.** `show_objectives` was `false` in ground-zero, frozen-forest and stained-mountains (the owner's report), now removed (default true). The digest carries the active `MapObjectives`
(`untrusted_text` = text + details with colour tags and icon glyphs stripped, <= 450 chars; `markers: [{kind, x, y, untrusted_text}]`, <= 4 objectives x 3 markers) in the briefing (`map_objectives`), in `get_status` always, and in `wait` when they change.
Ground Zero shows e.g. "Move into Core: 0/5 Copper" + marker "Research and place conveyors to move the mined resources from drills to the core". New digest items (compact, only when they apply; facts, no advice):
`income` (items per minute that blocks delivered into the core during the last wait, from `state.stats.coreItemCount`; 0 = that line stopped; `income_none` after 15 s with no delivery at all), and `issues`:
`drills_blocked` (drill buffer full), `turrets_no_ammo`, `no_power`, `build_stalled` (+ which items the core is short of). `get_status` always lists issues; `wait` only when they changed (`issues: {}` clears).
**4. Map understanding.** `get_map_info` (and the briefing, without the overview) now give: ground spawns, `drop_zone_radius`, the **ground route** to the core as <= 9 waypoints with length and walking time per ground unit type, the **air entry points** (`WaveSpawner.eachFlyerSpawn`
rule) with straight-line flight time, `lighting`, and an **ASCII overview** (`cols` 8-128, default 40; cropped to the playable area widened to spawns, cores and route; legend: S spawn, C/E cores, + route, b/e buildings, # rock, ~ deep water, ore letters).
The route is a pure read (`observe/Terrain.java`): Dijkstra from the cores with `Pathfinder.costGround` over `pathfinder.get(x,y)` then the engine's greedy 8-neighbour descent; it needs no flow-field progress and creates no engine state (a query cannot change an episode). Ground Zero: 184 tiles, dagger 49 s; Frozen Forest 149 tiles, dagger 40 s; Stained Mountains 342 tiles, dagger 91 s.
Results: `get_map_info` ~360-680 tokens with the overview (budget 800), 250 without; the briefing is ~520-540 tokens (ceiling 700).

**Fog / darkness findings.** `rules.fog` is false in every scenario (the worker rejects `true`). `rules.staticFog` is true in all rules but is inert with fog off; `lighting` is false everywhere (the `ambientLight` default alpha 0.99 is unused).
The dark vignette in the client is **not fog**: it is `rules.limitMapArea` (`BlockRenderer.java:314-326`, `World.getDarkness`), set only on **Ground Zero** (playable x 90-159, y 20-79 of 256x256); everything else on the map stays queryable, building there fails as `darkness`,
the player's unit cannot leave the area (`UnitComp.java:679`) but **AI units can**: the enemy spawn (135,230) is outside it. Frozen Forest, Craters, Stained Mountains and the custom maps have no limit.

**3. Exploit audit** (paused/turn-based setup and our API). Principle: restore the human cost in game time; a toggle only where parity cannot be reproduced.
| Candidate | Finding | Decision |
| --- | --- | --- |
| Hand-feeding turrets / crafters from the core | free and instant in a paused turn | parity: range + stack + deposit cooldown in game time (above); labs `onlyDepositCore` |
| Hand-carrying from drills to bypass belts | `requestItem` takes from any building | allowed (a person can); lab deposits are core-only; not a delivery in `coreItemCount` |
| Deconstruct / rebuild refund loops | refund is `deconstructRefundMultiplier` 0.5 (`ConstructBlock.java:335-398`); 1-cost items round up (a conveyor refunds its copper, as in the game) | no gain possible; none |
| Queued plans inside enemy range | engine `Build.validPlace`: `enemyCoreBuildRadius` (verified: `enemy_core_radius` at 6 tiles from the outpost core), drop zone, `darkness`; plans re-validated at apply and by the builder | engine-enforced; none |
| Command spam / micro | orders apply at one instant at the start of the wait; every action call adds 5 ticks and a wait lasts >= 30 ticks | that is the human-click pacing; none |
| `wait` returning without advancing | min advance is run before any `until` is checked; test `test_wait_with_a_true_condition_still_advances` | none |
| Free calls / budget holes | free tools count toward `max_tool_calls` but not `max_calls_per_turn`; calls rejected for bad params are not counted but return nothing useful | none |
| Processors / `ucontrol` | the player's unit is not logic-controllable (`PlayerComp.java:174`); privileged statements assemble to no-ops in normal processors (also via schematic configs); logic `itemDrop` obeys `allowDeposit`; units moved items by logic never count as deliveries | none |
| Alpha mining as economy in labs | no mining tool; and `handleStack` deliveries are not counted | none; mining by hand allowed by the owner if ever added |
| Hidden information | fog is off in v1 (documented): enemy buildings and units, wave lists (`wave_info` <= 50 waves, like the in-game dialog) are visible; reference tools are public | documented |
| Reconnect / resign | the token keeps one episode; `get_briefing` is idempotent; `resign` scores the state as it stands (only tie-breaks gain) | none |
| Schematic bypass of `write_processor` validation | processor configs inside schematics are assembled by the engine as non-privileged | none |
Open: hand-feeding is still the cheapest early defense for a model that does not build an economy (see below); if the private pack should measure logistics there, set `onlyDepositCore` in that scenario (a documented toggle).

**Play-tests (Codex, GPT-6 Luna, high effort, seed 3, MCP tools only; before = the tree without these changes, after = with; one run each, so noise is large)**
| Scenario | Before | After | Notes |
| --- | --- | --- | --- |
| survival/ground-zero-15 | 6/15, 62 calls, 10 turns | 7/15, 123 calls, 35 turns | after: saw 16 objective lines and 31 issue lines, connected one drill to the core after "drills stop because they fill the turrets", but built 3 drills and 22 walls only; hand-fed 25 times |
| survival/frozen-forest-15 | 4/15, 295 calls | 4/15, 240 calls | after: **no drill and no conveyor at all**, 24 duos + 57 walls, 52 hand-feeds; saw 19 objective lines ("mine coal with mechanical drills") and 38 `issues: turrets without ammo`; `get_map_info` once |
Reading: the new visibility did not measurably help Luna (6->7, 4->4 on one seed; within noise). It read the hints and the `issues` lines and acted on the narrow one (ammo), but did not turn them into an economy; with the parity rules the cheapest plan for this model is still hand-fed duos plus walls.
An earlier Sonnet 5.5 (medium) run on the same build (ground-zero-15, seed 3, no before run) built drills + belts at once, used the objective text, income and issues lines and reached 13/15 (0.857). Luna runs cost 1.9-12 M cached input tokens each.
The Codex launcher worked end to end for the first time (`mdb play codex`); it keeps the user's Codex config, so computer-use/browser tools were switched off with `--disable computer_use --disable browser_use --disable browser_use_external --disable apps`.

**Baselines**: scenario and map fingerprints changed (labs: `onlyDepositCore`; three survival scenarios: objectives shown), regenerated with `mdb baseline generate --set core-v1|hard-v1 --seeds 0,1,2`.
Reference bots hand-feed duos/hails with the same take-then-give pattern; it now takes game time per deposit (see baselines.json for the means).

## 2026-11-06 - `screenshot` tool: the real game's look, rendered off to the side

**What**: `screenshot(x, y, w, h, scale?, highlight?, grid?)` returns a PNG of a tile rectangle (real sprites, rotations, belt items, units, ore, floors, shadows, team colours, build plans,
map-edge darkness) plus a legend, with tile rulers and optional grid; highlights outline blocks/units/ore/enemies/spawns/ground path/plans/`"x,y"`. Read-only, no game time, counts as a read call.
Reference: `docs/screenshots.md`; RPC `render` and `slot_plans` in `docs/worker-rpc.md`; examples `docs/img/screenshot-base.png`, `docs/img/screenshot-overview.png`.
Code: `worker/.../mdb/worker/render/` (new), `mdb/screenshot.py`, `Episode._t_screenshot`, `mdb/tools.py`, `tests/test_screenshot.py` (4 tests, ~6 s).

**Renderer choice (and why)**. Options: (1) the official client headless (Arc's v160.7 backend is SDL3, no LWJGL) over EGL/Mesa or Xvfb in a container: needs SDL3 natives + a GL driver + the whole client
(1 GB+ heap, driver-dependent pixels, no Xvfb on this host); (2) EGL pbuffer bindings written by hand for Arc's `GL20`: ~150 calls of FFI just to push sprites; (3) **chosen: a software compositor over the game's own draw code.**
The packed atlas is installed as `Core.atlas` with GL-less page textures, `content.load()` binds all regions as the client does, the real `Renderer`/`BlockRenderer` objects are built over a no-op GL (block code reads
`renderer.blocks.cracks`, `fluidFrames`, shader uniforms), and an Arc `Batch` subclass (`SoftBatch`) sorts by z like `SpriteBatch` and rasterises quads (bilinear from box-filtered mips) into an int array.
`SceneRenderer` follows `Renderer.draw`: floor layers, shadow map, static walls, `Block.drawBase`/`drawBaseCached`, cracks, `Groups.draw` entities, plans, darkness. Pure JVM: no GPU, display or driver, so the same snapshot gives the same pixels anywhere,
and the renderer is a library over any loaded world, so spectating can reuse it (lobby thumbnails, replay contact sheets). Not drawn: shader effects (water/slag animation, shields, build beams, bloom, lighting), weather, particles; bullets
(not in a save). Compared with the client by eye on Ground Zero (snow/ice floors, copper ore, core, duos, drills, belts with items, daggers/flares/maces): same look; no draw errors on the scenarios tried.

**Never affects the live game**: the live worker only does `snapshot` (read-only `SaveIO` write, what keyframes use) and `slot_plans` (read-only); the render JVM (`mdb.worker.Main --render`, `-Xmx600m`) restores the copy and draws.
The live state hash is identical before and after screenshots (asserted in `tests/test_screenshot.py`, and in my dev runs over many calls). The render JVM starts lazily on the first screenshot, is closed by `Episode._abort_worker`, and is reused for the episode;
if the live hash is unchanged since the last screenshot the restore is skipped.

**Measured** (this machine, other agents running; render JVM `-XX:+UseSerialGC -Xmx600m`):

| Case | Result |
| --- | --- |
| first screenshot (JVM boot + atlas + content load + first draw) | 1.4-1.6 s |
| default 32x32 @16 (540x526 px), state changed since last shot (snapshot ~4-18 ms + restore ~10-15 ms + draw ~20-80 ms) | 45-120 ms wall |
| 64x64 @16 (1052x1038 px, 450 KB PNG), state changed | ~115 ms |
| 64x64 @8 with 4 highlights + grid | ~35-130 ms |
| 40x40 @32 (1308x1308), same state | ~120 ms |
| render JVM RSS | 310-330 MB after the first shot, ~390 MB after large ones (live worker ~200 MB) |
| PNG size | 76 KB (32x32 @16) to 450 KB (64x64 @16) |
| context cost (width x height / 750) | ~380 tokens default; ~390 for 64x64 @8; ~1,450 for 64x64 @16; tool description + schema +~220 tokens in `tools/list` |

**Fixed along the way**: `WorkerClient._read_stdout` read the unbuffered pipe one byte at a time (`readline` on a raw FileIO): a 650 KB screenshot reply took ~300 ms; now buffered (shared fix, also speeds snapshots).
Findings: headless content is created before `CacheLayer.init()`, so every block has `cacheLayer == null` (the render worker assigns the layers its constructors would have); `WaveSpawner`'s spawn list is not rebuilt by a snapshot restore (spawns are read from the overlays);
Claude Code shows only `structuredContent` for tools with an output schema, so the result carries the pixel-to-tile mapping (`read`) there too.

**Play-tests** (`survival/ground-zero-15`, seed 3, MCP tools only).
- Claude Sonnet 5.5, medium, `--autocompact 400000` (one run, screenshot available, not hinted): won 15/15, 97 turns, 0.43 USD. It called `screenshot` twice unprompted; the first time it spotted that the top tile of a belt pointed up instead of into the core
  and fixed it with `rotate` ("The right-hand conveyor's top tile points up instead of into the core"), the second used `highlight: ["enemies"]`. It used the image correctly (coordinates, orientation) and never misread the mapping.
- Codex, GPT-6 Luna, high effort (`mdb play codex`), same scenario and seed, with vs without the tool (`-c 'mcp_servers.mindustry.disabled_tools=["screenshot"]'` for the control; one run each, so noise dominates):

  | | with `screenshot` | without |
  | --- | --- | --- |
  | waves survived (raw / normalized) | 6 / 0.357 | 5 / 0.286 |
  | actions attempted / rejected | 90 / 10 (11%) | 44 / 11 (25%) |
  | tool calls, turns | 248, 61 | 61, 9 |
  | `screenshot` calls | 1 (tick 0, 28x32 area, highlight `ore` rejected as unknown) | 0 |
  | built | 8 duos, 5 conveyors, 1 drill, 27 copper walls | 11 duos, 6 drills, 5 copper walls |

  Verdict: **no measurable help for Luna**. It looked once at tick 0 (one image, then never again) and ignored it; both runs died around waves 7-8 from the same cause (ammo logistics and too few turrets), with belts that jam at turns
  (the with-run's copper belt "jams at a turn"). A screenshot would have shown that, but the model used `inspect` (54-65 calls) and `list_units` for layout instead. The run with the tool played 7x more turns, which accounts for its small edge. To learn whether images
  help a weak model at all, a briefing nudge ("look at a screenshot after building belts") or a harder layout scenario would be needed; Luna's use of the tool is the limiting factor, not the image quality.
- Two earlier Luna attempts were killed by an external SIGTERM on the service (not by the tool).

**Open**: `tests/test_mcp_protocol.py::test_tool_list_size_ceiling` is at 5,364 tokens (ceiling 5,000); the tool list was already ~5,140 before this tool (other agents' additions), this adds ~220. Fog (v1 off) must be applied in the render worker when it is built. Highlight `ore` as a generic word is rejected
(use the item name); a model tried it. Water/shield shader effects are skipped.

## 2026-11-05 - Codex local MCP approval fix

A local `codex exec` play-test stopped before `get_briefing`: the game tools required approval,
but the session could not ask for it. The launcher did not set an MCP approval mode.
It now sets `mcp_servers.mindustry.default_tools_approval_mode="approve"` for the episode server.
The read-only shell sandbox and disabled web search stay in place. No global approval bypass was added.
The play-test guide includes the setting and a workaround for older checkouts.

Validation: Codex CLI 0.167.0 accepted the setting through `codex mcp get mindustry --json`;
an invalid mode failed configuration loading and listed `approve` as a valid value.
The official [MCP configuration guide](https://developers.openai.com/codex/mcp/) documents the server setting.
19 launcher and harness tests passed; Ruff checks passed. Tests check the server approval setting
and retained shell sandbox. No model session was run for this fix.

## 2026-11-05 - local Codex, Pi, and OpenCode play support

Added `mdb play <codex|pi|opencode>` for an existing episode. The command accepts a model ID,
service URL, and slot token. Client flags after `--` set reasoning and other client options.
It uses the fixed Systems-track task prompt, temporary connection files, and the client's provider login.
These runs are self-reported (spec:853), with no new scoring or engine behaviour.
Usage and limits are in `docs/playtest.md`; `docs/harness.md` links to the guide.
Pi requires native MCP support; the installed Pi CLI is older and needs an upgrade.

Validation: 19 tests passed (`tests/test_agents.py`, `tests/test_harness.py`); Ruff checks passed.
The launcher tests check client configuration, arguments, token forwarding, exit status, and cleanup.
No paid model session or end-to-end client play-test was run. The CLI and MCP options were checked
against the client documentation linked in the play-test guide.

## 2026-11-05 - milestone 4 (part): public scenario pack, scoring for all v1 modes, baselines, private-pack mount

Owner guide: `docs/scenarios.md`. Code: `mdb/scoring.py`, `mdb/scenario.py`, `mdb/refbots.py`, `mdb/refplan.py`, `mdb/baselines.py` (`mdb baseline generate`), worker
`ScoreStats.java` (`score_stats` RPC) and `mapgen/MapGen.java` (`mdb mapgen`). Tests: `tests/test_scenarios.py` (pack integrity, stale baselines, scoring math, private mount, reference + replay).

**Scoring** (spec table): survival = waves survived (ties: core hp, building *value* lost = sum of build-cost item amounts of destroyed own buildings); attack = one scalar
(no win: fraction of enemy core health removed; win: `1 + (1 - ticks/max_ticks)`; tie: own building value lost); lab = `item_rate` (items delivered into cores per game minute over the last
5 minutes of the episode; ties: build value spent, power surplus) or `power_rate` (mean power produced over the same window). Deliveries come from the engine's `state.stats.coreItemCount`
(`CoreBlock.java:889-894`), sampled every 60 ticks by the worker; lab scenarios ban `unloader` because a core-unloader-core loop would inflate that counter. Normalization unchanged
(clamp, unclamped superhuman margin). Baselines are generated (`scenarios/baselines.json`: seeds, per-seed raw, mean, episode ids, scenario+map fingerprint) and loaded into `scoring.idle_baseline/reference`.
Live episode and `mdb replay` share one `OutcomeTracker`, so replay recomputes value-lost, enemy-core fraction and delivery rates (all compared in the table below).

**Public development pack (`pack: dev`, set `core-v1`)** - idle / reference are means over seeds 0,1,2; "replay" is `mdb replay` on seed 0 of each (idle and reference): all 20 EXACT MATCH.

| Scenario | Map | Metric | Idle | Reference | Replay |
| --- | --- | --- | ---: | ---: | --- |
| lab/copper-lead-throughput | custom `lab-copper-lead` | copper+lead per min, last 5 min | 0 | 1053.4 | exact |
| lab/graphite-chain | custom `lab-graphite` | graphite per min | 0 | 120.0 | exact |
| lab/silicon-power | custom `lab-silicon` | silicon per min | 0 | 90.0 | exact |
| lab/power-grid | custom `lab-power` | mean power produced (units/s) | 0 | 897.2 | exact |
| survival/ground-zero-15 | built-in groundZero | waves survived (of 15) | 1 | 15 | exact |
| survival/frozen-forest-15 | built-in frozenForest | waves (of 15) | 1 | 13 | exact |
| survival/craters-12 | built-in crateredBattleground | waves (of 12) | 5 | 10 (8, 10, 12) | exact |
| survival/stained-mountains-10 | built-in stainedMountains | waves (of 10) | 1 | 8 | exact |
| attack/outpost | custom `attack-outpost` | attack scalar (0-2) | 0 | 1.9495 | exact |
| attack/stronghold | custom `attack-stronghold` | attack scalar (0-2) | 0 | 1.9496 | exact |

Seeds change nothing in the lab and attack scenarios (no randomness: fixed maps, deterministic AIs), so their three seeds agree; survival varies only on craters. The reference bots: labs and
attack are exact-coordinate layout runners / a hail battery fed by hand; survival uses a terrain planner (copper field, belt into the core, router chain with duos). They are modest: frozen-forest 13/15,
craters 10/12, stained-mountains 8/10 die at the last waves. `mdb run --scenario-set core-v1 --model mock-idle --seeds 1` runs the whole set through the harness; the idle rows score 0.

**Engine facts found while building the pack**
- **World processors reset the wave timer.** frozenForest, crateredBattleground and stainedMountains carry privileged world processors that keep `waveTimer` off and the countdown frozen (the countdown stayed at its initial value for 100,000 ticks). Rule
  `disableWorldProcessors: true` (`LogicBlock.java:554`) fixes it; scenarios set it with `waveTimer`, spacings, `winWave` and a loadout. Ground Zero does not need it.
- **`enemyCoreBuildRadius`** defaults to 400 units (50 tiles): no building within it, which puts every hail position out of range of the enemy core. Attack scenarios set 160 (20 tiles).
- Maps loaded from a `.msav` run the map's `genfilters` on every load; a map written without the tag gets the default filter list (random ore and boulder scatter). `MapGen` writes `genfilters=[]`.
- `Turret` ranges in the records are in tiles: duo 20, hail 29.4 (so hails outrange duos); the silicon smelter is 2x2 in v160.7 (`GenericCrafter` size 2).
- Attack mode with `infiniteResources` on the enemy team makes its turrets and factories ignore ammo/power (`BuildingComp.cheating()`); `buildAi` only refills the core when the map has no ground spawn.
- `transfer_items` validates `give` against what the unit carries *now*, so take and give need separate turns (the reference bot and the Claude play-test both hit it).
- Worker events are capped at 40 per `step`; `built` / `building_destroyed` aggregates are per block, so building value is exact unless a single step has more than ~35 distinct events (none seen).

**Claude play-tests** (`claude -p`, Sonnet 5.5, medium, `--autocompact 400000`, `--tools ""`, MCP tools only, own service on :18750):
- lab/silicon-power seed 0: **30 silicon/min (raw), 0.33 normalized**, 17 turns, 62 tool calls, 126 s, 0.41 USD. Built one smelter with coal and sand on one mixed belt, which jammed; fixed with an overflow gate after losing ~14,000 ticks. Briefing was clear
  (it found the goal, window and ore, used `lookup`). Confusion: it assumed the smelter is 3x3 (it is 2x2: now the briefing says `lookup` has sizes); `build_line` answered "queued 1" for a multi-tile line (now also `line of N tiles`).
- attack/outpost seed 0: **won at tick 2975, raw 1.917, 0.984 normalized**, no losses; 8 hails 23 tiles from the core, hand-fed. Confusion: the status line `2490 calls total` read as used, not left (now "budget left: ... tool calls in total"); `unit_cap: 0`
  in the briefing rules (now hidden when 0); the briefing's range sentence was ambiguous (reworded). The outpost briefing named hails, which made the task a one-shot; both attack briefings now only point at `lookup`.
- attack/stronghold seed 0 (shorter briefing): **won at tick 2992, 0.997 normalized**; same plan (8 hails, graphite from the core while hovering between). So both attack scenarios are **easy for Sonnet 5.5**; harder variants (enemy unit production, hails covering the build line,
  `enemyCoreBuildRadius` beyond hail range so ground units or ripples are needed) belong in the next iteration and in the private pack.

**Open**
- The survival reference bots stop at a fixed layout (copper piles up late in stained-mountains); a hand-fed top-up phase would raise them. Not tuned further on purpose.
- Lab/attack baselines are seed-independent, so their 95% CIs over seeds are degenerate for deterministic agents; the private pack should add map variants (or random ore placement from the seed).
- Attack scoring uses enemy core health only; a base whose cores are shielded by menders or force projectors could make "fraction removed" jumpy.
- `mdb baseline generate` fingerprints scenario + map, not bot code: regenerate after editing a reference bot.

## 2026-11-05 - milestone 4 (part): live spectating v1

**Done** (reference: `docs/spectating.md`; tests: `tests/test_spectate.py`, 6 tests, ~1 min, real engine). `mdb spectate` runs a lobby JVM (LAN discovery, episode menu, `Call.connect` redirect);
it starts one mirror JVM per watched episode (replays `actions.jsonl` as the live service appends it, paced at 1x/2x/4x, waits when caught up, compares every keyframe hash, reloads the live
keyframe on a mismatch or on *Jump to live*, stops 30 s after the last spectator left). Both host the engine's real `ArcNetProvider`; spectators are core-less team 200, an action filter rejects everything they
send, chat reaches only spectators, and the in-game UI is server-driven (replay-controls menu, `/speed /pause /live /follow`, HUD text, world labels on pending plans and command targets, follow camera).
Code is in the new package `worker/.../spectate/`; shared files touched: `Engine.netProvider` (2 lines) and `Rpc.call`, `mdb/cli.py` (`spectate` subcommand).
`SpectateClient` is a headless v160.7 `NetClient` (stub UI via an unconstructed `UI` subclass) that does what a person does; the integration test goes
LAN discovery (port 6567, found at the host's LAN address as `160 / official`) -> lobby menu -> pick -> redirect -> mirror world -> hash.

**Measured** (reference bot, `survival/ground-zero-15`, seeds 0-2: 135-138 turns, ~57,000 ticks, 13 keyframes each; this machine, `-Xmx512m`):

| Case | Result |
| --- | --- |
| Mirror at full speed, no spectator | 39,000-43,000 ticks/s (650-715x real time): a whole episode in 1.3-1.5 s of simulation |
| same, one spectator connected (HUD, labels, camera, snapshots) | 31,500-39,300 ticks/s (530-655x) |
| Keyframe hash checks | **13/13 match on all 3 seeds, 0 re-syncs**; final state hash equals the live final hash; initial hash matches |
| Mirror at 1x with a spectator | 60.1 ticks/s, 0.046 core (CPU), RSS 200-245 MB; lobby RSS 190 MB (`-Xmx384m`) |
| Streaming (log appended turn by turn) | mirror waits when caught up, all keyframes still match |
| Injected hash mismatch at turn 40 | reload of the live keyframe takes 20-48 ms; the replay continues |
| Client world vs mirror at join (tick 0, 65, 364, 3856) | tile floor/overlay/block/team, buildings, building items, liquids, power, teams, units: identical sections |
| Spectator connected during 30 turns, spamming actions | `rejected_actions` > 0 and keyframes 10/20/30 still match (a spectator changes nothing) |

**Findings**

- **Re-sync frequency.** An exact mirror needs none (0 of 39 checks across 3 seeds). After one forced reload it never matches again, because the keyframe save omits bullets/AI state and `keyframes/turn-N.msav` has no snapshot extras:
  it then re-syncs at every following keyframe (10 reloads in the rest of the episode, 20-48 ms each) and ends a few ticks off the live end. Writing the extras next to each keyframe would narrow that, not remove it.
- **Joining shifts entity ids.** `Player.create()` takes the next id from `EntityGroup.lastId`, and ids are in the state hash, so one spectator connecting would have changed every later unit id and failed the next keyframe.
  `SpectatorNet` wraps the `ConnectPacket` handler to draw spectator ids from `1<<29` and restore the counter.
- **Client packet replay.** After a world stream the client replays packets queued while loading (block/state snapshots from later ticks) inside `finishConnecting`; the test client hashes the world between `loadWorld` and `finishConnecting`
  to compare with what the server serialised.
- **PlayerManager.prepareServer** (agent slots) switches off entity/block snapshots and anti-spam for in-process players; the mirror re-enables them after adding the agents and re-installs the team assigner after every `add_player`.
- **LAN discovery de-duplicates by IP** (`ArcNetProvider.discoverServers`), so only the lobby answers it; a mirror's discovery handler is disabled. `Call.createMarker` is `called = Loc.server` (it writes the mirror's own `state.markers`), so markers are drawn as labels.
- `mdb baseline reference` plays a whole episode in ~3 s, so a growing log is simulated in tests by a feeder thread; a real live episode with a model waits much longer between turns, which is the case the "waiting" state exists for.

**Open / for the owner.** The headless client cannot judge how the stock UI looks: the manual checklist is in `docs/spectating.md` (join list, menu, redirect, camera, HUD, labels, shared controls, two clients, leaving, wrong build, a really live episode).
Not done: keyframe extras for better reloads, `mdb serve --spectate` (run `mdb serve` and `mdb spectate` side by side), seeking backwards, a richer `Call.menuBuilder` panel, command-target labels are untested (the reference bot never commands units).

## 2026-11-05 - milestone 3: game reference (refgen, manual, knowledge tools)

**Done.** `reference/` (checked in; regenerate with `engine/scripts/build-reference.sh`, ~10 s): `content.jsonl` (721 records), `techtree.json`, `hints.json` (40 `hint.*` prompts),
`mlog.json` (the engine's `LogicIO.allStatements` registry: 53 statements, 28 non-privileged, with field names, enum options and bundle descriptions), `coverage.json`, `verify.json/.md`,
`manifest.json` (reference version `mdb-ref-1.0`, content/manual/reference hashes; `server_info.reference` reports the hash) and the hand-written `manual/*.md`.

- **refgen** (`worker/src/main/java/mdb/worker/refgen/`, `RefGen --out DIR [--verify]`): boots with the worker's `Engine.boot()` (English bundle first), walks `content.getBy(type)` for item, liquid, status, block,
  unit, weather, planet, sector, unit command/stance and team; fields come from explicit per-class allowlists in `Records.java` (`RJ.fields`), so a new engine field is never exported by accident. Lengths are tiles
  (`_tiles`), per-tick rates per second; absent = 0/false. `calc` holds derived numbers: build time (speed 1 and alpha), drill items/s per ore at full coverage and per tile (and with water), crafter in/out per minute,
  net power/s (negative = draw), generator power per fuel, conveyor/bridge/unloader items/s, pump liquid/s, per-ammo turret dps and shots/s, unit weapon dps, mender/repair rates. Bullets are not separate records
  (they live inside turret and unit records). Records are 0.3 KB (items) to 4.4 KB (arkyid).
- **Coverage.** 721 content entries, 721 records (447 blocks of which 271 are buildings, 70 units, 95 sectors, 23 statuses, 22 items, 11 liquids, 7 planets, 6 weather, 10 commands, 30 stances). Every `Stat` key the
  game shows for an entry (`computeStats().toMap()`, 721 entries checked) maps to a record field: 0 gaps (`coverage.json`, `Coverage.java`; a gap list was 312 entries before zero/false defaults were declared implicit
  and the missing fields added). Test: `tests/test_reference.py`.
- **Manual.** 15 chapters (the 12 from the spec plus `fog`/`erekir` marked deferred and `reference` with the conventions), 77 sections (`power.graphs`, `combat.turrets.ammo`, ...), 183 source citations, all
  resolved mechanically from symbol anchors (the file was authored with `{{file#symbol}}` anchors and expanded to line ranges, so citations cannot drift from the code they name). Every section cites at least one line; the test checks
  that every range exists in the pinned source and that five rules still land on their symbol.
- **`refgen --verify`** places blocks/units on a cleared arena of a sandbox world in the worker JVM, runs 3,000-36,000 ticks and compares against the records in `content.jsonl` (2% tolerance):

| Case | Expected | Measured | Result |
| --- | --- | --- | --- |
| mechanical drill, 4 copper / 4 lead / 1 copper tile | 0.3692 / 0.3692 / 0.0923 items/s | 0.3683 / 0.3683 / 0.0933 | pass (0.2, 0.2, 1.1%) |
| pneumatic drill, 4 titanium | 0.4364 | 0.4367 | pass |
| mechanical drill + water (liquidBoostIntensity^2) | 0.9452 | 0.9433 | pass |
| graphite press out / in | 40 / 80 per min | 40 / 80 | pass |
| silicon smelter (power) out / in coal / in sand; kiln out / in lead / in sand | 1.5 / 1.5 / 3.0; 2 / 2 / 2 per s | identical | pass |
| conveyor / titanium conveyor | 5.0 / 11.25 items/s | 5.0 / 11.25 | pass (see discrepancies) |
| duo copper vs copper wall (armor 0) / beryllium wall (armor 2) | 27 / 21 dps | 27.0 / 21.0 | pass |
| duo graphite vs tungsten wall (armor 14: 4 per hit) | 9.6 dps | 9.6 | pass (armor formula) |
| lancer vs wall (buildingDamageMultiplier 0.25) | 26.25 | 26.25 | pass |
| combustion generator power / coal; steam generator power / coal | 60/s, 0.5/s; 330/s, 0.667/s | 60, 0.5; 330, 0.665 | pass |
| solar panel; mechanical pump | 7.2/s; 7.0/s | 7.2; 7.0 | pass |
| dagger / nova weapon dps vs wall | 40.0 / 26.0 | 39.96 / 26.0 | pass |
| ripple built by alpha (infiniteResources off) | 9.0 s | 9.0 s | pass |
| hail graphite splash vs wall | 53 (record, full splash) | 30.9 | documented |
| titanium conveyor vs engine `displayedSpeed` | 10 | 11.25 | documented |

  31 rows: 29 pass, 2 documented, 0 fail. Run `engine/scripts/build-reference.sh --verify-only`.

**Engine findings and formulas fixed while verifying**

- Alternating mirrored weapon pairs (`dagger`, `nova`, ...) lose one tick per cycle: each side fires every `reload + 1` ticks (`Weapon.update` flips the side one tick after the reload passes half), so unit dps is
  `dmg x shots x 60 / (reload + 1)`; the engine's own `Weapon.dps()` ignores it (4% off for the dagger). Turrets (`ShootAlternate`) do not lose it. After `UnitType.init` mirrored weapons are two entries whose reload is already doubled.
- Conveyor throughput is quantised by the per-tick acceptance test; `displayedSpeed` is exact for the basic conveyor (5.0/s) but understates the titanium conveyor (display 10, measured 11.25). Records carry
  `calc.items_per_s` measured by refgen in the engine (it runs the line while generating), `items_per_s_displayed` and `items_per_s_theory` (`speed*60/0.4`, not reached).
- Splash damage reaches buildings through `Damage.tileDamage` with falloff, so artillery's full splash is an upper bound vs buildings (hail: 58% measured); `lancer` beams do 0.25x to buildings. Record `dps` is vs units; `dps_vs_building` is added when the multiplier differs.
- `infiniteResources` (sandbox) makes construction finish at the first builder tick (`ConstructBlock.java:310`), so build time only exists with resource costs.
- Blocks outside `limitMapArea` (groundZero: x 90..159, y 20..79) are disabled (`allowUpdate`), which silently zeroes anything built there with `debug_place`-style tools. Verify turns the rule off.
- Drills: `lowPriority` items (sand, scrap) lose to any other ore regardless of tile count (the spec said "sand loses ties").

**Citation fixes vs the spec** (spec -> v160.7 lines): ConstructBlock `451` -> `453` (`buildCost`), `289-330` -> `280-335` (`construct`), `335-390` -> `337-401` (`deconstruct`); `Damage.applyArmor` `664` -> `663-665`;
building armor `BuildingComp 1757-1770` -> `1761-1777` (`collision`); `Build.java 183-277` -> `183-266`; `Block.java:1044` -> `1040-1046` (`isOverPlacementLimit`); `SpawnGroup 62-95` -> `67-78`; `Drill 28,170,188,296-321`
-> `170-172, 198-229, 287-325`; `Pump 46-91` -> `84-96, 110-197`; `GenericCrafter 205-290` -> `205-266`; `ItemTurret 54,138-176` -> `133-139, 155-184`; `Turret 731-742` -> `731-733, 740-749`; `MendProjector 96-113` -> `93-123`;
`OverdriveProjector 106-124` -> `97-121`; `ForceProjector 68,116,224-245` -> `207-257`; `RepairTurret 89,193-216` -> `187-218`; `NuclearReactor 115-171` -> `114-151, 170-172`; `ImpactReactor 88-109` -> `87-110`;
`CoreBlock 753,910` -> `752-754, 889-915`; `Waves.generate 258-440` -> `271-444`; `Units.java 116-125` -> `115-125`. Wording fixes: the countdown pauses at `winWave` only while enemies remain
(`Logic.isWaitingWave`), wave groups use index `state.wave - 1`, a bridge accepts from every side except the one it sends to (the last bridge dumps anywhere except back toward feeders), a mass driver fires at
`minDistribute` items (not "up to itemCapacity every reload"), conduits accept any liquid below 0.2 units and never from their front, menders heal damaged blocks only.

**Python reference service and tools** (`mdb/reference.py`, `reference_tools.py`, `refbuild.py`): `reference_index`, `read_manual(section, cursor?)` (section or chapter id, pages of ~3k tokens), `lookup(name)`, `list_content(type, filter?, cursor?)`,
`search_reference(query, limit?)` (BM25 over manual sections and building/unit/item/liquid/status/sector/planet records, built at load, stop words removed), `recipe_graph(name, depth<=3)`, `compare(names)` (2-6, one type),
`rules_summary()` (formats the episode's effective rules; nothing about scenario or scoring), `mlog_reference(instruction?)` (generated from `mlog.json`), `tech_tree(node?)` (implemented, campaign only, not yet in the tool list).
They are plain tools with text + structuredContent (no resources or newer-revision features). Names: internal or English, any case, `type:name` to disambiguate; misses return `did_you_mean`. They run before `get_briefing`
and after the episode ends, count toward `max_calls_per_turn` and the tool-call budget (`free=false`; the old `lookup`/`mlog_reference` were free), and `lookup` no longer calls the worker (the worker `lookup` RPC remains for footprint hints).
Typical result sizes (tokens, chars/4): `reference_index` 2,180, `lookup duo` 340, `lookup arkyid` (largest unit) 480, `read_manual power.graphs` 170, `list_content turret` 710, `search 'drill'` 320, `recipe_graph silicon 2` 410,
`compare` 130, `mlog_reference()` 100. `tests/test_reference.py` asserts every record, manual section, chapter, list page (all types), depth-3 recipe graph and mlog entry is under 4,000 tokens.
The tool list grew by about 430 tokens; `TOOL_LIST_CEILING_TOKENS` in `tests/test_mcp_protocol.py` moved 4,700 -> 5,000 (measured 4,934; descriptions are one line each).

**Open**

- Unlocked/researchable flags per episode (campaign) are not wired: records carry the tech node; `buildable_now` filters on visibility, bans/whitelist and planet only.
- `tech_tree` is not in the listed tools (campaign milestone); Erekir blocks have records and best-effort derived stats but no verification.
- Not verified by measurement: separators, attribute crafters, force projector, menders, bridges, mass drivers, status reactions (rules cited from source).
- `reference/refgen.json` embeds engine build info incl. the jar hash, so it changes on every engine rebuild; the manifest hash only uses the stable fields.

## 2026-11-05 - milestone 4 (part): reference harness, `mdb run`, `mdb replay`, `mdb leaderboard`, Inspect runner

Owner guide: `docs/harness.md`. Code: `harness/` (prompt, context policy, adapters, `models.yaml`), `mdb/run.py`, `mdb/replay.py`,
`mdb/leaderboard.py`, `mdb/inspect_tasks.py`, `docker/`. Tests: `tests/test_harness.py`, `test_provider_http.py`, `test_leaderboard.py`,
`test_inspect_tasks.py`, `test_run_replay.py` (the last needs the worker).

- **Reference harness**: official `mcp` SDK client with default negotiation (works with the pinned 2025-06-18 endpoint; uses nothing newer).
  One fixed system prompt (sha256 recorded), the spec's context policy (briefing + last 8 turns in full + older turns as own calls only; the
  digest and notes ride on the latest `wait` result, so the harness spends none of the agent's tool calls), no provider tools. Adapters:
  Anthropic Messages (streaming, adaptive thinking + effort from the config, auto cache), OpenAI Responses (stateless, encrypted reasoning
  replayed within a turn), generic OpenAI-compatible chat completions; plus a scripted mock provider. The adapters were checked against a
  fake HTTP server (real SDK request bodies, SSE parsing, 429/529/400 classes); **no real provider was called** (no keys here, no local
  LLM server running). Retries with backoff never touch budgets; per-turn output tokens are posted to the new operator route
  `POST /episodes/<id>/tokens` -> `runs/<id>/tokens.jsonl`, `metrics.json` `efficiency.output_tokens` / `input_tokens`.
- **Scenario field** `timing.max_output_tokens_per_turn` (default 16,384): per-response output cap used by the harness (a hint, not a game rule).
- **Replay** is exact. `actions.jsonl` rows now also carry `apply_tick`, `steps` (tick chunks) and `submitted` (the full list given to the
  engine when it differs from the applied one); `episode.json` carries `initial_state_hash`. Measured: idle run (4 turns, 21 checks) and
  reference baseline (135 turns, 13 keyframe hashes + final hash + score, 296/296 checks, 2.8 s) match exactly; an older log without `steps`
  also matches (the tick chunking does not matter); a log with actions removed mismatches. Mock-builder harness runs replay exactly too.
  **Finding:** replaying from `initial.msav` (`--from-initial-save`) does *not* reproduce: hashes match until about the first wave spawn
  (keyframes 10 and 20 match, 30 differs), so a restored tick-0 save is missing some engine state that a fresh load has (probably wave or
  spawner state). Exact replay therefore re-loads the map with the seed. Not investigated further.
- **Inspect**: each scenario is a task (`mdb_scenario`, `mdb_set`); `claude_code` and `codex_cli` via `inspect_swe` with the slot's MCP
  server and no built-in tools; the reference harness also runs as a solver. `docker/compose.yaml` is the sandbox: internal network
  and a single forwarder to the MCP port; verified from inside (MCP reachable, 1.1.1.1 / example.com / host ports blocked), directly and
  through Inspect's docker provider. A real `claude_code` run was not tried (needs credentials and the CLI download).
- Dependencies: `anthropic`, `openai` are core; `inspect-ai`, `inspect-swe` are the `inspect` extra.
- Seen, not mine: `tests/test_worker_gameplay.py` has 7 failures (`debug_kill_player ... method_not_found`) with the current worker jar.

## 2026-11-05 - MCP protocol standardized: pinned 2025-06-18 by default, newer revisions behind `--mcp-protocol latest`

**Owner decision:** the MCP connection must not be a variable between harnesses. Default = every client gets exactly **MCP 2025-06-18** over
stateless Streamable HTTP (`mdb serve`, no flag). `mdb serve --mcp-protocol latest` (or `MDB_MCP_PROTOCOL=latest`) restores the previous
behaviour (handshake revisions 2024-11-05..2025-11-25 echoed, stateless 2026-07-28, cache hints); runs in that mode are not comparable across harnesses
and say so in episode.json. This supersedes the "2026-07-28 preferred" paragraph in the entry below.

*Why 2025-06-18, not 2025-03-26 or newer* (evidence, checked 2026-11-05; mixed quality, third-party where noted):
- 2025-03-26 introduced Streamable HTTP and tool annotations; **structuredContent / outputSchema first appear in 2025-06-18** (spec changelog,
  modelcontextprotocol.io/specification/2025-06-18/changelog; item 2 "structured tool output"). So 2025-03-26 would force dropping structured data
  and output schemas, and the 2025-06-18 change also made the `MCP-Protocol-Version` header mandatory and removed JSON-RPC batching (we never batch).
  AGENTS.md wants structuredContent as the full-data channel for harnesses, so 2025-06-18 is the oldest revision that has everything we use.
- 2025-11-25 and 2026-07-28 add nothing we need (Tasks, cache hints, stateless envelope) and cut the client pool: the `mcp` Python SDK 1.x clients
  (langchain-mcp-adapters pins `mcp>=1.24,<2`; OpenAI Agents SDK `mcp>=1.30,<3`, excluding 2.0/2.1) speak up to 2025-11-25 and only a few clients
  publish 2026-07-28 (Zuplo compatibility matrix, last verified 2026-07-31: MCP Inspector 2.0.0 and the Python SDK 2.0.0 only; Claude Code, Gemini CLI,
  VS Code/Copilot, Zed etc. publish 2025-x or "initialize era").
- Every mainstream client offers 2025-06-18 or newer: Python SDK >= 1.10 (its `SUPPORTED_PROTOCOL_VERSIONS` is `[2024-11-05, 2025-03-26, 2025-06-18, 2025-11-25]`
  in 1.29; 1.9 had only 2024-11-05 and 2025-03-26), which covers Inspect AI (`mcp>=1.10.0` in its dev extras, so this is the floor for its MCP client),
  OpenAI Agents SDK and LangChain adapters; Gemini CLI publishes 2025-06-18; Codex CLI's docs link the 2025-06-18 transport spec and it uses the Rust
  `rmcp` SDK, which has had a `V_2025_06_18` constant (rmcp now defaults to 2026-07-28, but older revisions stay selectable by negotiation); Claude Code
  connected here as `negotiatedProtocolVersion: 2025-06-18, protocolEra: legacy` (2.1.317, debug log). Cursor/Cline publish no dated revision; both
  speak Streamable HTTP (third-party comparison pages), unverified beyond that. Per the lifecycle spec a client that offers a newer revision than the
  server's simply accepts the server's counter-offer, which is why pinning works for all of them; only clients whose newest revision is 2025-03-26 or
  older (pre-June-2025 builds) are refused, with an explicit error.
- Not verifiable by web search: exact Inspect AI / Cursor / Cline handshake revisions. The `latest` toggle and the stdio shim are the escape hatches.

*Implementation* (`mdb/mcp_protocol.py`, `ProtocolGate` ASGI middleware between the bearer gate and the SDK app; tests `tests/test_mcp_protocol.py`, 30 tests, both modes):
- Pinned: `initialize` asking for a newer or unknown revision is rewritten to 2025-06-18, so the SDK answers with exactly it; `initialize` asking for
  2024-11-05 or 2025-03-26 gets JSON-RPC error -32602 naming the supported (`2025-06-18`) and requested revision; `server/discover` or a request with the
  2026-07-28 `_meta` envelope gets HTTP 400 / -32022 `{supported:[2025-06-18], requested}` (the SDK client treats this as "fall back to `initialize`";
  Claude Code did); a wrong `MCP-Protocol-Version` header gets HTTP 400 with the same error; an absent header is served. No `Mcp-Session-Id` is issued
  (sessions are optional in 2025-06-18; all state is keyed by the slot token, reconnects unchanged). JSON responses, no SSE streams, no server-initiated requests.
- Behind the toggle only: 2026-07-28 stateless mode, cache hints (`ttlMs`/`cacheScope`), and handshakes for revisions other than 2025-06-18. Kept in
  the pinned mode because they are in 2025-06-18: tool annotations (2025-03-26), `outputSchema` + `structuredContent`, resources and templates, server `title`
  (`Implementation.title` arrived in 2025-06-18). Text renderings already carry everything essential; tool results (text and structuredContent) are
  identical in both modes (tested).
- Recorded: `episode.json` and `metrics.json` get `mcp_protocol: {mode, revision (pinned only), supported, negotiated: {slot: [revisions seen]}}`;
  `server_info` returns the same object; `mdb serve` prints the mode.
- stdio shim `mdb mcp-stdio` rewritten as a transparent JSON-RPC forwarder (no MCP SDK in the middle): it just posts each stdin line to the endpoint and
  copies the replies, adding the negotiated `MCP-Protocol-Version`. A stdio client therefore sees byte-identical behaviour to an HTTP client in both modes
  (tested via SDK auto/legacy clients over stdio and HTTP: identical tool lists and results).
- Verified with Claude Code 2.1.317 (`claude -p`, Sonnet 5.5, medium, `--autocompact 400000`, `--tools ""`, 3 calls): connected on 2025-06-18, tools and
  resources listed, `server_info`/`get_briefing`/`get_status` succeeded; episode.json recorded `negotiated: {0: [2025-06-18]}`. Full suite: 119 passed.

## 2026-11-05 - MCP protocol revision, tool-list trim, play-test settings

**Protocol: 2026-07-28 preferred, 2024-11-05 .. 2025-11-25 still answered (no code needed beyond the SDK). SUPERSEDED by the entry above: this is now only the `--mcp-protocol latest` behaviour.** The repo was already on the official
Python SDK `mcp` 2.3.0 (pinned now as `mcp>=2.3.0,<3`; 2.3.0 is the newest release on PyPI), whose Streamable HTTP app serves both eras from one
endpoint: a 2026-07-28 client sends self-contained POSTs (`_meta` protocol version, no `initialize`, no `Mcp-Session-Id`), an older client runs the
`initialize` handshake and gets back its own version. Our stateless + JSON-response design (all state keyed by the bearer slot token) is exactly what
2026-07-28 makes mandatory, so nothing about reconnects changed. Verified (`tests/test_mcp_protocol.py`, fake worker, no JVM): SDK client `auto`
negotiates 2026-07-28, `legacy` 2025-11-25, raw `initialize` for 2024-11-05/2025-03-26/2025-06-18/2025-11-25 echoes the version and `tools/list` works
without a session; the stdio shim works in both modes.

*Why this revision* (evidence, mixed-quality sources, checked 2026-11-05): the spec revision 2026-07-28 (stateless core, `server/discover`, `ttlMs/cacheScope`
cache hints, Tasks moved to an extension; Roots/Sampling/Logging deprecated) has official SDKs for TS, Python, Go, C#. **Claude Code** negotiates it by
default (HTTP since 2.1.274, stdio since 2.1.292; confirmed here: Claude Code 2.1.317 debug log says `protocolEra: modern, negotiatedProtocolVersion:
2026-07-28, hasResources: true`; `MCP_PROTOCOL_NEGOTIATION=legacy` pins the old handshake and was not needed). **Codex CLI**: opt-in only (`[features]
mcp_2026_07_28`, reports conflict on which 0.14x/0.16x build has it; issue openai/codex#33952 still open), so it uses the handshake path. **OpenAI Agents
SDK**: docs say `mcp>=1.19,<3`, uses `mcp.Client(mode='auto')` with legacy fallback under SDK v2 (third-party report, version unconfirmed). **Inspect AI**:
could not confirm which revision its MCP client speaks; it uses the `mcp` package, so either path works. Hence the endpoint must keep serving both; we do not
drop older revisions.

*Adopted*: tool `annotations` (`readOnlyHint: true` on the 18 query/reference tools, `destructiveHint: false` on actions that only queue, `idempotentHint` on
a few; `resign`, `deconstruct`, `notes_write` keep the destructive default); `outputSchema` + `structuredContent` kept but compact; **resources** that mirror
reference tools (`mdb://manual[/topic]`, `mdb://mlog[/instruction]`, `mdb://lookup/{name}`; `mdb/mcp_resources.py`; a read just runs the tool, test asserts
identical text and that every resource maps to a tool); 2026-07-28 **cache hints** (`ttlMs` 1 h, `cacheScope` private) on `tools/list`, resources list/read;
server `title`; `mcp-stdio` shim forwards resources. Refgen can mirror new reference tools by adding rows to `TEMPLATES`/`fixed_resources()`.
*Not adopted*: tool `title`/`openWorldHint` (about 300 tokens for no behaviour change; clients show `name`), `subscriptions/listen`, sampling,
elicitation, roots, logging, Tasks, MRTR/`input_required` (spec: no reliance on these; the digest/`wait` design needs none of them).

**Tool list size** (wire JSON of `tools/list`, tokens ~ chars/4): **7.0k -> 4.5k (-36%)**; descriptions 1.13k -> 1.00k, input schemas 2.5k -> 1.8k,
output schemas 2.75k -> 0.68k, annotations +0.23k. How: the service still validates arguments against the full strict schemas, but the listed copies drop
`additionalProperties`, empty `properties`, bounds, all output-schema descriptions, loose `items`; output schemas keep only typed key fields (digest
fields, `queued/ids` for actions, `total/next` for pages, `ok/errors`); shorter descriptions and property docs. No tool was renamed or merged (all 37
spec names stay; merging would have saved only ~100-200 tokens and hurt clarity). `tests/test_mcp_protocol.py::test_tool_list_size_ceiling` caps it at 4,700 tokens.

**Play-test (Sonnet 5.5, medium, `--autocompact 400000`, `claude -p`, `--tools ""` + `--allowedTools mcp__mindustry`, ground-zero-15 seed 3):** connected, 37
tools, resources advertised; 61 tool calls (26 wait, 15 build, 10 transfer_items, 2 build_line, 2 find_ores, 2 rotate, 1 each briefing/manual/observe/list_units),
**score 13/15 waves (0.857 normalized), lost at wave 15 with core 26% going in**, 22 buildings lost, 2 of 95 actions rejected (2%), 1 tool error (`transfer_items`:
"unit carries nothing; take items first", self-corrected), 156 s wall, 0.33 USD. No protocol or tool-list problem. The agent hand-fed duos with
`transfer_items` instead of building the router-fed chain the reference bot uses, kept only duos, and never built walls; its final report blamed low copper income.
That is a strategy difference (the earlier Sonnet run won with core 47%), not API confusion; it never used the api_manual topics beyond the first call or the resources.
Open: `transfer_items` could mention "take first" in its description (already in the error), single run only (variance is large).

## 2026-11-05 - milestone 2B: game API service, MCP adapter, operator CLI, first scenario

**Done** (`mdb/`; tests: `tests/test_service_unit.py` 40 fake-worker unit tests, `tests/test_mcp_integration.py`, `tests/test_context_size.py`,
`tests/test_baselines.py`; how to play: `docs/playtest.md`).

- **Game API service** (`mdb/episode.py`, `manager.py`): one worker JVM per episode (`-Xmx512m`, max 2 active), slots with bearer tokens, phases
  created/loading/waiting_for_agents/running/finished/recycled, validate-now/apply-at-next-wait pending queue with ids (`p3-p9`), re-validation at
  apply with `dropped` reported in the wait result, `wait(max_ticks, until)` with `min_advance` = 30 + 5 per action call, per-call/turn/episode budgets,
  turn-deadline safety net and join timeout (ticker in the service), terminal conditions, final snapshot + score, notes (8 KB), reconnect by token.
- **MCP adapter** (`mdb/server.py`): low-level `mcp` v2.3 `Server`, Streamable HTTP at `/mcp/v1`, **stateless + JSON responses** (every request is
  authorised by its bearer token, so reconnect = same token), HTTP 401 gate, 37 tools each with `outputSchema`, `structuredContent` and a terse text
  rendering (`mdb/render.py`). The MCP client validates `structuredContent` against `outputSchema` (it caught one wrong schema), so the integration tests
  cover every schema they touch. stdio shim: `mdb mcp-stdio`. Operator API on a separate port with a separate token (`runs/.operator_token`).
- **CLI** `mdb serve | episode create/list/status/abort/export | mcp-stdio | baseline`. `episode create` prints the slot token, MCP URL and the
  `claude mcp add --transport http ...` command (syntax verified against `claude mcp add --help`).
- **Scenario** `scenarios/survival/ground-zero-15.yaml`: waveTimer on, first wave after 120 s then every 60 s, loadout 500 copper / 100 lead, `winWave: 15`,
  tutorial objectives hidden (`show_objectives: false`), lancer banned. Loader validates keys/types with `did_you_mean`.
- **Scoring** (`mdb/scoring.py`): raw = waves survived capped at the target (win = target; a lost game does not count the wave that killed the core),
  tie-breaks core hp and buildings lost (count; value needs costs, later), `clamp((x-idle)/(ref-idle))` with the unclamped excess as `superhuman_margin`.
- **Logs** per episode in `runs/<id>/`: `transcript.jsonl` (every call: args, result, text, wall-clock, tick before/after), `actions.jsonl` (applied actions per
  turn + dropped ids + advanced ticks = replay log), `episode.json`, `metrics.json` (score, efficiency), `initial.msav`, `final.msav`, `keyframes/turn-NNNN.msav`
  every 10 turns with state hashes in `keyframes.jsonl`.
- **Worker addition**: `lookup {name}` RPC (`ContentMethods.java`; block/item/unit basics, multi-tile footprint text); the API uses it for `lookup` and for footprint
  hints on `build`.

**Baselines** (ground-zero-15, seeds 0-2, `uv run mdb baseline idle|reference`; full run ~3 s wall per reference episode):

| Bot | waves survived (seeds 0,1,2) | Notes |
| --- | --- | --- |
| idle (`wait` only) | 1, 1, 1 | one dagger plus wave 2 kill the core at tick ~11,500 (the builder unit does not shoot) |
| reference (`mdb/baselines.py`) | 15, 15, 15 | ~135 turns, ~470 calls, 0 invalid actions, core 96-100% at the end; 11 drills, router-fed duo chain, duos at the core, double wall across the 29-tile opening at y=77/78 |

The scenario file carries `idle_baseline: 1`, `reference: 15`. A Claude Code play-test (Sonnet, `claude -p`, ~38 tool calls) also won 15/15 with the core at 47%;
Haiku survived the first wave with 6 drills + 6 drill-fed duos in 15 calls. Both found real friction that is fixed (see below).

**Measured result sizes** (`tests/test_context_size.py`, tokens ~ chars/4, text rendering / structuredContent JSON; mid-game ground-zero with ~60 buildings):

| Result | text | structured |
| --- | --- | --- |
| `get_status` (digest) / `full=true` | 50 / 82 | 67 / 127 |
| `wait` (quiet / typical combat turn in a real Sonnet play-through) | 58 / median 178, max 225 | 76 |
| `get_briefing` | 350 | 415 |
| `observe_region` 32x32, block+ore (default) / all four layers | 648 / 1272 | 614 / 1203 |
| `list_buildings` (default, ~20 entries, runs merged) / `detail=count` | 190 / 23 | 379 / 28 |
| `find_ores`, `wave_info(3)`, `list_units`, `get_map_info` | 153, 39, 16, 51 | 202, 90, 28, 85 |
| `api_manual('timing')`, `mlog_reference()` | 365, 228 | 375, 1181 |
| `tools/list`: everything / names+descriptions+input schemas | 6,700 / 3,900 | 37 tools |

The test enforces ceilings on all of these (digest < 1k tokens; wait without events < 500). The tool list is the largest fixed cost; output schemas are about 2.8k tokens of it.

**Findings and deviations**

- `mcp` Python SDK is v2.3 (not v1): `mcp.server.lowlevel.Server(on_list_tools=..., on_call_tool=...)`, `mcp_types`, `httpx2`; the request (and headers) is `ctx.request`.
  I used the low-level server, not `MCPServer`, to control schemas and results exactly. Stateless HTTP + JSON responses are the simplest thing that satisfies "reconnect with the same token".
- `wait` conditions only fire after the minimum advance; if the matching event already happened inside the minimum, the wait stops right after it (otherwise `until` would be silently lost).
- Item rates are net of spending; during construction they are meaningless (a build turn showed -3,500/min), so rates are paused while the builder is active.
- A drill can feed a turret directly (adjacent), and a **full wall across the 29-tile opening** (y=77/78; y=79 is `darkness`) makes ground waves stop and shoot walls while duos kill them; this is what makes the reference bot win.
  The first reference wall at y=79 failed with `darkness` for 95% of its actions; the invalid-action metric exposed it.
- The wave counter semantics are the engine's (`state.wave` starts at 1 and increments on spawn); win = counter reaches `winWave` with no enemies. Documented in `api_manual`, text says "wave counter".
- `wave_spawned` event `enemies` is the count before spawning (0); the text no longer shows it.
- Not enforced yet: slot `tools` allowlist, `knowledge_tools` toggle (only `lookup` exists), schematics rule beyond the worker's check, token-clock/real-time modes (deferred).

**Open**

- Building value lost (tie-break) is a count; needs block costs from `lookup`/refgen. Tokens used per episode are not available server-side.
- Multi-slot semantics (`still_waiting`, earliest wake-up) are not implemented (single slot only; the loader rejects more).
- `mdb run/replay/leaderboard` and the Inspect runner are later milestones; `actions.jsonl` is written but not yet replayed/verified.
- `docs/worker-rpc.md` has a `lookup` line that is still uncommitted next to the determinism agent's edits to that file.
- Stateless HTTP means no server push; if a client later needs long waits beyond its tool timeout, add the `still_waiting` protocol.

## 2026-11-05 - milestone 1B: determinism patches, snapshot extras, determinism suite

**Gate met** (36,000 ticks, 10 runs per case, `uv run engine/scripts/determinism_check.py all --runs 10 --parallel 2`, 272 s; raw logs in
`runs/determinism/`, gitignored). Four cases, each scripted through the test-only `debug_*` RPC (never exposed to agents) with periodic events:

| Case (map) | What runs | Fresh JVMs, same seed, 36,000 ticks | Snapshot @3600 -> 10 fresh JVMs, +18,000 ticks | 10 restores in one JVM vs fresh | 3 loads in one JVM vs fresh (12,000 ticks) |
| --- | --- | --- | --- | --- | --- |
| construction (fortress) | real builder-unit construction of drills + BFS-routed conveyors, instant turrets, power nodes/solar/battery/arc turrets, waves | 10/10 | 10/10 | 10/10 | pass |
| waves (maze) | 900-tick waves, defended core, own units, lightning/arc, 100+ enemy units at the end | 10/10 | 10/10 | 10/10 | pass |
| attack (fungalPass) | enemy `crux` with `buildAi` + `rtsAi` (678 buildings), squads of both sides | 10/10 | 10/10 | 10/10 | pass |
| commanded (fork) | 50+ commanded ground/legged/mech/flying units, formations, `ControlPathfinder`, walls placed under paths | 10/10 | 10/10 | 10/10 | pass |

Every checkpoint (every 600 ticks plus around every event, 242 per 36,000-tick run) compares the total hash and all 13 section digests. Extra runs: seed 7, 10 runs x 4 cases x
36,000 ticks all identical; `-XX:hashCode` modes 0/1/3/4 cycled over 8 runs x 4 cases x 36,000 ticks all identical (identity-hash ordering cannot leak). First-frame
hash right after `load`: 1 distinct value in every case (40 boots) and 1 in 90 further boots (3 maps) that only `load` and step once. Run it with
`uv run pytest -m slow tests/test_determinism.py` (defaults 3 runs x 12,000 ticks; env knobs `MDB_DET_RUNS/TICKS/CONT` for the full gate); `uv run pytest` skips it.

**What was patched** (`engine/patches/`, see its README): 0010 determinism core (`mindustry.game.Determinism`: episode seed, game-time clock, derived seeds; physics separation
`Rand` per layer; enemy-field `hashCode()` seed replaced; public `Lightning.lastSeed`/`EntityGroup.lastId`; `PhysicsProcess.reset` clears `pendingAdds`), 0020 `Pathfinder`/
`ControlPathfinder` pumped on the main thread once per frame without time budget and all `Time.millis()` gates on game time, 0030 formations inline, 0040 insertion-ordered
sets (`tmpTiles`, `tileSet`, `PowerNode.graphs`, `RtsAI.damagedSet`, plus `ControlPathfinder.unitRequests/invalidRequests`), 0050 no construction sounds when headless.
Worker side: `Determinism.reseed(seed)` before every map load / restore (seeds `Mathf.rand`, `GlobalVars.rand`, `Weather.rand`, physics generators; `load` param `seed`),
`SnapshotExtras` (rand states, `Lightning.lastSeed`, `EntityGroup.lastId`, `state.updateId`, internal time, seed), `resetForNewWorld()` (drain `Core.app.post`, free pooled
entities, clear Arc pools, drop `Time.run` tasks, zero internal clock/id counter) used by both `load` and `restore`. Fog patches skipped (deferred).

**Are the patches needed? Negative controls** (engine rebuilt without one patch, same suite, 4-6 runs x 12,000 ticks): without 0020 construction and commanded fail (1/6 identical,
`units` diverge at tick 1,200-1,500); without 0030 commanded fails (1/6); without 0040 construction and attack fail under varied `-XX:hashCode` (1/4, `building_items` at tick
300-1,500). Without 0050 nothing failed in 6 runs: that call fires only on a wall-clock schedule and the simulation runs far faster than real time, so 0050 stays on code-reading
evidence only. Useful finding: with the JVM default `hashCode=5` (thread-local xorshift) identity hashes are *mostly reproducible* (8/8 identical even without 0040), which is
why identity-hash ordering looked intermittent in the prototype; varying `-XX:hashCode` makes the dependence deterministic to detect.

**The spec's "1 in 3 to 1 in 10 same-seed runs start from a different world state, cause unknown".** Not reproducible any more: 130 boots, 0 first-frame mismatches. Evidence for the
cause: (1) milestone 1A showed unseeded boulder scatter (`Mathf.rand`, reseeded randomly by `Team.<clinit>`) differs in 100% of fresh JVMs, so the prototype's partial rate must come
from a second, racy mechanism; (2) likely candidates, both removed here: `Mathf.rand` consumed on a wall-clock/thread schedule (construction sounds, pathfinder/formation threads)
and identity-hash iteration whose order depends on which thread hashed an object first. I cannot prove which one the prototype hit; the suite would catch either.

**Restores within one JVM diverged** - three real engine/worker causes, all fixed: (a) `PhysicsProcess.reset()` kept `pendingAdds`, so bodies of units added since the last frame joined
the next world's physics (positions drift within 100 ticks); (b) entities removed by `logic.reset()` are only freed on the next frame, and `Bullet.reset()` draws `EntityGroup.nextId()`,
shifting every later entity id by the number of old bullets; (c) pending `Core.app.post` tasks (e.g. `Pathfinder` `mainList.add`) leaked from the old world. Fixed in `resetForNewWorld`
and patch 0010. Restores are now bit-identical across fresh and long-lived JVMs.

**Still different, by design.** The continued original and a restore of its own snapshot diverge from the first checkpoint (300 ticks) after the snapshot: bullets in flight, unit AI state,
pathfinder caches and interval-timer phases are not in the save (spec: a snapshot is a branch point). Exact replay = re-simulate from the start, or restore into a fresh worker
and replay the actions after it. `Time.globalTime` is not restored (visual only). The physics generators are re-derived from the seed on restore, not restored mid-stream.

**Audit notes** (searched `core/src` for wall clock, threads, unseeded `Rand`, hash iteration). Remaining wall-clock uses are net/UI/sound only (`NetServer`, `SoundControl`, `Settings`
backups) plus `LExecutor.syncTime` (network sync); remaining unseeded `Rand`s are visual (`Fx`, `ParticleEffect`, `TriangleEffect`, `Liquid`, `SuppressionFieldAbility.draw`, `EnvRenderers`) or re-seeded
before each use (`Lightning.random`, `FlyingAI.rand`, `EnemyCoreField.rand`, `Angles.rand`, `Mathf.seedr`). Async: only `PhysicsProcess` still uses `mainExecutor` (one single-threaded task per
collision layer, joined at the start of the next frame, own `Rand`): deterministic as built and verified. Not covered: fog (deferred), cross-hardware float differences (JVM
`Math.sin`/`atan2` intrinsics could differ between CPU types; all runs here are one machine), NetServer snapshot timing once real network clients exist (the stub players bypass it).

**Housekeeping.** `build-engine.sh` now caps Gradle at 1.5 GB heap and 2 workers (keeps the engine's `--add-opens`); test JVMs run `-Xmx512m`, at most 2 at once. Test-only RPC:
`-Dmdb.debug.rpc=true` (documented in `docs/worker-rpc.md`). Spec checkboxes "Find why some same-seed runs start from a different world state" and "Exercise ControlPathfinder and
formations with commanded units" can be ticked; the owner should decide whether a 1-run-in-N residual risk at the first frame is acceptable given 0 in 130 here.

## 2026-11-05 - milestone 2A: gameplay RPC in the worker

**Done** (reference: `docs/worker-rpc.md`, "Gameplay RPC"; tests: `tests/test_worker_gameplay.py`, 35 tests, ~8 s, one JVM at a time with `-Xmx512m`).
Stub-host players (`net.server()` true, loopback connections, distinct uuids, anti-spam removed), `validate_actions`/`apply_actions` with 16 action
types, mlog validation pipeline, step events and 13 `until` conditions, scenario rules validation, name resolution with `did_you_mean`, and the
observation queries (`digest`, `map_info`, `observe_region`, `find_ores`, `list_buildings`, `list_units`, `inspect`, `power_graphs`, `wave_info`,
`team_plans`, `minimap`). A scripted play-through (move, drill, conveyors, turret, 1,800 ticks with waves) gives identical state hashes in two fresh JVMs.

**Findings and deviations from the spec**

- **A remote player's unit does not move by velocity on the server.** `SyncComp.update` interpolates it toward the last position its client reported
  (wall-clock based, `Interpolator`), and `NetServer.clientSnapshot` is what writes that position. The slot therefore plays the client: `move_unit` moves
  the unit by `unit.speed()` per tick and calls `snapInterpolation()`. Without this the unit never leaves the core.
- **`build` out of range is a warning by default**, not an error: plans queued out of range wait until the unit is near, which is how the game behaves and
  what an agent expects after `move_unit` in the same turn. `opts.range = "strict"` gives the `out_of_range` error; `opts.assume` projects the unit position.
- **groundZero's playable area is small** (`limitMapArea`: x 90..159, y 20..79) and much of it is rock. Placement outside it fails as `darkness`
  (`Build.validPlaceIgnoreUnits` consults `world.getDarkness`); `map_info.playable_area` reports it. Nothing in the area is farther than the 27.5-tile build range from the core.
- `BuildDamageEvent` fires for bullet damage only ("may not be called for all damage events"), so `building_damaged` ignores fire/status damage;
  `core_damaged` polls core health every tick and sees everything.
- The engine's `LParser` reports no line numbers and parses to a hard 1,000-statement cut-off. `mindustry.logic.MdbLogicProbe` (in the worker jar, in the engine's
  package to reach the package-private parser) records the source line of every statement and error position, and detects statements after the cut-off.
- Power node integer config toggles a link; a single-target `configure` is made idempotent ("make sure linked"), a list replaces all links.
- Conveyor auto-bridging is a simplified re-implementation (one bridge hop per blocked run, same axis, range 4); the editor's DP also handles junction avoidance.
- `team_chat` does not go through `NetClient.sendChatMessage` (it needs 500 ms of wall-clock connection age); it is logged and fires `PlayerChatEvent`.
- Daggers ignore conveyors and walls (`underBullets`/wall priority) and go for turrets and the core; the building_destroyed test uses a duo with `blockHealthMultiplier` set through `team_rules`.
- No Java unit tests: JUnit is not in the offline Gradle cache; the Python integration tests cover the worker end to end.

**Measured** (groundZero): 87k ticks/s idle, 105k with a player present, 25k with 60 extra daggers; `digest` 0.7 ms (about 1.5 KB JSON), 64x50 region 2.7 ms, minimap 19 ms; RSS 193 MB.

**Open**

- The API must re-run `add_player` after `load`/`restore` (players are dropped; a restored player unit is re-adopted by the next `add_player` of that team).
- `research_affordable` (campaign), `team_message` from world processors, PvP/multi-team slot semantics beyond distinct uuids and explicit teams are untested.
- Resource checks for `build` look only at the core now plus earlier actions of the same batch, not at plans already in the unit's queue.

## 2026-11-05 - milestone 1A: toolchain, engine build, worker skeleton

**Done.** Local Temurin JDK 17.0.21 (`.tools/jdk-17`, sha256 verified); pinned Mindustry clone (commit and archash
checked) plus Arc source at `7445105cd2` for reference; patch tool (`engine/patches/apply.py`, zero patches so far);
`engine/scripts/build-engine.sh` (Gradle 9.3.1 from the tag's wrapper, `-Pbuildversion=160.7 -PshowCommitHash`,
`:server:dist`) producing `engine/dist/mindustry-server.jar` + `engine/dist/assets/`; Java worker (`worker/`) with
JSON-RPC over stdio (`docs/worker-rpc.md`); Python `WorkerClient` and smoke tests (8 pass, ~3 s).
`engine/scripts/bootstrap.sh` from a fresh `git clone` to green tests takes ~80 s on this machine.

**Measured** (this machine, 12 cores, JDK 17, `-XX:+UseSerialGC`, `uv run engine/scripts/measure_worker.py`, 3 runs):

| Metric | groundZero | frozenForest | Spec (prototype) |
| --- | --- | --- | --- |
| JVM spawn to `info` answered | 0.7 s | 0.7 s | "2 s boot and map load" |
| `load` RPC (map load, wall) | 140-165 ms | 110-125 ms | (included above) |
| Stepping, idle map | ~115,000 ticks/s (1,900x real time) | ~108,000 ticks/s | 16-17x real time at ~1,000 units |
| RSS after stepping | 196-201 MB | 195-199 MB | 160-190 MB |
| Snapshot size | 18.5 KB | 12.6 KB | ~85 KB |
| Snapshot save / restore | 23 ms / 17-26 ms | 22 ms / 26-29 ms | ~85 ms / ~55 ms |

The stepping numbers are for maps with no units or buildings (no content to simulate), so they are an upper bound,
not comparable to the spec's 1,000-unit figure; re-measure once the gameplay RPC can spawn load. A 36,000-tick run
on `fortress` ended at game over (core destroyed, tick 20,933) after 0.24 s wall (~150k ticks/s with a few enemies).
RSS is slightly above the spec range (JVM with `-Xmx1g`, SerialGC); not tuned. Snapshot sizes are smaller because
these maps are empty of player-built structures.

**Findings and deviations**

- `sprites/block_colors.png` is not in git; it is generated by the sprite packer (`./gradlew :tools:pack`, ~16 s,
  writes it to `core/assets/sprites/`). `build-engine.sh` runs it when missing and copies the file to
  `engine/dist/assets/`. The server jar also excludes `bundles/**`, so the English bundle is copied there too.
  Maps, base parts, `logicids.dat`, `version.properties` are inside the server jar. Arc resolves from jitpack
  (cached in `.tools/gradle-home`; `--offline` works after the first build); `MDB_LOCAL_ARC=1` builds from
  `third_party/arc` instead.
- Stepping is done by a `HeadlessApplication` subclass that starts no thread (see `docs/worker-rpc.md`), not by the
  stock loop; stock `HeadlessApplication(listener, 0f, h)` free-runs and cannot be gated.
- Jar bytes are not reproducible (`version.properties` embeds the build date; `mindustry/gen/Tex.class` field order
  depends on directory order). `jar_content_sha256` in `info` excludes those two entries and matched across two
  independent builds in different directories. The game content hash matched too.
- **First-frame mismatch explained (spec: "1 in 3 to 1 in 10 same-seed runs start from a different world state").**
  On `groundZero` every fresh JVM produced a different tile hash at tick 0 because map loading scatters boulders
  with the global `Mathf.rand`, which `Team`'s static initialiser reseeds from `new Rand().nextLong()`
  (`game/Team.java:44-53`). Calling `Mathf.rand.setSeed(seed)` immediately before `world.loadMap` (done in
  `Engine.load`) made tick-0 and tick-600 hashes identical across 3 fresh JVMs (and in a pytest). The spec's
  "unknown cause" is most likely this, intermittent in the prototype because the seed was applied at a different time.
- A snapshot restored in the same JVM matches the original in every hash section except `globals`
  (`state.updateId`, not stored in the save). That is exactly the snapshot-extras work for part B.
- Several built-in sector maps hold their wave countdown behind tutorial objectives: `groundZero` has `waveTimer=false`
  and an empty loadout, `frozenForest`'s `wavetime` barely moves. Other maps (`fortress`, `maze`, `fork`) count down normally.
- Hjson-lenient parsing: the worker uses Arc's `Jval`, so a bare word like `garbage` parses as a string and yields
  `invalid_request` rather than `parse_error`. Harmless.
- Settings file in the data directory: a second boot in the same dir used to fail reading a 0-value `settings.bin`
  written by `logic.reset()`; the worker now deletes `settings*.bin` at boot.

**Open / next**

- Part B (determinism patches) can start from `engine/patches/README.md`; the state-hash parts and
  `docs/worker-rpc.md` "Snapshot" describe where extras plug in (`Engine.snapshot/restore`).
- No Java unit tests yet (Python smoke tests cover the worker end to end).
- `until` supports only `game_over`, `wave_spawned`, `tick_at_least` (`StepConditions`).

## 2026-11-05 — project created

Skeleton, AGENTS.md, spec copied to docs/spec.md. Decisions: API/MCP/CLI in Python (uv); local Temurin JDK 17 in .tools/; build from scratch (no prior prototype); scope M1-M2 then review.
