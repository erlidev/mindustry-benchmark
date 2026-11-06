# campaign: Research, objectives and sector turns

Chapter `campaign`. The benchmark's campaign mode is a later milestone; `tech_tree` is a stub that reads `techtree.json`.

## campaign.research-cost: Research cost
Block research cost per requirement = round to 10 of (60 x m + amount^1.11 x 20 x m x item multiplier), where m = the block's `researchCostMultiplier` and amount is the build requirement. Unit research multiplies each requirement of the unit's first production step by the unit's `researchCostMultiplier` (default 50). Nodes can override with `researchCost` and a tech tree root may scale items by per-item multipliers.
Source: `world/Block.java:1284-1295`, `type/UnitType.java:1405-1427`, `content/TechTree.java:104-139`.

## campaign.objectives: Objectives
A tech node unlocks when its parent is researched, its item cost is paid and all `objectives` are met: Research (another node), Produce (have produced an item), SectorComplete, OnSector and OnPlanet. Records show them under `tech.objectives`.
Source: `game/Objectives.java:11-37`, `game/Objectives.java:39-63`, `game/Objectives.java:65-88`.

## campaign.turns: Campaign turns
Each campaign turn is 2 minutes of game time (`Vars.turnDuration`). A turn adds each other owned sector's mean production to its storage; sectors under attack are frozen.
Source: `Vars.java:127`, `game/Universe.java:151-267`.

## campaign.invasions: Invasions
With `campaignRules.sectorInvasion`, a captured sector that has been held longer than `invasionGracePeriod` (20 minutes) and has enemy bases next to it may be invaded each turn with chance 0.01 x (0.8 + 0.3 x (nearby enemy bases - 1)); an invasion turns waves on with a higher win wave.
Source: `Vars.java:129`, `Vars.java:131`, `game/Universe.java:232-258`.

## campaign.generated-sectors: Generated sectors
Procedurally generated sectors set their waves from sector threat (`Waves.generate`), and their ore/terrain from the planet generator.
Source: `maps/planet/SerpuloPlanetGenerator.java:741`.
