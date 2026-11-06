# units: Unit movement, mining, payloads, factories and commands

Chapter `units`. Unit stats are in `unit` records.

## units.movement: Movement classes
Mechs and tanks walk on ground and are blocked by solid tiles and deep water. Legged units with `allowLegStep` cross walls and most terrain. Naval units need liquid floor. Hovering and flying units ignore terrain (flying units also ignore buildings but can be hit by anti-air). Speed is in the record as `speed_tiles_per_s` and is reduced by floor drag (`speedMultiplier` of the floor, e.g. shallow water, tar) and status effects.
Source: `entities/EntityCollisions.java:139-142`, `entities/EntityCollisions.java:129-132`, `entities/EntityCollisions.java:134-137`.

## units.mining: Mining
A unit can mine an item when its `mineTier` is at least the item's hardness and the item is in its `mineItems`; one item takes (50 + 15 x hardness) / (`mineSpeed` x `rules.unitMineSpeed`) ticks (harder ore is slower), and the unit must stay within `mineRange` of the tile. Mined items go straight into a core within transfer range, otherwise into the unit's stack (`itemCapacity`).
Source: `entities/comp/MinerComp.java:22-25`, `entities/comp/MinerComp.java:49-57`, `entities/comp/MinerComp.java:68-122`.

## units.payloads: Payloads
A unit with a payload slot can carry another unit if the carried total plus (hitSize)^2 stays within its `payloadCapacity`, the other unit is on the same team, AI-controlled and `allowedInPayloads`. It can carry a block when size^2 x 64 (world units squared) fits. Records give `payloadTiles2` (capacity in tile^2).
Source: `entities/comp/PayloadComp.java:78-80`, `entities/comp/PayloadComp.java:82-84`.

## units.factories: Unit factories and reconstructors
A unit factory builds the unit of its chosen plan (`plans[]`: unit, time, item cost) when it holds the items and has power; the finished unit leaves with the factory's configured command. A reconstructor upgrades units entering it as listed in `upgrades` (`from>to`) in `constructTime` ticks for its item and power cost. The additional pad blocks (assemblers on Erekir) are described in `erekir`.
Source: `world/blocks/units/UnitFactory.java:400-451`, `world/blocks/units/Reconstructor.java:326-367`, `world/blocks/units/Reconstructor.java:164-166`.

## units.commands: Commands
`command_units` accepts one of: move, repair, rebuild, assist, mine, enterPayload, loadUnits, loadBlocks, unloadPayload, loopPayload. Every commandable unit has move. Builders also get rebuild and assist, miners get mine, healers get repair, payload carriers get the payload commands. A unit's available set is in the `commands` field of its record.
Source: `ai/UnitCommand.java:17`, `ai/UnitCommand.java:76-79`, `type/UnitType.java:1067-1106` (default commands assigned from capabilities).

## units.stances: Stances
Stances are toggles on a unit: stop, holdfire, pursuetarget, patrol, ram (ground units), boost (units that can boost), holdposition, mineauto; plus one stance per mineable item that restricts what a miner mines. Incompatible stances switch each other off.
Source: `ai/UnitStance.java:15`, `ai/UnitStance.java:84`.

## units.move-queues: Move queues and formations
Move targets can be queued (up to 50 points) and a patrol stance loops through them. Groups commanded together move in formation: slower units set the pace and each unit takes a slot offset from the group's centre.
Source: `ai/types/CommandAI.java:19`, `input/InputHandler.java:310-408`.
