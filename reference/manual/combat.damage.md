# combat.damage: Damage, armor and multipliers

Chapter `combat.damage`. Bullet, weapon and ammo numbers are in records; this chapter says what happens to a hit.

## combat.damage.armor: Armor
Damage taken by a unit or building = max(damage - armor, 0.1 x damage), so armor can never reduce a hit below 10%. Weak bullets are nearly useless against heavy armor (duo graphite, damage 18, deals 4 per hit to a wall with armor 14). Bullets flagged `pierceArmor` skip armor entirely. For buildings the armor used is `block.armor` x the bullet's `armorMultiplier` x `blockArmorMultiplier`.
Source: `entities/Damage.java:663-665`, `Vars.java:133`, `entities/comp/BuildingComp.java:1761-1777`.

## combat.damage.units: Damage to units
For a unit, armor is applied first, then the result is divided by the unit's status `healthMultiplier` and the team's `rules.unitHealth` multiplier; what is left is taken from the shield first, then from health. Pierce damage (`damagePierce`) skips armor but not the multipliers.
Source: `entities/comp/ShieldComp.java:28-31`, `entities/comp/ShieldComp.java:57-81`.

## combat.damage.buildings: Damage to buildings
A bullet that hits a building deals `damage` x `buildingDamageMultiplier` (lancer beams: 0.25), reduced by the block's armor as above, then divided by the team's `blockHealthMultiplier` rule. Splash damage reaches buildings through a falloff that lowers it with distance and when other blocks stand in the way, so the full splash number of artillery is an upper bound against buildings (measured: a hail with graphite deals about 58% of its listed damage per second to a single wall) while it applies at close to full value to units near the centre of the explosion (falloff 0.4 at the edge).
Source: `entities/comp/BuildingComp.java:1761-1777`, `entities/comp/BuildingComp.java:2066-2088`, `entities/Damage.java:656-660`.

## combat.damage.rules: Rule multipliers
`Rules` has global multipliers for unit damage, unit health, unit cost, unit build speed and mining speed, for block health and block damage, and for build speed, build cost and deconstruction refund; most also exist per team under `rules.teams`. Use `rules_summary` to see which are non-default in this episode.
Source: `game/Rules.java:87`, `game/Rules.java:113`, `game/Rules.java:302-304`, `game/Rules.java:330-332`.

## combat.damage.explosions: Death explosions
Destroyed units and buildings explode in proportion to the flammability and explosiveness of the items and liquids they carry or hold, and stored power, but only when `rules.damageExplosions` is on (default on). A full battery bank or a reactor makes a large blast; a core full of copper makes none.
Source: `entities/comp/UnitComp.java:884-949`, `entities/comp/BuildingComp.java:1490-1539`.
