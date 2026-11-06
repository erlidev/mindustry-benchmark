# liquids: Liquid transport

Chapter `liquids`. Pumps are in `production.pumps`; coolant for turrets in `combat.turrets`.

## liquids.flow: Flow between blocks
Each tick a block pushes to the next block `min(clamp(own fill x liquidPressure - next fill) x own capacity, own amount)`, limited by the free space of the next block, where fill is amount / capacity. Liquid therefore flows downhill in fill fraction and levels out; long conduits are slow to fill and a higher `liquidPressure` pushes harder.
Source: `entities/comp/BuildingComp.java:943-983`, `entities/comp/BuildingComp.java:891-913`.

## liquids.conduits: Conduits and bridges
A conduit accepts only the liquid it already holds, or any liquid while it holds less than 0.2 units, and never from the block it faces. It moves liquid forward only. Plated (armored) conduits additionally accept only from other conduits, liquid bridges and junctions, or from directly behind. Liquid junctions, routers and bridges behave like their item versions.
Source: `world/blocks/liquid/Conduit.java:241-245`, `world/blocks/liquid/Conduit.java:248-257`, `world/blocks/liquid/ArmoredConduit.java:23-27`.

## liquids.leaks: Leaks
A conduit whose front tile has no building and is passable leaks: each tick it moves `amount / 1.5` of its contents into a puddle on that tile. Plated (armored) conduits, and any block that outputs through `dumpLiquid`, do not leak. Puddles of flammable or hot liquids burn; water puddles extinguish fires.
Source: `entities/comp/BuildingComp.java:928-941`, `world/blocks/liquid/Conduit.java:43`.

## liquids.mixing: Reactions between liquids
When a block pushes a liquid into a block holding a different one, the engine checks both: if one is flammable (> 0.3) and the other hot (temperature > 0.7) both blocks take continuous damage and start fires; if one is hot (> 0.7) and the other cold (< 0.55) the pushed liquid boils away. Nothing moves in that case.
Source: `entities/comp/BuildingComp.java:943-983` (reaction branch after the flow).

## liquids.coolant: Coolant
Any liquid with `coolant` true, flammability under 0.1 and temperature at most 0.5 counts as coolant for turrets and many blocks (`ConsumeCoolant`). A turret adds `coolant amount x heat capacity x coolantMultiplier` to its reload counter each tick on top of the normal 1 per tick (see `combat.turrets`).
Source: `world/consumers/ConsumeCoolant.java:8-14`, `world/blocks/defense/turrets/ReloadTurret.java:28-39`.
