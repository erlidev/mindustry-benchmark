# Scenario packs, pass/fail scoring and sanity baselines (owner guide)

Spec: "Game modes and scenario specification", "Scoring and metrics", "Fairness" (contamination). Code: `mdb/scenario.py` (loader, packs),
`mdb/scoring.py` (metrics), `mdb/refbots.py` + `mdb/refplan.py` (reference bots), `mdb/baselines.py` (`mdb baseline`),
`worker/.../ScoreStats.java` (deliveries, power, enemy core health), `worker/.../mapgen/MapGen.java` (custom maps).

## Packs

| Pack | Where | Committed | Marked |
| --- | --- | --- | --- |
| **dev** (public development pack) | `scenarios/` | yes | `pack: dev` in the YAML, `pack` in `episode.json`, `metrics.json` and results rows |
| **private** | any directory named by `MDB_PRIVATE_SCENARIOS` | never | `pack: private` (set by the loader) |

`core-v1` (`scenarios/sets/core-v1.yaml`) is the public development set: 4 lab, 4 survival and 2 attack scenarios (table in `docs/STATUS.md`). The attack scenarios run on **official Serpulo maps**
with their shipped enemy bases (see "Official-map attack scenarios" below). There is no `hard-v1` set any more: the generated-map tier it held (`fortress`, `legion`) was retired with `outpost` and `stronghold`
(`scenarios/deprecated/README.md`); a hard official-map tier is an open item.

### Enemy turrets (ammo) - found 2026-11-06

