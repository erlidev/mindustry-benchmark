# fog: Fog of war (deferred)

Chapter `fog`. Fog of war is **deferred**: this benchmark version rejects `fog: true`. These notes document what the engine does so records that mention `fogRadius` make sense.

## fog.rules: Fog rules
`rules.fog` hides enemy units and buildings outside your vision; `staticFog` additionally keeps undiscovered terrain dark. Not available in this benchmark version.
Source: `game/Rules.java:201`, `game/Rules.java:203`.

## fog.vision: Vision
Vision comes from units (`fogRadius`), blocks with a `fogRadius` such as the radar, and turrets (out to their range x `fogRadiusMultiplier`). A unit that is shooting is revealed to the other team.
Source: `type/UnitType.java:151`, `world/Block.java:353`, `world/blocks/defense/turrets/Turret.java:427`.
