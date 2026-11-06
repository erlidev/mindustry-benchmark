# erekir: Erekir mechanics (deferred)

Chapter `erekir`. The Erekir campaign is **deferred**. Records for Erekir blocks and units exist for completeness.

## erekir.heat: Heat
Heat crafters need `heatRequirement` heat input. Efficiency = min(min(heat / requirement, 1) + `overheatScale` x max(heat - requirement, 0) / requirement, `maxEfficiency`).
Source: `world/blocks/production/HeatCrafter.java:43-92`.

## erekir.beam-nodes: Beam nodes
Beam nodes link to the first power block they hit in each of the four directions within `range` tiles; they do not auto-connect to arbitrary blocks.
Source: `world/blocks/power/BeamNode.java:241-293`, `world/blocks/power/BeamNode.java:190-196`.

## erekir.environment: Environment
A block works only where its `envRequired`, `envEnabled` and `envDisabled` flags match the planet's environment; planets set `defaultEnv`. Erekir blocks need fog-free, oxygen-free surroundings; Serpulo blocks are mostly disabled there.
Source: `world/Block.java:1053-1055`, `world/meta/Env.java:7`.

## erekir.planet-rules: Planet rules
Erekir uses the enemy team malis, always has fog, cores only accept deposits, and a destroyed core clears that team's buildings.
Source: `content/Planets.java:46-89`.