**Symptom.** Enemy turrets did no damage to agent buildings; Sonnet and Luna won the attack scenarios easily.
**Cause (a worker/map bug, not engine behaviour).** The generated attack maps (`MapGen.attackMap/attackHard`) place the enemy turrets with `Tile.setBlock`; they start with `totalAmmo == 0` and nothing ever feeds them
(`debug_turrets crux` on a fresh load: every turret `has_ammo: false`, still 0 after 7,200 ticks; the enemy built 8 more blocks but no conveyor feeds). The scenario comments claimed `infiniteResources: true` makes "its turrets never run out of ammo"; it does not:
`infiniteResources` only waives construction costs (`BuilderComp.java:95`, `ConstructBlock.java:296`). Ammo is waived by the *different* team rule `cheat` (`TeamComp.cheating()` = `team.rules().cheat`, `entities/comp/TeamComp.java:17`;
`Turret.useAmmo` returns `peekAmmo()` without consuming, `Turret.java:683-686`; `hasAmmo` accepts an empty entry when cheating, `:715`), and a cheating turret still needs one ammo entry to start: the engine adds it in `ItemTurretBuild.onProximityAdded` (`ItemTurret.java:106-111`),
which already ran for the map's turrets before the worker applied `team_rules`. Vanilla maps do not have this problem because their turrets are saved with ammo or fed by the base (`fungalPass`, `overgrowth`: every item turret has ammo within 1,800 ticks of loading;
`BaseBuilderAI`'s schematics bring their own supply, and the legion base's buildAi-built turrets were loaded too).
**Not the cause (checked).** Targeting and damage work: with 10 graphite per enemy turret a lone agent duo (and a wall) 14 tiles from the ring dies within 300 ticks, turrets pick agent buildings and units, the agent duo also kills unfed enemy duos
(`debug_turrets`: `target`, `shooting`, `reload`). The engine patches (`engine/patches/*`) touch no turret, `Units`, targeting or timer code (pathfinder, formations, ordered sets, construct sounds, determinism hooks only), and the stub net host does not matter for server-side AI.
`buildAi` works (on the retired generated maps with `buildAi` on: extra blocks within 1,200 ticks, destroyed turrets rebuilt within 300 ticks), `rtsAi` works (legion: the factory's daggers gather as `CommandAI` squads of >= `rtsMinSquad` = 4 and attack the agent core at about 4,600 ticks).

**Resolution (owner decision, 2026-11-06).** The generated attack maps and their four scenarios were retired; the `cheat`-based ammo seeding tried first was dropped again (`ScenarioRules.seedCheatTurrets` no longer exists).
Attack scenarios now use official maps whose turrets are loaded as shipped. Test-only RPCs `debug_turrets`, `debug_building`, `debug_damage` remain. Regression test:
`tests/test_scenarios.py::test_enemy_turrets_of_attack_scenarios_are_loaded_and_shoot` (>= 80 % of the enemy turrets hold ammo 900 ticks after the load; a wall in range of a loaded turret is destroyed).

### Official-map attack scenarios

Set `core-v1` holds `attack/fungal-pass` (easy) and `attack/perilous-harbor` (hard). Both load the official map (`map: serpulo/<name>`), keep the enemy as shipped (turrets, ammo, wave timer; no `buildAi`/`rtsAi`/`cheat`; team rules set only
`infiniteResources` for the wave team, the explicit form of what `Gamemode.attack` does, spec "Engine quirk") and change the **player side only**: a siege loadout (ripples need titanium and graphite), `enemyCoreBuildRadius: 200`
(25 tiles; the maps' own 300 = 37 tiles would put every site that a ripple (36 tiles) could use inside the exclusion), `disableWorldProcessors` (tutorial logic holds the wave timer behind objectives), `limitMapArea: false` and, for Perilous Harbor,
`winWave: 0` (the sector is won by waves, the scenario by destroying all cores). The win condition is **all enemy cores destroyed**; briefings state the real base, the wave timer and the loadout. Scoring is moving to pass/fail plus tool calls (owner decision), reference bots are
shelved: `fungal-pass` keeps the one that exists as an optional regression test (`test_reference_bot_scores_and_replays_exactly`), `perilous-harbor` has idle-only baselines.

| Scenario | Enemy base (as shipped) | Limit | Bot |
| --- | --- | --- | --- |
| `attack/fungal-pass` | 2 cores (shard at (77,125), foundation at (130,205)), ~35 turrets (17 duos, 11 scatters, hails, scorches); waves from tick 24,000 every 12,000 | 108,000 ticks, 400 turns | 4 ripple stages; wins at about tick 60,500 (raw 1.44-1.54) |
| `attack/perilous-harbor` | 3 foundation cores ((211,51), (157,290), (60,268)), ~120 turrets (85 scatters, salvos, lancers, arcs, ripples, hails), ground spawns at (47,224) and (201,328), enemy units attack the lone own core from about tick 20,000; waves from tick 36,000 every 5,400 | 216,000 ticks, 600 turns | none: the siege plan (6 stages) is computed, but the home guard of the bot did not hold against the enemy units (core lost at tick 27,900) |

**Dropped candidate: Frontier.** Its enemy base is dormant: every one of the ~140 enemy turrets has `enabled == false` from the load (the map is saved that way; world processors on or off, the turrets stay disabled for 40,000 ticks and no wave ever comes),
so a ripple siege "wins" in 10,000 ticks against turrets that never fire. Not usable until it is known what wakes the base in the shipped game.

**Why artillery stages.** Every shipped turret out-ranges or equals what a starting base can field except the ripple (36.25 tiles; duo 20, hail 29.4, scatter 27.5 (air only), salvo 23.8, lancer 20.6), and anti-air turrets kill the flying builder
within seconds. The reference bots (`mdb/attack_bots.py`, `staged_siege_bot`) therefore follow a *siege plan* computed offline by `engine/scripts/plan_siege.py` from the loaded map (enemy turret positions and ranges from `debug_turrets`, free tiles from
`debug_scan`): each stage is a builder hover point outside every air-capable enemy turret, a cluster of 3-4 ripple sites outside every ground-capable one, a flight route that avoids air-capable turrets, and the turrets that must die for
the next stage to be safe (the last stage of a core reaches the core). The bot builds 4 duos and 2 ripples at home first (the waves), then per stage: fly the route, build the ripples, hand-feed graphite (fly home along the route, take 50, fly back, give),
wait for the stage's targets (or the core) to die, take the ripples down for a refund. It waits while enemy units stand on its route and uses only public tools. Plans are pasted into `SIEGE_PLANS`; regenerate after editing a scenario's rules:
`uv run engine/scripts/plan_siege.py fungalPass ripple --n 4 --min-core 27 --rules '{"fog":false,"disableWorldProcessors":true}'`.

**Not solved (open, for the owner).** The planner (`engine/scripts/plan_siege.py`, bot module `mdb/attack_bots.py`) finds no safe artillery site for the strong official bases: `saltFlats`, `overgrowth`, `extractionOutpost`, `mycelialBastion`, three of four cores of `atolls` (nuclei ringed by hails, ripples and salvos
that cover every ring site), and it reaches two of three cores of `infestedCanyons` even when accepting duels with up to six enemy hails/ripples. Those maps need an economy and an army (or kill-order play against overlapping ranges), which
no reference bot here does; a hard tier needs a different reference strategy. Also noted: the unit cap is 16 per unit type (`debug_spawn` 30 daggers leaves 16), which is why a pure unit rush cannot kill even Fungal Pass's second core; and the
wave daggers shoot down a builder crossing their path, so remote logistics on Fungal Pass slows down after tick 24,000.

### Private pack

```bash
export MDB_PRIVATE_SCENARIOS=/srv/mdb-private          # os.pathsep-separated list; ~ is expanded
ls /srv/mdb-private
#   survival/secret-1.yaml  attack/secret-2.yaml        same layout as scenarios/: <family>/<name>.yaml
#   maps/secret-*.msav                                  custom maps (map: maps/secret-1.msav)
#   sets/private-v1.yaml                                scenario sets, found by `mdb run --scenario-set private-v1`
#   baselines.json                                      written by `mdb baseline generate` (below)
#   bots.py                                             optional: REFERENCE_BOTS = {"survival/secret-1": async_bot_function}
uv run mdb baseline generate --set private-v1 --seeds 0,1,2
uv run mdb run --scenario-set private-v1 --model <id> --seeds 5
```

The loader tries the public root first, then each private root; ids must be unique across roots. A private YAML needs no `pack` key.
Scenario sets, `mdb serve`/`mdb run`, the Inspect tasks and `mdb replay` all go through the same loader. Replay does not need
the private root: `episode.json` carries the full scenario, the absolute map path and the map's sha256 (the map file must still exist
at that path, or be copied there, to replay). Run private scenarios only on the operator's machines: never mount the directory into an
agent sandbox (spec "Fairness"; `docs/harness.md` section 4). `.gitignore` already keeps `*.msav` out except `scenarios/maps/`.

## Scenario files

`id`, `title`, `pack`, `map` (built-in `serpulo/<name>` or a custom `maps/<name>.msav`), `mode` (`survival | attack`), `rules` (validated by the
worker against the v160.7 `Rules` schema), `team_rules` (per-team rules; attack scenarios set the enemy's `buildAi`, `rtsAi` and
`infiniteResources` explicitly because of the engine quirk in the spec), `slots`, `timing`, `scoring`, `briefing`.
`scoring` (owner decision 2026-11-06, replacing the spec's idle/reference normalization: "we don't need absolute scores, just whether it can pass a level or not, and maybe
the number of tool calls it needs"). **Every scenario has a pass condition.** The primary result in `metrics.json` is `passed` (bool) plus `tool_calls_to_pass`, `turns_to_pass`
and `ticks_to_pass` (the counters at the moment the condition first held, the passing call included; `null` when it never did). The raw metric stays as a secondary diagnostic
(`score.raw`, with `score.tie_breaks`). Reaching the goal ends the episode (`finish_reason: passed` for the live ones).

| `metric` | Needs | Passes when | Raw diagnostic |
| --- | --- | --- | --- |
| `waves_survived` | `target` (waves) | the wave counter reaches `target` with no enemies left while a core stands (the engine's win) | waves survived, capped at `target` (a lost game does not count the killing wave) |
| `attack` | | every enemy core is destroyed | no win: fraction of the enemy cores' health removed (0-1); win: `1 + (1 - ticks_used / max_ticks)` (1-2) |
| `item_rate` | `items: [..]`, `target` (per game minute), `window_minutes` (5) | the items delivered into the cores per game minute reach `target` over a full window (checked after every `wait`; the episode ends then) | that rate over the last window |
| `power_rate` | `target` (units/s), `window_minutes` | mean power produced over a full window reaches `target` | the mean over the last window |
| `campaign` | the `campaign:` block | every sector in `campaign.ladder` is captured (`ladder: all` = the 29 named sectors) | weighted share of ladder, reach and tech goals |

`passed` is `false` for an episode that ends any other way (core lost, budget out, resigned). The briefing's `objective` states the pass condition and says that the effort is reported.
`target` is the pass threshold for production metrics (a scenario must set it; the reference bots meet it with some margin). Campaign episodes also report `milestones`: one
`{sector, tool_calls, turns, ticks}` per sector captured during the run (a `wait` always stops on a capture, `sector_captured` event); on `serpulo-full` that list is the result
below the single pass/fail bit.

Tie-breaks (reported in `score.tie_breaks`, secondary): survival `core_hp`, `building_value_lost`, `buildings_lost`;
attack `building_value_lost`, `buildings_lost`, enemy cores left, fraction removed; production `build_value_spent`, `power_surplus_avg`; campaign `ticks_used`.
*Building value* is the sum of the item amounts in a block's build cost (`reference/content.jsonl`), counted once per block destroyed or built.

Deliveries are counted by the engine's own `state.stats.coreItemCount` (`CoreBlock.java:889-894`, every item that enters the default team's core
through a block), sampled every 60 ticks by the worker (`score_stats`). Unloader loops would inflate it, so lab scenarios ban `unloader`.

`mdb leaderboard` reports, per scenario and model: the pass rate over seeds with a 95% Wilson interval and the median tool calls (turns, ticks) among the passes, next to the raw mean
and the existing efficiency columns (`docs/harness.md`). There is no normalization, superhuman margin or bootstrap any more.

## Sanity baselines

`baselines.json` (per root) is written, never typed, and **no longer feeds any score**. It records two sanity runs per scenario: the `idle` bot (only `wait`) must *fail* and a
scenario's `reference` bot (scripted, optional; official-map attack scenarios may have none) should *pass*:

```bash
uv run mdb baseline generate --set core-v1 --seeds 0,1,2           # idle + reference bots through the real MCP endpoint, all scenarios
uv run mdb baseline generate --scenarios lab/graphite-chain --bots reference
uv run mdb baseline idle|reference --scenario <id> --seeds 0,1,2   # just print
```

Each entry stores per bot the seeds, `passed` per seed, `pass_rate`, `tool_calls_to_pass`, the raw diagnostics and the episode ids, plus a `fingerprint` with its components in
`fingerprint_parts` and the date. The components (`mdb/baselines.py`) say what the bots ran against and are informational (a stale entry does not fail anything; regenerate when you want the record to match):

| Part | Hash of |
| --- | --- |
| `scenario` | the scenario YAML and its map file |
| `bots` | the syntax trees (comments and formatting do not count) of `mdb/refbots.py`, `mdb/refplan.py`, `mdb/attack_bots.py`, the idle and ground-zero bots in `mdb/baselines.py`, and a `bots.py` next to the scenario root |
| `engine` | benchmark revision, pinned Mindustry commit, `engine/patches/*.patch`, the game content hash in `reference/manifest.json` |
| `worker` | the worker sources that decide what actions and steps do: `StepApplication`, `StepConditions`, `ScenarioRules`, `SnapshotExtras`, `ScoreStats`, `actions/**`, `net/*.java` (not observation, spectate or campaign code) |

`tests/test_scenarios.py` checks the recorded runs (idle fails, reference passes) and the reference bots are replay-verified in the suite. Known gap: the generic survival reference bot reaches wave 13 of 15 on `survival/frozen-forest-15` and does not pass it (listed in `REFERENCE_DOES_NOT_PASS`).

## Agent-facing rules that scenarios can set

* **Hand transfers** (`transfer_items`) follow human parity (AGENTS.md): in range, one item type up to the unit's capacity, take and give as separate actions, deposits spaced by the
  destination's engine deposit cooldown in game time (`rules.itemDepositCooldown` 0.5 s, `Block.depositCooldown` 1-2 s on some turrets). Hand-feeding turrets is therefore legal but costs game time per deposit.
  Scenarios that measure automated logistics (the four labs) set the engine rule `onlyDepositCore: true`, so hand deposits go to cores only; deliveries into the core by hand never count towards `item_rate`
  anyway (`CoreBuild.handleStack` does not touch `coreItemCount`, only `handleItem` from blocks does).
* **Map objectives** (`show_objectives`, default true): the active `MapObjectives` of the map (tutorial prompts on Ground Zero, Frozen Forest...) appear in the briefing and status digest as
  `untrusted_text` with progress and marker positions. Set `show_objectives: false` only when a map's objectives would mislead (none of the dev scenarios do).
* `get_map_info` always describes the enemy approach (spawns, route, walking times); there is no switch because it is public in the game.

## Maps and reference bots

* Built-in Serpulo maps are used as shipped; two maps hold their wave timer behind world-processor tutorial logic, so those scenarios set
  `disableWorldProcessors: true` (frozenForest, craters, stainedMountains) together with `waveTimer`, `initialWaveSpacing`, `waveSpacing`, `winWave`
  and a loadout. Ground Zero needs no such rule (its objectives only gate the timer).
* Custom maps (`scenarios/maps/*.msav`) come from `uv run mdb mapgen` (Java `MapGen`, rectangles of ore on a flat floor, border walls; `genfilters=[]` so
  the engine does not scatter random ores at load). The saved file contains a timestamp; a test compares the loaded state hash instead of the bytes.
  The engine's `enemyCoreBuildRadius` default (50 tiles) would forbid building within hail range of an enemy core, so attack scenarios set it to 160 units.
* Reference bots (`REFERENCE_BOTS`) are *layout runners*: a fixed priority list of build steps with exact coordinates (labs), a terrain planner
  (`refplan.py`: copper field + belt + router chains with duos beside the routers; survival), or a hail battery hand-fed with graphite (attack). They use only
  public tools, rebuild what is destroyed, and are not tuned beyond "reasonable". They show that a scenario is passable with the public tools and serve as regression tests; they are not a scale.

## Campaign scenarios (`mode: campaign`, set `campaign-v1`)

Spec "Campaign mode"; code `mdb/campaign.py` (episode, scoring, checkpoints), `mdb/campaign_tools.py`, `mdb/campaign_replay.py`,
`mdb/campaign_bots.py` (picked up through `scenarios/bots.py`), worker `mdb.worker.campaign`. The agent plays the real Serpulo campaign;
the episode owns a data directory (`runs/<episode>/data`: `settings.bin` + `saves/`) and a worker JVM started with `--campaign`.

| Scenario | Start | Passes when | Budget |
| --- | --- | --- | --- |
| `campaign/serpulo-full` | fresh data directory | all 29 named sectors captured (practically: report the `milestones` list) | 20 game hours (4,320,000 ticks), 3000 turns, 30,000 calls |
| `campaign/ch1-ground-zero` | fresh | groundZero captured (the episode ends there) | 60 game minutes |
| `campaign/ch2-frozen-forest` | checkpoint `ch1-done` | frozenForest captured. The map holds its wave timer behind the objective chain (world processor: `getflag done` -> `setrule waveTimer`), so waves start once the chain up to the Arc is built; research of graphite-press, combustion-generator, power-node, battery and arc is part of that chain | 90 game minutes |

`campaign:` block (YAML): `planet: serpulo`, `checkpoint: checkpoints/<name>` (a directory under the scenario root), `ladder: all | [preset names] | none` (**the sectors that must be captured to pass**),
`reach: [preset names]` (a base exists there), `tech: all | [node names] | none`, `weights: {ladder, reach, tech}` (the last three only shape the secondary `score.raw`: weighted mean of the component
fractions, 0-1; `score.components` lists what was reached). `tie_breaks.ticks_used` is the campaign time. The hidden community presets
(46 `sector-serpulo-<id>` maps plus cruxscape, fallenVessel, geothermalStronghold = 49) never count: no tech node and no ladder entry.
Campaign time is the sum of the ticks played in all sectors (`Engine.tickOffset`); time spent in a sector the agent left is not simulated except the
universe turns that add production to the other bases.

**Checkpoints** are copies of `settings.bin` + `saves/sector-*.msav` under `scenarios/checkpoints/<name>/` with a `checkpoint.json` (sha256). Publish one from a
finished campaign episode: `uv run mdb campaign checkpoint <episode> <name>`; `ch1-done` was made from the chapter-1 reference bot. The episode copies the
checkpoint into its data directory and also keeps the copy as `runs/<episode>/campaign-start/` so that `mdb replay` does not depend on the published one.

**Replay.** `campaign.jsonl` logs every state-changing campaign call (`research`, `launch`, `mine`) with the turn it happened after; `mdb replay` restores
`campaign-start/` into a fresh JVM, re-runs `campaign_start` and interleaves those calls with `actions.jsonl`, comparing keyframe hashes, the final state
hash, the campaign score inputs and the score.

**Reference bots.** Only chapter 1 has one (the Ground Zero tutorial: hand-mine, research, drills + routers + duos, scatter, 10 waves, launch); the ch2 and serpulo-full bots were shelved
(owner, 2026-11-06) now that scores are pass/fail. Their idle runs are the sanity baselines (fail).
