package mdb.worker.refgen;

import arc.struct.*;
import arc.util.serialization.*;
import mindustry.ctype.*;
import mindustry.world.meta.*;

import java.util.*;

/**
 * Stat coverage checklist (spec: "the Stats keys still serve as a coverage checklist"). The engine's {@code Stats} are UI
 * callbacks and cannot be serialized, but their <em>keys</em> say which numbers the game shows for an entry. Each key maps
 * to the record fields that carry that number; an entry whose stat key has none of its record fields present is a gap.
 * Paths are record keys ({@code health}) or {@code calc.*} keys; a trailing {@code *} matches any key with that prefix.
 */
final class Coverage{
    private Coverage(){}

    static final Map<String, String[]> MAP = new LinkedHashMap<>();

    static{
        m("health", "health");
        m("armor", "armor");
        m("size", "size");
        m("displaySize", "displaySize");
        m("buildTime", "buildTime", "calc.build_s_speed1");
        m("buildCost", "cost");
        m("memoryCapacity", "memoryCapacity");
        for(String s : new String[]{"explosiveness", "flammability", "radioactivity", "charge", "heatCapacity", "viscosity", "temperature"}) m(s, s);
        m("flying", "flying");
        m("speed", "speed_tiles_per_s", "speed", "calc.items_per_s*", "move");
        m("buildSpeed", "buildSpeed");
        m("mineSpeed", "mineSpeed");
        m("mineTier", "mineTier");
        m("payloadCapacity", "payloadLimit", "payloadTiles2", "maxPayloadSize");
        m("baseDeflectChance", "chanceDeflect");
        m("lightningChance", "lightningChance");
        m("lightningDamage", "lightningDamage");
        m("abilities", "abilities");
        m("canBoost", "canBoost");
        m("boostingspeed", "boost_speed_tiles_per_s");
        m("maxUnits", "unitCapModifier");
        m("damageMultiplier", "damageMultiplier");
        m("healthMultiplier", "healthMultiplier");
        m("speedMultiplier", "speedMultiplier");
        m("reloadMultiplier", "reloadMultiplier");
        m("buildSpeedMultiplier", "buildSpeedMultiplier");
        m("reactive", "reactive", "affinities", "opposites");
        m("healing", "damage_per_s");
        m("immunities", "immunities", "immune_units");
        m("itemCapacity", "itemCapacity");
        m("itemsMoved", "calc.items_per_s*", "calc.max_items_per_s", "instantTransfer", "speed");
        m("launchTime", "launchTime");
        m("maxConsecutive", "maxConsecutive");
        m("liquidCapacity", "liquidCapacity");
        m("powerCapacity", "in.buffer");
        m("powerUse", "calc.power_s", "in.power_per_s", "powerUse");
        m("powerDamage", "damage", "in.power_per_s");
        m("powerRange", "laserRange", "range", "range_tiles");
        m("powerConnections", "maxNodes");
        m("basePowerGeneration", "calc.power_s");
        m("meltdownTime", "itemDuration", "heating");
        m("warmupTime", "warmupSpeed", "warmupRate");
        m("tiles", "calc.tiles", "attribute", "calc.ore", "calc.wall_ore");
        m("input", "in", "calc.in_per_min", "calc.liquid_in_per_s", "cost");
        m("output", "maxBlockSize", "plans", "upgrades", "heatOutput", "itemsPerSecond", "out", "results", "calc.out_per_min*", "calc.liquid_out_per_s", "liquid_out_per_s", "result", "output", "calc.per_s*", "calc.liquid_per_s*", "unitType");
        m("productionTime", "reload", "itemUseTime", "calc.craft_s", "craftTime", "itemDuration", "calc.time_s");
        m("maxEfficiency", "maxEfficiency", "maxBoost", "maxHeatEfficiency");
        m("drillTier", "tier", "calc.ore", "calc.wall_ore");
        m("drillSpeed", "calc.ore", "calc.wall_ore", "calc.per_s_full", "drillTime");
        m("linkRange", "range", "range_tiles", "laserRange");
        m("instructions", "instructionsPerTick");
        m("weapons", "weapons", "buildSpeed");
        m("bullet", "ammo", "weapons");
        m("speedIncrease", "speedBoost");
        m("repairTime", "reload", "calc.heal_pct_per_s");
        m("repairSpeed", "repairSpeed", "healPercent", "calc.heal*", "healAmount", "force");
        m("range", "range_tiles", "repairRadius_tiles", "radius_tiles", "range", "laserRange", "maxRange_tiles");
        m("shootRange", "range_tiles", "range");
        m("inaccuracy", "inaccuracy");
        m("shots", "shots");
        m("reload", "reload");
        m("crushDamage", "crushDamage");
        m("legSplashDamage", "legSplashDamage");
        m("targetsAir", "targets", "targetAir");
        m("targetsGround", "targets", "targetGround");
        m("damage", "bulletDamage", "intervalDamage", "damage", "ammo", "weapons", "damage_per_s");
        m("status", "status", "effect", "ammo");
        m("frequency", "intervalDamageTime", "reload");
        m("ammo", "ammo");
        m("ammoCapacity", "maxAmmo", "ammoCapacity");
        m("ammoUse", "ammoPerShot");
        m("shieldHealth", "shieldHealth");
        m("cooldownTime", "cooldownTime", "cooldownNormal", "cooldownBrokenBase");
        m("regenerationRate", "cooldownNormal", "healPercent", "calc.heal*");
        m("activationTime", "activationTime", "phaseUseTime", "useTime");
        m("moduletier", "tier", "moduleTier");
        m("unittype", "unitType");
        m("receiveRate", "maxPayloadSize", "reload");
        m("booster", "optional");
        m("boostEffect", "optional", "liquidBoostIntensity", "speedBoostPhase", "phaseBoost");
        m("affinities", "attribute", "affinities");
        m("opposites", "opposites");
    }

