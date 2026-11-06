# construction: Building, deconstructing and placement rules

Chapter `construction`. Everything that happens between queueing a plan with `build` and a finished block.

## construction.build-time: Build time
Build time in ticks = sum over requirements of amount x `Item.cost`, times the block's `buildCostMultiplier`; a block without requirements takes 20 ticks. `refgen` records it as `buildTime` and as seconds in `calc` (`build_s_speed1` for a builder with build speed 1, `build_s_alpha` for the default `alpha` core unit).
Source: `world/Block.java:1453-1464`.

## construction.build-speed: Build speed
Construction progress per tick = builder `buildSpeed` x unit build-speed multiplier x team build-speed rule / (`buildTime` x `rules.buildCostMultiplier`). With infinite resources (`sandbox`, `rules.infiniteResources`) a plan finishes the first time the builder works on it, so construction time is only meaningful in games with resource costs. Measured: a ripple takes 9.0 s with `alpha` (build time 270 ticks / speed 0.5 = 540 ticks).
Source: `entities/comp/BuilderComp.java:211` (rate), `world/blocks/ConstructBlock.java:453` (cost scaling), `world/blocks/ConstructBlock.java:310-334`.

## construction.paying: Paying for builds
Items leave the core in proportion to progress while the builder works; for every requirement the amount is `round(rules.buildCostMultiplier x amount)`. If the core lacks an item the progress that step is limited by what the core holds, so the build stalls until you supply it. Blocks with a placement limit (`blockLimits`) can refuse to finish.
Source: `world/blocks/ConstructBlock.java:280-335`, `world/blocks/ConstructBlock.java:403-439`.

## construction.deconstruct: Deconstruction
Deconstructing runs at the same speed as building and gives back `rules.deconstructRefundMultiplier` (default 0.5) of the cost, only for items that are unlocked and only up to the core's storage capacity. Instant-deconstruct blocks refund nothing.
Source: `world/blocks/ConstructBlock.java:337-401`, `game/Rules.java:121`.

## construction.replace: Replacing blocks
A block can be placed over another if the old block is `alwaysReplace`, or if both share a non-none `group` and either have the same size or the new one is at least as large within the same subclass (or the group allows `anyReplace`). A block replaces itself only when it is rotatable (rotating in place). Conveyor upgrades (conveyor to titanium-conveyor) work this way; so do walls of one family.
Source: `world/Block.java:795-800`.

## construction.core-upgrade: Core upgrades
A core can be placed on a smaller core (same or larger size, not itself) to upgrade it, and the upgrade is instant once the build is begun. The player's team must hold the full cost in the core.
Source: `world/blocks/storage/CoreBlock.java:180-183`, `world/blocks/storage/CoreBlock.java:186-203`, `world/blocks/storage/CoreBlock.java:206-226`.

## construction.placement: When placement is rejected
A plan is invalid when any of these hold (the server API reports a `reason`):
- an enemy core is within `rules.enemyCoreBuildRadius` (default 400 world units = 50 tiles), or with `polygonCoreProtection` the nearest protected core is not yours;
- `rules.placeRangeCheck` is on (default off) and an enemy building lies within the block's `placeOverlapRange` (turrets use their range);
- the block is banned, hidden or not allowed on this planet's environment (`isPlaceable`);
- the target tile is out of bounds, darkness is 3 or more (solid rock and tiles outside `limitMapArea`), or the footprint touches deep water unless the block is `floating`, `requiresWater` or `placeableLiquid`;
- the floor forbids building (`placeableOn` false), the tile is not interactable for your team, or an existing building cannot be replaced (see `construction.replace`);
- the block `requiresWater` and the floor does not drop water;
- `rules.blockLimits` for the block is reached (non-AI teams only);
- a solid block would overlap a unit standing on the tile.
Source: `world/Build.java:183-273`, `world/Build.java:173-175`, `world/Build.java:275-277`, `world/Block.java:1035-1037`, `world/Block.java:1044-1050`, `game/Rules.java:125`.

## construction.unit-cap: Unit cap
Unit cap = `rules.unitCap` plus the sum of `unitCapModifier` of the team's blocks (cores add to it) when `rules.unitCapVariable` is on (default), counted per unit type, not in total. A factory stops producing a type at the cap. Units whose type has `useUnitCap` false are exempt.
Source: `entities/Units.java:119-125`, `entities/Units.java:115-117`.
