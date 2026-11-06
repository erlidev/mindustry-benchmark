# combat.status: Status effects

Chapter `combat.status`. Numbers per effect are in `status` records.

## combat.status.modifiers: What a status does
A status effect multiplies damage dealt, health (damage taken is divided by it), speed, reload rate, build speed and drag, may deal `damage` per tick (or `intervalDamage` every `intervalDamageTime` ticks), and may `disarm` the unit. Multipliers from several effects multiply together. A `permanent` effect never expires. Units that are immune to an effect (see `immune_units`) ignore it.
Source: `type/StatusEffect.java:145-168` (effect per tick; fields at the top of the class), `entities/comp/StatusComp.java:192-248`.

## combat.status.reactions: Reactions and opposites
- Applying an effect to a unit that has an *opposite* removes the old one instead (burning vs wet and freezing, melting vs wet and freezing, slow vs fast).
- Effects with an *affinity* react: shocking a wet unit deals 14 extra damage (`wet.transitionDamage`) and removes the wet; tarred extends burning (to at most 300 ticks) and melting (at most 200 ticks). Each record lists its `affinities` and `opposites`.
Source: `content/StatusEffects.java:20-34`, `content/StatusEffects.java:75-92`, `content/StatusEffects.java:142-151`, `type/StatusEffect.java:185-190`.

## combat.status.sources: Where statuses come from
Bullets apply their `status` for `statusDuration` with `statusChance`; floors apply theirs while a ground unit stands on them (deep water, tar, ice); weather applies its status to units outside; abilities and blocks can grant statuses in a radius; liquids apply theirs when they splash or hit (water: wet; cryofluid: freezing; oil: tarred; slag: melting).
Source: `entities/bullet/BulletType.java:488-534`, `world/blocks/environment/Floor.java:44`, `type/Weather.java:39`.
