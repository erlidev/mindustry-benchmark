# production: Drills, pumps and crafters

Chapter `production`. Formulas behind the `calc` rates in block records; all checked by `refgen --verify`.

## production.drills: Drills
Ticks for one item with one ore tile under the drill = (`drillTime` + 50 x item hardness) / (per-item multiplier, default 1). With `n` ore tiles the drill produces `60 x n / ticks` items per second, so a 2x2 mechanical drill on 4 copper tiles makes 0.369 items/s. With the optional water boost the rate is multiplied by `liquidBoostIntensity`^2 (1.6^2 = 2.56 for the standard drills) at full warmup. Warmup takes about 70 ticks to ramp, so short measurements read low. A drill stops while it holds `itemCapacity` items, so it must be emptied by a conveyor, core or turret next to it.
Source: `world/blocks/production/Drill.java:170-172`, `world/blocks/production/Drill.java:287-325` (`lastDrillSpeed`, `progress`).

## production.drill-ores: What a drill mines
A drill mines only items whose hardness is at most its `tier`. Under mixed ores it mines one item: items that are not `lowPriority` always beat low-priority ones (sand and scrap are low priority), then the item with the most tiles wins, ties go to the higher item id. Only the tiles of the winning item count. Wall ores need wall drills (Erekir).
Source: `world/blocks/production/Drill.java:198-229`, `world/blocks/production/Drill.java:231-235`, `type/Item.java:39`.

## production.pumps: Pumps
A pump produces `pumpAmount` liquid per tile per tick (x 60 per second) from the floor's liquid and needs one single liquid type under its footprint; shallow water, tar and similar floors differ in `liquidMultiplier`. Solid pumps (water extractor, oil extractor, cultivator-like blocks) work on any non-liquid floor with `baseEfficiency` plus the floor attribute (water, oil), scaled by power satisfaction; sand under them lowers water output. A pump idles when its tank is full.
Source: `world/blocks/production/Pump.java:84-96`, `world/blocks/production/Pump.java:110-197`, `world/blocks/production/SolidPump.java:122-141`.

## production.crafters: Crafters
A generic crafter makes one craft every `craftTime` ticks at 100% efficiency, consuming its inputs at the end of the craft and adding its outputs. It does not consume while any output item would overflow `itemCapacity`, and liquid outputs flow continuously at the output rate x efficiency. Efficiency is the minimum of its input satisfactions (power satisfaction, liquid availability), so a half-powered smelter runs at half speed. `calc.in_per_min` and `calc.out_per_min` are the full-efficiency rates. Crafters hand outputs to adjacent blocks by dumping, including conveyors that point away from them.
Source: `world/blocks/production/GenericCrafter.java:205-234`, `world/blocks/production/GenericCrafter.java:237-266`, `world/blocks/production/GenericCrafter.java:308-333`.

## production.separators: Separators and attribute crafters
A separator consumes its inputs per craft and produces exactly one item chosen at random weighted by `results` (the weight is the stack amount), so long-run output per item is weight / total weight. Attribute crafters (cultivator, spore press variants, vents on Erekir) run at efficiency `baseEfficiency + min(maxBoost, boostScale x sum of the floor attribute under the block)`, plus the environment's attribute.
Source: `world/blocks/production/Separator.java:130-168`, `world/blocks/production/AttributeCrafter.java:99-101`.

## production.efficiency: Efficiency
Every rate in the game is multiplied by the building's efficiency: the product of power satisfaction and the other required consumers, times the booster and overdrive multipliers. A consumer with no power at all does nothing. Optional consumers (water for drills, silicon for menders) only add their multiplier while they are supplied.
Source: `entities/comp/BuildingComp.java:1950-2011`, `world/consumers/ConsumePower.java:38-40`.
