# Scenario packs, scoring and baselines (owner guide)

Spec: "Game modes and scenario specification", "Scoring and metrics", "Fairness" (contamination). Code: `mdb/scenario.py` (loader, packs),
`mdb/scoring.py` (metrics), `mdb/refbots.py` + `mdb/refplan.py` (reference bots), `mdb/baselines.py` (`mdb baseline`),
`worker/.../ScoreStats.java` (deliveries, power, enemy core health), `worker/.../mapgen/MapGen.java` (custom maps).

## Packs

| Pack | Where | Committed | Marked |
| --- | --- | --- | --- |
| **dev** (public development pack) | `scenarios/` | yes | `pack: dev` in the YAML, `pack` in `episode.json`, `metrics.json` and results rows |
| **private** | any directory named by `MDB_PRIVATE_SCENARIOS` | never | `pack: private` (set by the loader) |

`core-v1` (`scenarios/sets/core-v1.yaml`) is the public development set, the **easy tier**: 4 lab, 4 survival, 2 attack scenarios (table in `docs/STATUS.md`).
`hard-v1` (`scenarios/sets/hard-v1.yaml`) is the **harder attack tier**, built because Sonnet 5.5 won both easy attack scenarios at 0.98-0.997:

| Scenario | Map | What is harder |
| --- | --- | --- |
| `attack/fortress` | `attack-fortress` | foundation core behind three wall lines, 14 duos, 6 hails; loadout 800 copper, 200 lead, only 100 graphite (hails and their ammo need graphite, so the agent must build coal -> graphite press lines); 6 game minutes, 90 turns, 900 tool calls |
| `attack/legion` | `attack-legion` | same base plus a ground factory (sandbox item and power sources touching it) that sends daggers at the agent's core all game, so defence and economy compete with the siege |

The reference bots (`fortress_bot` in `mdb/refbots.py`) run three coal -> graphite lines from one hover point, hand-feed hails (take a load from the core, give it out), and for `legion` also build a copper-drill router chain with duos. Both win in 6,800-9,000 ticks (raw about 1.6-1.7). Observed while building the tier: enemy turrets that shoot at a duo or hails in range did no measurable damage to them over thousands of ticks. **Cause found (2026-11-06, "Enemy turrets" below): they had no ammo.** Fortress and legion still run with unarmed turrets (see the open decision below),
so enemy *units* are what makes an attack scenario hard. Run the tier with `uv run mdb run --scenario-set hard-v1 ...`.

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
`buildAi` works (extra blocks are built within 1,200 ticks; destroyed turrets are rebuilt within 300 ticks, with ammo once `cheat` is set), `rtsAi` works (legion: the factory's daggers gather as `CommandAI` squads of >= `rtsMinSquad` = 4 and attack the agent core at about 4,600 ticks).

**Fix.** `ScenarioRules.postLoad` now loads every ammo-less item turret of a team whose `cheat` rule is set with the first ammo type of the block (`seedCheatTurrets`; `OrderedMap`, so deterministic), and `attack/outpost` and `attack/stronghold` set `cheat: true` for `crux`.
New debug RPCs `debug_turrets`, `debug_building`, `debug_damage` (test-only). Regression test: `tests/test_scenarios.py::test_enemy_turrets_of_cheating_attack_scenarios_are_armed_and_shoot`.
Reference bots are unchanged in value (hails at x 56-58 outrange the enemy duos: outpost 1.9478, stronghold 1.9485), replay is exact, determinism subset passes, three fresh JVMs of an armed fight give identical state hashes.
Side effects of `cheat` for the enemy: its blocks need no power and no consumables (`PowerGraph.update`, `BuildingComp` validity); the legion factory is already sourced, so nothing changes there.

**Open decision for the owner (not changed).** With `cheat: true` the reference bots of **fortress** and **legion** score 0.0 (seed 0: fortress 0 core damage, 11 buildings lost, tick limit; legion 92 buildings lost, 10,800 ticks; hails at x 57-58 are within the six enemy hails' 29-tile range and the
bot has no counter), so `reference - idle = 0` and the normalization breaks. Both scenarios therefore still run with unarmed enemy turrets while their briefings say "its turrets never run out of ammo". Options: (a) keep and reword the briefings
("turrets hold no ammo"); (b) arm them and rework the reference bots (hail duel: more hails earlier, walls/menders in front, hit the enemy hails first; probably needs graphite logistics tuned) and re-measure the idle/reference scale; (c) arm only the duos
(preload the duos, leave the hails empty). Outpost and stronghold, now armed, should be re-play-tested with Luna/Sonnet: expect lower scores than before for agents that build duos inside the ring's range (about 14-20 tiles from the ring).
The attack maps also have no ground spawn (`spawn_points: 0`), so `BaseBuilderAI` computes no unit path to avoid, and `waves: false` means the enemy never sends wave units (vanilla attack maps usually run waves too); both are design choices, left as they are.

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
`scoring`:

| `metric` | Needs | Raw value |
| --- | --- | --- |
| `waves_survived` | `target` (waves) | waves survived, capped at `target` (a lost game does not count the killing wave) |
| `attack` | | no win: fraction of the enemy cores' health removed (0-1); win: `1 + (1 - ticks_used / max_ticks)` (1-2) |
| `item_rate` | `items: [..]`, `window_minutes` (5) | items of those kinds delivered into the cores per game minute over the last window before the episode ends |
| `power_rate` | `window_minutes` | mean power produced (units/s) over the same window |

Tie-breaks (reported in `score.tie_breaks`, never folded into the normalized score): survival `core_hp`, `building_value_lost`, `buildings_lost`;
attack `building_value_lost`, `buildings_lost`, enemy cores left, fraction removed; production `build_value_spent`, `power_surplus_avg`.
*Building value* is the sum of the item amounts in a block's build cost (`reference/content.jsonl`), counted once per block destroyed or built.
`target` is informational for production metrics (the briefing says "a good result is about N").

Deliveries are counted by the engine's own `state.stats.coreItemCount` (`CoreBlock.java:889-894`, every item that enters the default team's core
through a block), sampled every 60 ticks by the worker (`score_stats`). Unloader loops would inflate it, so lab scenarios ban `unloader`.

