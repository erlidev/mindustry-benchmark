# waves: Wave timing, composition and enemy AI

Chapter `waves`. Wave contents of the current episode come from `wave_info`; this chapter gives the rules.

## waves.countdown: Countdown
The wave counter starts at 1. The first countdown is `2 x waveSpacing` unless `initialWaveSpacing` is set; after each wave it resets to `waveSpacing`. When it hits 0 the next wave spawns (spawning wave k at counter k, then the counter becomes k+1). While `waveTimer` is on the countdown only runs if the timer is not paused: it pauses while enemies are alive when `rules.waitEnemies` is on, and also once the counter has reached `winWave` (with `winWave` > 0) while enemies remain. In the campaign the countdown is scaled by the difficulty's `waveTimeMultiplier`.
Source: `core/Logic.java:269-297`, `core/Logic.java:319-325`, `core/Logic.java:624-626`.

## waves.groups: Wave groups
Each spawn group `g` spawns at wave counter value w - 1 (index `w - 1`, with `w = state.wave`), with `unitAmount + floor(((index - begin) / spacing) / unitScaling)` units capped by `max`, only when `begin <= index <= end` and `(index - begin)` is divisible by `spacing`. Each unit gets `shields + shieldScaling x (index - begin)` shield, never below 0. Groups may fix a spawn point (`spawn`) or an effect (boss).
Source: `game/SpawnGroup.java:67-73`, `game/SpawnGroup.java:76-78`, `ai/WaveSpawner.java:62-109`.

## waves.drop-zones: Drop zones
When a ground wave lands, every building and unit within `dropZoneRadius` (default 300 world units = 37.5 tiles) of a ground spawn point that does not belong to the wave team is destroyed, and player units are pushed out of the drop zone. Do not build there.
Source: `ai/WaveSpawner.java:116-119`, `entities/comp/UnitComp.java:794`.

## waves.enemy-ai: Enemy AI
Ground units follow the flowfield to the nearest enemy core, stop moving once within half their range of it, and target the core when within range/1.3. Along the way their weapons shoot the nearest valid target in range. A fully walled path makes them stop and shoot the blocking buildings (observed in play-tests, see docs/STATUS.md). Flying units first target a core within range, otherwise walk their type's `targetFlags` list in order (a null entry means the nearest target of any kind, other entries are block categories such as generators or turrets), falling back to the core; with `rules.randomWaveAI` they pick random flags per wave instead.
Source: `ai/types/GroundAI.java:21-85`, `ai/types/FlyingAI.java:16-31`, `ai/types/FlyingAI.java:42-73`.

## waves.generated: Generated waves and difficulty
Maps without custom waves use `Waves.generate(difficulty, rand, attack, ...)`, which builds species-based groups whose size and shields grow with difficulty. Campaign difficulty (casual, easy, normal, hard, eradication) multiplies enemy health, spawn counts and wave time.
Source: `game/Waves.java:271-444`, `game/Difficulty.java:6`.

## waves.enemy-bases: Enemy bases
Attack maps give the enemy team `buildAi` (rebuilds destroyed buildings and expands, with `buildAiTier`) and `rtsAi` (forms squads of `rtsMinSquad` to `rtsMaxSquad` units, default 4 to 50, and sends them at weighted targets when their strength exceeds `rtsMinWeight` times the target's). Unit factories on the enemy side start after `unitFactoryActivationDelay`.
Source: `game/Rules.java:368`, `game/Rules.java:373`, `ai/RtsAI.java:80-86`.
