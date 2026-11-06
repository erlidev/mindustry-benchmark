# Scenario packs, scoring and baselines (owner guide)

Spec: "Game modes and scenario specification", "Scoring and metrics", "Fairness" (contamination). Code: `mdb/scenario.py` (loader, packs),
`mdb/scoring.py` (metrics), `mdb/refbots.py` + `mdb/refplan.py` (reference bots), `mdb/baselines.py` (`mdb baseline`),
`worker/.../ScoreStats.java` (deliveries, power, enemy core health), `worker/.../mapgen/MapGen.java` (custom maps).

## Packs

| Pack | Where | Committed | Marked |
| --- | --- | --- | --- |
| **dev** (public development pack) | `scenarios/` | yes | `pack: dev` in the YAML, `pack` in `episode.json`, `metrics.json` and results rows |
| **private** | any directory named by `MDB_PRIVATE_SCENARIOS` | never | `pack: private` (set by the loader) |

`core-v1` (`scenarios/sets/core-v1.yaml`) is the public development set: 4 lab, 4 survival, 2 attack scenarios (table in `docs/STATUS.md`).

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

Each entry stores the seeds, per-seed raw values, mean, the episode ids, a `fingerprint` (hash of the scenario file and map) and the date.
`load_scenario` fills `scoring.idle_baseline` / `reference` from the means (a YAML value overrides, for experiments). `tests/test_scenarios.py`
fails when a scenario or map changed without regenerating its baselines. Regenerate after changing a reference bot too (the fingerprint does not cover bot code).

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
