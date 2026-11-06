# support: Menders, overdrive, shields and repair

Chapter `support`. Projectors affect buildings in range; numbers are in block records.

## support.menders: Menders
Every `reload` ticks (charge builds at the rate the mender is warmed up, so the first pulse is slightly late) a mender heals every damaged building within `range` by `healPercent` of its max health x efficiency. Silicon (phase fabric for projectors that take it) is an optional consumer that adds `phaseBoost` to the percentage and `phaseRangeBoost` to the range while supplied, one item per `useTime` ticks. Several menders stack. Enemy suppression fields stop healing.
Source: `world/blocks/defense/MendProjector.java:93-123`.

## support.overdrive: Overdrive projectors
Every `reload` ticks an overdrive projector gives each building in range (with `canOverdrive` true) a time scale of `speedBoost` (more with phase fabric) that lasts `reload + 1` ticks. Overlapping projectors do not stack: a building takes the highest intensity that reaches it. A building at time scale s runs its update logic s times faster, so crafters, drills, turrets and generators produce s times more, and consume s times more.
Source: `world/blocks/defense/OverdriveProjector.java:97-121`, `entities/comp/BuildingComp.java:467-474`.

## support.force-projector: Force projectors
The shield absorbs bullets that enter its hexagon: each hit adds the bullet's damage to `buildup`. When buildup reaches `shieldHealth` (plus the phase boost) the shield breaks, and stays down until the buildup has drained back to 0 at `cooldownBrokenBase` per tick. Buildup drains at `cooldownNormal` per tick while intact; supplying coolant multiplies that by `cooldownLiquid` x (1 + 0.9 x (heat capacity - 0.4)). When the shield breaks, buildup is set to `shieldHealth` and drains at `cooldownBrokenBase` (also multiplied by coolant) until it reaches 0, when the shield returns. A broken shield lets everything through.
Source: `world/blocks/defense/ForceProjector.java:207-257`.

## support.repair-points: Repair points and towers
A repair point heals the nearest damaged friendly unit within `repairRadius` by `repairSpeed` health per tick. Repair towers (Erekir) heal all units in range.
Source: `world/blocks/units/RepairTurret.java:187-218`.
