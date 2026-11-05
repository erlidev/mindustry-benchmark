# Status log (newest first)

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