Normalization is `clamp((x - idle) / (reference - idle))`; the excess over the reference is the superhuman margin (unclamped).

## Baselines

`baselines.json` (per root) is written, never typed:

```bash
uv run mdb baseline generate --set core-v1 --seeds 0,1,2           # idle + reference bots through the real MCP endpoint, all scenarios
uv run mdb baseline generate --scenarios lab/graphite-chain --bots reference
uv run mdb baseline idle|reference --scenario <id> --seeds 0,1,2   # just print
```

Each entry stores the seeds, per-seed raw values, mean, the episode ids, a `fingerprint` with its components in `fingerprint_parts`, and the date.
`load_scenario` fills `scoring.idle_baseline` / `reference` from the means (a YAML value overrides, for experiments). The components (`mdb/baselines.py`):

| Part | Hash of |
| --- | --- |
| `scenario` | the scenario YAML and its map file |
| `bots` | the syntax trees (comments and formatting do not count) of `mdb/refbots.py`, `mdb/refplan.py`, the idle and ground-zero bots in `mdb/baselines.py`, and a `bots.py` next to the scenario root |
| `engine` | benchmark revision, pinned Mindustry commit, `engine/patches/*.patch`, the game content hash in `reference/manifest.json` |
| `worker` | the worker sources that decide what actions and steps do: `StepApplication`, `StepConditions`, `ScenarioRules`, `SnapshotExtras`, `ScoreStats`, `actions/**`, `net/*.java` (not observation, spectate or campaign code) |

`tests/test_scenarios.py` fails, naming the stale part, when any of them changed without regenerating the baselines. One edit to a reference bot module invalidates
every baseline (the bots share helpers); `mdb baseline generate --set core-v1 --seeds 0,1,2` and `--set hard-v1` take about 4 minutes in total.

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
  public tools, rebuild what is destroyed, and are not tuned beyond "reasonable". Their scores are the 1.0 of the scale; stronger play is the superhuman margin.

## Campaign scenarios (`mode: campaign`, set `campaign-v1`)

Spec "Campaign mode"; code `mdb/campaign.py` (episode, scoring, checkpoints), `mdb/campaign_tools.py`, `mdb/campaign_replay.py`,
`mdb/campaign_bots.py` (picked up through `scenarios/bots.py`), worker `mdb.worker.campaign`. The agent plays the real Serpulo campaign;
the episode owns a data directory (`runs/<episode>/data`: `settings.bin` + `saves/`) and a worker JVM started with `--campaign`.

| Scenario | Start | Goal | Budget |
| --- | --- | --- | --- |
| `campaign/serpulo-full` | fresh data directory | ladder of the 29 named sectors (weight = max(1, difficulty)) 0.8 + tech tree fraction 0.2 | 20 game hours (4,320,000 ticks), 3000 turns, 30,000 calls |
| `campaign/ch1-ground-zero` | fresh | capture groundZero 0.5, base on frozenForest 0.25, six tech nodes 0.25 | 60 game minutes |
| `campaign/ch2-frozen-forest` | checkpoint `ch1-done` | capture frozenForest 0.7, four tech nodes 0.3 | 90 game minutes |

`campaign:` block (YAML): `planet: serpulo`, `checkpoint: checkpoints/<name>` (a directory under the scenario root), `ladder: all | [preset names] | none`,
`reach: [preset names]` (a base exists there), `tech: all | [node names] | none`, `weights: {ladder, reach, tech}`. Score = weighted mean of the component
fractions (0-1); `score.components` lists what was reached, `tie_breaks.ticks_used` is the campaign time (fewer is better). The hidden community presets
(46 `sector-serpulo-<id>` maps plus cruxscape, fallenVessel, geothermalStronghold = 49) never count: no tech node and no ladder entry.
Campaign time is the sum of the ticks played in all sectors (`Engine.tickOffset`); time spent in a sector the agent left is not simulated except the
universe turns that add production to the other bases.

**Checkpoints** are copies of `settings.bin` + `saves/sector-*.msav` under `scenarios/checkpoints/<name>/` with a `checkpoint.json` (sha256). Publish one from a
finished campaign episode: `uv run mdb campaign checkpoint <episode> <name>`; `ch1-done` was made from the chapter-1 reference bot. The episode copies the
checkpoint into its data directory and also keeps the copy as `runs/<episode>/campaign-start/` so that `mdb replay` does not depend on the published one.

**Replay.** `campaign.jsonl` logs every state-changing campaign call (`research`, `launch`, `mine`) with the turn it happened after; `mdb replay` restores
`campaign-start/` into a fresh JVM, re-runs `campaign_start` and interleaves those calls with `actions.jsonl`, comparing keyframe hashes, the final state
hash, the campaign score inputs and the score.

**Baselines.** `idle` = waits only; `reference` exists for ch1 (the Ground Zero tutorial: hand-mine, research, drills + routers + duos, scatter, 10 waves,
launch). The fingerprint of a campaign baseline has an extra `campaign` part (worker campaign sources, campaign modules, checkpoint hash).
