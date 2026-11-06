# combat.turrets: Turrets, targeting and ammo

Chapter `combat.turrets`. Per-turret numbers are in records; `ammo[].dps` is damage per second to units assuming every hit lands.

## combat.turrets.targeting: Targeting
A turret picks targets within `range` that match `targetAir` and `targetGround` (and buildings when `targetBlocks`). Among valid units the `unitSort` decides: `closest` (the default), `farthest`, `strongest`, `weakest`, `mostArmor`, `leastArmor`, `mostShield`, `leastShield` or `grouped`. If there is no unit, ground-targeting turrets shoot enemy buildings in range. Healing turrets with `targetHealing` aim at damaged friendly buildings when nothing else is in range. `minRange` blocks targets too close (artillery).
Source: `world/blocks/defense/turrets/Turret.java:654-666`, `world/blocks/defense/turrets/Turret.java:641-652`, `entities/UnitSorts.java:9`.

## combat.turrets.reload: Reload and rate of fire
A reload counter grows each tick by (ammo `reloadMultiplier`) x (base reload speed: 1 plus coolant), and the turret fires when it reaches `reload`; one trigger pull fires `shoot.shots` bullets. Damage per second = per-shot damage x shots x 60 / `reload` x ammo `reloadMultiplier`. A charge delay (`firstShotDelay`, lancer) overlaps with the reload and does not lengthen the cycle. Measured exactly for the duo (3 shots/s with copper).
Source: `world/blocks/defense/turrets/Turret.java:731-733`, `world/blocks/defense/turrets/Turret.java:740-749`.

## combat.turrets.coolant: Coolant
Supplying a coolant liquid adds `coolant amount per tick x liquid heat capacity x coolantMultiplier` to the reload counter each tick on top of the normal 1 (water on a duo: 1.4x fire rate). Any liquid with flammability under 0.1 and temperature at most 0.5 qualifies. Coolant is consumed only while the turret is reloading.
Source: `world/blocks/defense/turrets/ReloadTurret.java:28-39`, `type/Liquid.java:50`.

## combat.turrets.ammo: Item ammo
Each item adds its bullet's `ammoMultiplier` shots (default 2) to the turret's ammo, up to `maxAmmo`; the turret accepts an item only while it has room. Each shot uses `ammoPerShot`. The ammo type added last is fired first, so feeding two ammo types mixes them in last-in-first-out order. A turret with no ammo does not shoot; ammo does not need to be re-supplied if the turret never fires.
Source: `world/blocks/defense/turrets/ItemTurret.java:155-184`, `world/blocks/defense/turrets/ItemTurret.java:133-139`, `world/blocks/defense/turrets/Turret.java:684-693`.

## combat.turrets.power-liquid: Power and liquid turrets
Power turrets need their `power_per_s` satisfied: their reload rate scales with power satisfaction. Liquid turrets (wave, tsunami) shoot the liquid they hold; they put out fires on their own team's blocks within range before engaging enemies.
Source: `world/blocks/defense/turrets/PowerTurret.java:26-59`, `world/blocks/defense/turrets/LiquidTurret.java:91-118`.