    private static void m(String stat, String... fields){
        MAP.put(stat.toLowerCase(Locale.ROOT), fields);
    }

    static Jval statKeys(){
        Jval a = Jval.newArray();
        for(Stat s : Stat.all) a.add(s.name);
        return a;
    }

    /** Stats whose record field is omitted at its default (absent = 0/false/1): never reported as a gap. */
    static final Set<String> IMPLICIT = Set.of("size", "armor", "flying", "canboost", "targetsair", "targetsground", "inaccuracy", "itemcapacity",
        "itemsmoved", "payloadcapacity", "explosiveness", "flammability", "radioactivity", "charge", "speed");

    static boolean present(Jval rec, String path){
        if(path.endsWith("*")){
            String prefix = path.substring(0, path.length() - 1);
            Jval scope = rec;
            if(prefix.startsWith("calc.")){
                scope = rec.has("calc") ? rec.get("calc") : null;
                prefix = prefix.substring(5);
            }
            if(scope == null || !scope.isObject()) return false;
            for(var e : scope.asObject()) if(e.key.startsWith(prefix)) return true;
            return false;
        }
        Jval cur = rec;
        for(String part : path.split("\\.")){
            if(cur == null || !cur.isObject() || !cur.has(part)) return false;
            cur = cur.get(part);
        }
        return true;
    }

    /** Returns the list of stat keys shown by the game for this entry that no record field covers, or null. */
    static Jval check(UnlockableContent c, Jval rec, Stats stats){
        Jval miss = null;
        for(var cat : stats.toMap().values()){
            for(Stat s : cat.keys()){
                String[] paths = MAP.get(s.name.toLowerCase(Locale.ROOT));
                boolean ok = IMPLICIT.contains(s.name.toLowerCase(Locale.ROOT));
                if(paths != null) for(String p : paths) if(present(rec, p)){ ok = true; break; }
                if(!ok){
                    if(miss == null) miss = Jval.newArray();
                    miss.add(s.name);
                }
            }
        }
        return miss;
    }
}
