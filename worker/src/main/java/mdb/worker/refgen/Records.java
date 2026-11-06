package mdb.worker.refgen;

import arc.struct.*;
import arc.util.serialization.*;
import mindustry.ai.*;
import mindustry.content.*;
import mindustry.content.TechTree.*;
import mindustry.ctype.*;
import mindustry.entities.*;
import mindustry.entities.abilities.*;
import mindustry.entities.bullet.*;
import mindustry.entities.pattern.*;
import mindustry.game.*;
import mindustry.type.*;
import mindustry.world.*;
import mindustry.world.blocks.campaign.*;
import mindustry.world.blocks.defense.*;
import mindustry.world.blocks.defense.turrets.*;
import mindustry.world.blocks.ConstructBlock;
import mindustry.world.blocks.distribution.*;
import mindustry.world.blocks.environment.*;
import mindustry.world.blocks.heat.*;
import mindustry.world.blocks.liquid.*;
import mindustry.world.blocks.logic.*;
import mindustry.world.blocks.payloads.*;
import mindustry.world.blocks.power.*;
import mindustry.world.blocks.production.*;
import mindustry.world.blocks.sandbox.*;
import mindustry.world.blocks.storage.*;
import mindustry.world.blocks.units.*;
import mindustry.world.consumers.*;
import mindustry.world.meta.*;
import mindustry.world.blocks.Attributes;
import mindustry.type.*;

import java.lang.reflect.*;
import java.util.*;

import static mindustry.Vars.*;

/**
 * Builds the content records. Every exported field is on an explicit allowlist (see {@code RJ.fields} calls), so a new
 * engine field is never exported by accident. Raw fields keep their engine names; lengths in world units are exported
 * in tiles (suffix {@code _tiles}), per-tick rates per second ({@code _per_s}). Booleans that are false and numbers that
 * are 0 are omitted. Derived numbers live under {@code calc}.
 */
final class Records{
    private Records(){}

    static final float TILE = tilesize;
    /** Conveyor throughput measured in the engine, by block name (filled by RefGen before records are built). */
    static final java.util.Map<String, Double> conveyorMeasured = new java.util.HashMap<>();

    // ------------------------------------------------------------------ dispatcher

    static Jval record(Content c){
        Jval r = RJ.obj();
        if(c instanceof Item i) return item(r, i);
        if(c instanceof Liquid l) return liquid(r, l);
        if(c instanceof Block b) return block(r, b);
        if(c instanceof UnitType u) return unit(r, u);
        if(c instanceof StatusEffect s) return status(r, s);
        if(c instanceof Weather w) return weather(r, w);
        if(c instanceof SectorPreset s) return sector(r, s);
        if(c instanceof Planet p) return planet(r, p);
        if(c instanceof UnitCommand u) return command(r, u);
        if(c instanceof UnitStance u) return stance(r, u);
        if(c instanceof TeamEntry t) return team(r, t);
        return null;
    }

    static void head(Jval r, String type, UnlockableContent c){
        r.put("name", c.name);
        r.put("type", type);
        if(c.localizedName != null && !c.localizedName.equals(c.name)) r.put("title", c.localizedName);
        if(c.description != null && !c.description.isEmpty()) r.put("desc", clean(c.description));
        if(c.details != null && !c.details.isEmpty()) r.put("details", clean(c.details));
        if(c.techNode != null){
            Jval t = RJ.obj();
            TechNode n = c.techNode;
            if(n.parent != null) t.put("parent", n.parent.content.name);
            RJ.put(t, "cost", n.requirements);
            Jval obj = RJ.arr();
            for(var o : n.objectives) obj.add(o.toString());
            RJ.put(t, "objectives", obj);
            RJ.put(t, "root", n.parent == null ? (n.name != null ? n.name : "root") : null);
            r.put("tech", t);
        }
    }

    /** Strips Mindustry colour markup ({@code [accent]}) and icon escapes from game text. */
    static String clean(String s){
        return s.replaceAll("\\[[a-zA-Z#0-9/]*\\]", "").replace("\r", "").trim();
    }

    // ------------------------------------------------------------------ item / liquid

    static Jval item(Jval r, Item i){
        head(r, "item", i);
        RJ.fields(r, i, "hardness:k", "cost:k", "flammability:k", "explosiveness:k", "radioactivity:k", "charge:k", "healthScaling", "lowPriority");
        if(!i.buildable) r.put("buildable", false);
        RJ.put(r, "hidden", i.hidden);
        return r;
    }

    static Jval liquid(Jval r, Liquid l){
        head(r, "liquid", l);
        RJ.fields(r, l, "heatCapacity:k", "temperature:k", "viscosity:k", "flammability:k", "explosiveness:k", "gas", "boilPoint", "capPuddles", "incinerable");
        if(l.coolant) r.put("coolant", true);
        if(l.effect != null && l.effect != StatusEffects.none) r.put("effect", l.effect.name);
        RJ.put(r, "hidden", l.hidden);
        return r;
    }

    // ------------------------------------------------------------------ status / weather / sector / planet / misc

    static Jval status(Jval r, StatusEffect s){
        head(r, "status", s);
        RJ.fields(r, s, "disarm", "intervalDamageTime", "intervalDamage", "intervalDamagePierce", "transitionDamage", "permanent", "reactive");
        float[] mult = {s.damageMultiplier, s.healthMultiplier, s.speedMultiplier, s.reloadMultiplier, s.buildSpeedMultiplier, s.dragMultiplier};
        String[] mn = {"damageMultiplier", "healthMultiplier", "speedMultiplier", "reloadMultiplier", "buildSpeedMultiplier", "dragMultiplier"};
        for(int i = 0; i < mult.length; i++) if(mult[i] != 1f) r.put(mn[i], RJ.num(mult[i]));
        if(s.damage != 0) r.put("damage_per_s", RJ.num(s.damage * 60f));
        Jval opp = RJ.arr(), aff = RJ.arr();
        for(StatusEffect e : s.opposites.toSeq().sort()) opp.add(e.name);
        for(StatusEffect e : s.affinities.toSeq().sort()) aff.add(e.name);
        RJ.put(r, "opposites", opp);
        RJ.put(r, "affinities", aff);
        Jval imm = RJ.arr();
        for(UnitType u : content.units()){
            if(u.immunities.contains(s)) imm.add(u.name);
        }
        RJ.put(r, "immune_units", imm);
        return r;
    }

    static Jval weather(Jval r, Weather w){
        head(r, "weather", w);
        RJ.fields(r, w, "duration", "statusDuration", "statusAir", "statusGround", "hidden");
        if(w.status != null && w.status != StatusEffects.none) r.put("status", w.status.name);
        Jval a = attrs(w.attrs);
        RJ.put(r, "attrs", a);
        return r;
    }

    static Jval attrs(Attributes at){
        Jval a = RJ.obj();
        for(Attribute attr : Attribute.all){
            float v = at.get(attr);
            if(v != 0) a.put(attr.name, RJ.num(v));
        }
        return a;
    }

    static Jval sector(Jval r, SectorPreset s){
        head(r, "sector", s);
        RJ.fields(r, s, "captureWave", "difficulty", "startWaveTimeMultiplier", "addStartingItems", "isLastSector", "attackAfterWaves", "requireUnlock");
        if(s.planet != null) r.put("planet", s.planet.name);
        return r;
    }

    static Jval planet(Jval r, Planet p){
        head(r, "planet", p);
        RJ.fields(r, p, "radius", "accessible", "allowLaunchSchematics", "allowLaunchLoadout", "allowSectorInvasion", "allowWaves", "enemyBuildSpeedMultiplier",
            "enemyInfiniteItems", "prebuildBase", "clearSectorOnLose", "launchCapacityMultiplier", "startSector", "hasAtmosphere");
        if(p.defaultCore != null) r.put("defaultCore", p.defaultCore.name);
        if(p.parent != null) r.put("parent", p.parent.name);
        r.put("env", envNames(p.defaultEnv, true));
        RJ.put(r, "attrs", attrs(p.defaultAttributes));
        return r;
    }

    static Jval command(Jval r, UnitCommand c){
        r.put("name", c.name);
        r.put("type", "command");
        String d = Core_bundle("command." + c.name + ".description");
        RJ.put(r, "desc", d);
        return r;
    }

    static Jval stance(Jval r, UnitStance c){
        r.put("name", c.name);
        r.put("type", "stance");
        RJ.put(r, "desc", Core_bundle("stance." + c.name + ".description"));
        RJ.put(r, "toggle", c.toggle);
        return r;
    }

    static Jval team(Jval r, TeamEntry t){
        r.put("name", t.name);
        r.put("type", "team");
        return r;
    }

    static String Core_bundle(String key){
        return arc.Core.bundle.has(key) ? clean(arc.Core.bundle.get(key)) : null;
    }

    // ------------------------------------------------------------------ env flags

    static Jval envNames(int mask, boolean listZero){
        Jval a = RJ.arr();
        String[] names = {"terrestrial", "space", "underwater", "spores", "scorching", "groundOil", "groundWater", "oxygen"};
        for(int i = 0; i < names.length; i++) if((mask & (1 << i)) != 0) a.add(names[i]);
        return a;
    }

    // ------------------------------------------------------------------ blocks

    static String buildVisibility(Block b){
        for(Field f : BuildVisibility.class.getFields()){
            try{
                if(Modifier.isStatic(f.getModifiers()) && f.get(null) == b.buildVisibility) return f.getName();
            }catch(IllegalAccessException ignored){}
        }
        return "?";
    }

    /** Coarse class of a block entry: building, floor, ore, wall, prop, other. */
    static String blockKind(Block b){
        if(b instanceof OverlayFloor || b instanceof OreBlock) return "ore";
        if(b instanceof Floor) return "floor";
        if(b instanceof StaticWall || b instanceof StaticTree) return "wall";
        if(b instanceof Prop || b instanceof TreeBlock || b instanceof SteamVent) return "prop";
        if(b instanceof ConstructBlock || b instanceof AirBlock || b instanceof SpawnBlock || b instanceof Cliff) return "other";
        return "building";
    }

    static Jval block(Jval r, Block b){
        head(r, "block", b);
        String kind = blockKind(b);
        r.put("kind", kind);
        if(kind.equals("building")) r.put("cat", b.category.name());
        r.put("class", b.getClass().getSimpleName().isEmpty() ? b.getClass().getSuperclass().getSimpleName() : b.getClass().getSimpleName());
        if(!kind.equals("building")){
            environment(r, b);
            return r;
        }
        r.put("vis", buildVisibility(b));
        RJ.put(r, "cost", b.requirements);
        RJ.fields(r, b, "size:k", "health:k", "armor", "solid", "rotate", "underBullets", "unitCapModifier", "outputsPayload", "acceptsPayload", "instantTransfer",
            "insulated", "absorbLasers", "requiresWater", "placeableLiquid", "floating", "placeOverlapRange:t", "buildCostMultiplier", "researchCostMultiplier",
            "liquidPressure", "unloadable", "targetable", "maxConsecutive");
        if(r.has("unloadable")) r.remove("unloadable");
        if(!b.unloadable) r.put("no_unload", true);
        if(!b.canOverdrive) r.put("no_overdrive", true);
        if(b.hasItems && b.itemCapacity > 0) r.put("itemCapacity", b.itemCapacity);
        if(b.hasLiquids && b.liquidCapacity > 0) r.put("liquidCapacity", RJ.num(b.liquidCapacity));
        if(b.group != BlockGroup.none) r.put("group", b.group.name());
        if(b.fogRadius > 0) r.put("fogRadius", b.fogRadius);
        // env: required / enabled / disabled
        Jval env = RJ.obj();
        RJ.put(env, "required", envNames(b.envRequired, false));
        RJ.put(env, "enabled", envNames(b.envEnabled, false));
        RJ.put(env, "disabled", envNames(b.envDisabled, false));
        if(env.asObject().size > 0 && (b.envRequired != 0 || b.envEnabled != Env.terrestrial || b.envDisabled != 0)) r.put("env", env);
        // build time in ticks and seconds at buildSpeed 1 and with the default builder (alpha)
        r.put("buildTime", RJ.num(b.buildTime));
        Jval calc = RJ.obj();
        calc.put("build_s_speed1", RJ.num(b.buildTime / 60f));
        float alpha = UnitTypes.alpha.buildSpeed;
        calc.put("build_s_alpha", RJ.num(b.buildTime / 60f / alpha));
        consumers(r, b, calc);

        // ---- families, most specific last
        if(b instanceof Drill d) drill(r, d, calc);
        if(b instanceof BeamDrill d) beamDrill(r, d, calc);
        if(b instanceof WallCrafter d) wallCrafter(r, d, calc);
        if(b instanceof GenericCrafter g) crafter(r, g, calc);
        if(b instanceof Separator s) separator(r, s, calc);
        if(b instanceof Pump p) pump(r, p, calc);
        if(b instanceof Fracker f) RJ.fields(r, f, "itemUseTime");
        if(b instanceof Conveyor c) conveyor(r, c, calc);
        if(b instanceof Duct d){
            RJ.fields(r, d, "speed", "armored");
            calc.put("items_per_s", RJ.num(60f / d.speed));
        }
        if(b instanceof StackConveyor s){
            RJ.fields(r, s, "speed", "recharge", "baseEfficiency", "outputRouter");
            calc.put("items_per_s", RJ.num(s.itemCapacity * 60f / (s.speed > 0 ? 1f / s.speed : 1f) / 1f));
        }
        if(b instanceof Junction j){
            RJ.fields(r, j, "speed", "capacity", "displayedSpeed");
            calc.put("items_per_s_per_lane", RJ.num(j.displayedSpeed));
        }
        if(b instanceof Router x) RJ.fields(r, x, "speed");
        if(b instanceof Sorter x) RJ.fields(r, x, "invert");
        if(b instanceof OverflowGate x) RJ.fields(r, x, "invert", "speed");
        if(b instanceof ItemBridge x){
            RJ.fields(r, x, "range", "transportTime");
            if(x instanceof BufferedItemBridge bb){
                RJ.fields(r, bb, "speed", "bufferCapacity", "displayedSpeed");
                calc.put("items_per_s", RJ.num(bb.displayedSpeed));
            }else if(x.transportTime > 0){
                calc.put("items_per_s", RJ.num(60f / x.transportTime));
            }
        }
        if(b instanceof DirectionBridge x) RJ.fields(r, x, "range");
        if(b instanceof DuctBridge x) RJ.fields(r, x, "speed");
        if(b instanceof MassDriver x){
            RJ.fields(r, x, "range:t", "reload", "minDistribute", "bulletSpeed", "bulletLifetime");
            calc.put("max_items_per_s", RJ.num(x.itemCapacity * 60f / x.reload));
        }
        if(b instanceof Unloader x){
            RJ.fields(r, x, "speed", "allowCoreUnload");
            calc.put("items_per_s", RJ.num(60f / x.speed));
        }
        if(b instanceof StorageBlock x) RJ.fields(r, x, "coreMerge");
        if(b instanceof CoreBlock x){
            RJ.fields(r, x, "unitType", "isFirstTier", "incinerateNonBuildable", "requiresCoreZone");
            if(x.unitType != null) r.put("unitType", x.unitType.name);
        }
        if(b instanceof Conduit x) RJ.fields(r, x, "leaks");
        if(b instanceof PowerNode x) RJ.fields(r, x, "laserRange", "maxNodes");
        if(b instanceof BeamNode x) RJ.fields(r, x, "range");
        if(b instanceof PowerGenerator g) generator(r, g, calc);
        if(b instanceof NuclearReactor x) RJ.fields(r, x, "itemDuration", "heating", "heatOutput", "coolantPower", "fuelItem");
        if(b instanceof ImpactReactor x) RJ.fields(r, x, "itemDuration", "warmupSpeed");
        if(b instanceof HeatProducer x) RJ.fields(r, x, "heatOutput", "warmupRate");
        if(b instanceof HeaterGenerator x) RJ.fields(r, x, "heatOutput");
        if(b instanceof HeatCrafter x) RJ.fields(r, x, "heatRequirement", "overheatScale", "maxEfficiency");
        if(b instanceof HeatConductor x) RJ.fields(r, x, "visualMaxHeat", "splitHeat");
        if(b instanceof VariableReactor x) RJ.fields(r, x, "maxHeat", "unstableSpeed", "warmupSpeed");
        if(b instanceof Wall x) RJ.fields(r, x, "lightningChance", "lightningDamage", "lightningLength", "chanceDeflect");
        if(b instanceof MendProjector x){
            RJ.fields(r, x, "reload", "range:t", "healPercent", "phaseBoost", "phaseRangeBoost:t", "useTime");
            calc.put("heal_pct_per_s", RJ.num(x.healPercent / x.reload * 60f));
        }
        if(b instanceof OverdriveProjector x) RJ.fields(r, x, "reload", "range:t", "speedBoost", "speedBoostPhase", "useTime", "phaseRangeBoost:t");
        if(b instanceof ForceProjector x) RJ.fields(r, x, "radius:t", "sides", "shieldHealth", "cooldownNormal", "cooldownLiquid", "cooldownBrokenBase", "phaseUseTime",
            "phaseRadiusBoost:t", "phaseShieldBoost");
        if(b instanceof ShockMine x) RJ.fields(r, x, "cooldown", "tileDamage", "damage", "tendrils", "length");
        if(b instanceof RegenProjector x){
            RJ.fields(r, x, "range", "healPercent", "optionalMultiplier", "optionalUseTime");
            calc.put("heal_pct_per_s", RJ.num(x.healPercent * 60f));
        }
        if(b instanceof ShockwaveTower x) RJ.fields(r, x, "range:t", "reload", "bulletDamage", "falloffCount");
        if(b instanceof BuildTurret x) RJ.fields(r, x, "buildSpeed", "targetInterval");
        if(b instanceof mindustry.world.blocks.payloads.Constructor x) RJ.fields(r, x, "buildSpeed");
        if(b instanceof RepairTurret x){
            RJ.fields(r, x, "repairRadius:t", "repairSpeed", "powerUse", "acceptCoolant", "coolantUse", "coolantMultiplier");
            calc.put("heal_hp_per_s", RJ.num(x.repairSpeed * 60f));
        }
        if(b instanceof RepairTower x) RJ.fields(r, x, "range:t", "healAmount");
        if(b instanceof UnitFactory x) unitFactory(r, x, calc);
        if(b instanceof Reconstructor x) reconstructor(r, x, calc);
        if(b instanceof UnitAssembler x) assembler(r, x);
        if(b instanceof LogicBlock x) RJ.fields(r, x, "instructionsPerTick", "maxInstructionsPerTick", "range:t");
        if(b instanceof MemoryBlock x) RJ.fields(r, x, "memoryCapacity");
        if(b instanceof MessageBlock x) RJ.fields(r, x, "maxTextLength", "maxNewlines");
        if(b instanceof LogicDisplay x) RJ.fields(r, x, "displaySize");
        if(b instanceof PayloadConveyor x) RJ.fields(r, x, "moveTime", "payloadLimit");
        if(b instanceof PayloadRouter x) RJ.fields(r, x, "invert");
        if(b instanceof PayloadMassDriver x) RJ.fields(r, x, "range:t", "reload", "chargeTime", "maxPayloadSize");
        if(b instanceof PayloadLoader x) RJ.fields(r, x, "loadTime", "itemsLoaded", "liquidsLoaded", "maxBlockSize");
        if(b instanceof mindustry.world.blocks.payloads.Constructor x) RJ.fields(r, x, "minBlockSize", "maxBlockSize");
        if(b instanceof ItemSource x) RJ.fields(r, x, "itemsPerSecond");
        if(b instanceof LaunchPad x) RJ.fields(r, x, "launchTime");
        if(b instanceof BaseTurret x) RJ.fields(r, x, "range:t", "rotateSpeed", "coolantMultiplier");
        if(b instanceof ReloadTurret x) RJ.fields(r, x, "reload");
        if(b instanceof Turret t) turret(r, t, calc);
        if(b instanceof ShieldWall x) RJ.fields(r, x, "shieldHealth", "breakCooldown", "regenSpeed");
        if(b instanceof DirectionalUnloader x) RJ.fields(r, x, "speed", "allowCoreUnload");
        if(b instanceof UnitAssemblerModule x) RJ.fields(r, x, "tier");
        if(b instanceof LandingPad x) RJ.fields(r, x, "arrivalDuration", "cooldownTime", "consumeLiquidAmount");
        if(b instanceof PointDefenseTurret x) RJ.fields(r, x, "bulletDamage", "retargetTime");
        if(b instanceof TractorBeamTurret x) RJ.fields(r, x, "force", "scaledForce", "damage");

        RJ.put(r, "calc", calc);
        return r;
    }

    static void environment(Jval r, Block b){
        RJ.fields(r, b, "breakable", "alwaysReplace", "solid", "playerUnmineable", "health:k", "armor", "buildCostMultiplier");
        RJ.put(r, "attributes", attrs(b.attributes));
        if(b.itemDrop != null) r.put("itemDrop", b.itemDrop.name);
        if(b instanceof Floor f){
            RJ.fields(r, f, "speedMultiplier:k", "dragMultiplier:k", "damageTaken", "drownTime", "isLiquid", "statusDuration", "shallow", "placeableOn", "wallOre",
                "supportsOverlay");
            if(f.speedMultiplier == 1f) r.remove("speedMultiplier");
            if(f.dragMultiplier == 1f) r.remove("dragMultiplier");
            if(f.isDeep()) r.put("deep", true);
            if(f.status != null && f.status != StatusEffects.none) r.put("status", f.status.name);
            if(f.liquidDrop != null) r.put("liquidDrop", f.liquidDrop.name);
            if(f.itemDrop != null) r.put("hardness", f.itemDrop.hardness);
        }
        if(b.itemDrop != null && !(b instanceof Floor)) r.put("hardness", b.itemDrop.hardness);
    }

    // ------------------------------------------------------------------ consumers

    static Jval consumeBody(Consume c, Block b){
        Jval o = RJ.obj();
        if(c instanceof ConsumeItems ci){
            o.put("items", RJ.stacks(ci.items));
        }else if(c instanceof ConsumeItemFilter f){
            Jval names = RJ.arr();
            Jval eff = RJ.obj();
            boolean varies = false;
            for(Item i : content.items()){
                if(!f.filter.get(i)) continue;
                names.add(i.name);
                float e = f.itemEfficiencyMultiplier(i);
                if(e != 1f) varies = true;
                eff.put(i.name, RJ.num(e));
            }
            o.put("any_item", names);
            if(varies) o.put("efficiency", eff);
        }else if(c instanceof ConsumeLiquid cl){
            o.put("liquids", RJ.obj());
            o.get("liquids").put(cl.liquid.name, RJ.num(cl.amount * 60f));
        }else if(c instanceof ConsumeLiquids cl){
            o.put("liquids", RJ.lstacks(cl.liquids, 60f));
        }else if(c instanceof ConsumeLiquidFilter f){
            Jval names = RJ.arr();
            for(Liquid l : content.liquids()){
                if(f.filter.get(l)) names.add(l.name);
            }
            o.put("any_liquid", names);
            o.put("liquid_per_s", RJ.num(f.amount * 60f));
            if(c instanceof ConsumeCoolant cc){
                o.put("coolant", true);
                RJ.put(o, "maxTemp", cc.maxTemp);
            }
        }else if(c instanceof ConsumePower p){
            if(p.buffered) o.put("buffer", RJ.num(p.capacity));
            else o.put("power_per_s", RJ.num(p.usage * 60f));
        }else if(c instanceof ConsumePayloads pl){
            Jval a = RJ.arr();
            for(PayloadStack s : pl.payloads) a.add(s.item.name + "x" + s.amount);
            o.put("payloads", a);
        }else{
            o.put("dynamic", c.getClass().getSimpleName());
        }
        return o;
    }

    static void consumers(Jval r, Block b, Jval calc){
        Jval in = RJ.obj();
        Jval opt = RJ.arr();
        for(Consume c : b.consumers){
            if(c instanceof ConsumePower p && p.buffered){
                in.put("buffer", RJ.num(p.capacity));
                continue;
            }
            Jval body = consumeBody(c, b);
            if(c.optional){
                if(c.booster) body.put("boost", true);
                opt.add(body);
            }else{
                // merge into `in`
                for(var e : body.asObject()){
                    if(in.has(e.key) && e.value.isObject()){
                        for(var e2 : e.value.asObject()) in.get(e.key).put(e2.key, e2.value);
                    }else if(in.has(e.key) && e.key.equals("any_item")){
                        in.put("any_item2", e.value);
                    }else{
                        in.put(e.key, e.value);
                    }
                }
            }
        }
        RJ.put(r, "in", in);
        RJ.put(r, "optional", opt);
        if(b.consPower != null && !b.consPower.buffered && b.consPower.usage > 0) calc.put("power_s", RJ.num(-b.consPower.usage * 60f));
    }

    // ------------------------------------------------------------------ production

    /** Items that can be produced by floors/ores under drills: item -> hardness (floor drops, not wall ores). */
    static Seq<Item> drillable(boolean wall){
        ObjectSet<Item> set = new ObjectSet<>();
        for(Block b : content.blocks()){
            if(b instanceof Floor f && f.itemDrop != null && f.wallOre == wall) set.add(f.itemDrop);
        }
        Seq<Item> out = set.toSeq();
        out.sort((a, c) -> Integer.compare(a.id, c.id));
        return out;
    }

    static void drill(Jval r, Drill d, Jval calc){
        RJ.fields(r, d, "tier:k", "drillTime:k", "hardnessDrillMultiplier", "liquidBoostIntensity");
        RJ.put(r, "blockedItems", d.blockedItems);
        Jval per = RJ.obj();
        int tiles = d.size * d.size;
        for(Item i : drillable(false)){
            if(i.hardness > d.tier || (d.blockedItems != null && d.blockedItems.contains(i))) continue;
            float ticks = d.getDrillTime(i);
            Jval e = RJ.obj();
            e.put("ticks_per_item_1tile", RJ.num(ticks));
            e.put("per_s_per_tile", RJ.num(60f / ticks));
            e.put("per_s_full", RJ.num(60f / ticks * tiles));
            if(d.liquidBoostIntensity != 1f) e.put("per_s_full_boosted", RJ.num(60f / ticks * tiles * d.liquidBoostIntensity * d.liquidBoostIntensity));
            per.put(i.name, e);
        }
        calc.put("tiles", tiles);
        calc.put("ore", per);
    }

    static void beamDrill(Jval r, BeamDrill d, Jval calc){
        RJ.fields(r, d, "drillTime:k", "tier:k", "range:k", "optionalBoostIntensity");
        Jval per = RJ.obj();
        for(Item i : drillable(true)){
            if(i.hardness > d.tier) continue;
            float ticks = d.getDrillTime(i);
            Jval e = RJ.obj();
            e.put("per_s_per_tile", RJ.num(60f / ticks));
            e.put("per_s_full", RJ.num(60f / ticks * d.size));
            per.put(i.name, e);
        }
        calc.put("wall_ore", per);
    }

    static void wallCrafter(Jval r, WallCrafter d, Jval calc){
        RJ.fields(r, d, "drillTime:k", "liquidBoostIntensity", "itemBoostIntensity");
        if(d.output != null) r.put("output", d.output.name);
        r.put("attribute", d.attribute.name);
        calc.put("per_s_full", RJ.num(60f / d.drillTime * d.size));
    }

    static void crafter(Jval r, GenericCrafter g, Jval calc){
        RJ.fields(r, g, "craftTime:k");
        if(g.craftTime <= 0) return;
        Jval out = RJ.obj(), lout = RJ.obj(), perMin = RJ.obj(), inMin = RJ.obj(), linS = RJ.obj();
        float crafts = 60f * 60f / g.craftTime;
        if(g.outputItems != null) for(ItemStack s : g.outputItems){
            out.put(s.item.name, s.amount);
            perMin.put(s.item.name, RJ.num(s.amount * crafts));
        }
        if(g.outputLiquids != null) for(LiquidStack s : g.outputLiquids){
            lout.put(s.liquid.name, RJ.num(s.amount * 60f));
        }
        RJ.put(r, "out", out);
        RJ.put(r, "liquid_out_per_s", lout);
        for(Consume c : g.consumers){
            if(c.optional) continue;
            if(c instanceof ConsumeItems ci) for(ItemStack s : ci.items) inMin.put(s.item.name, RJ.num(s.amount * crafts));
            if(c instanceof ConsumeLiquid cl) linS.put(cl.liquid.name, RJ.num(cl.amount * 60f));
            if(c instanceof ConsumeLiquids cl) for(LiquidStack s : cl.liquids) linS.put(s.liquid.name, RJ.num(s.amount * 60f));
        }
        calc.put("craft_s", RJ.num(g.craftTime / 60f));
        RJ.put(calc, "in_per_min", inMin);
        RJ.put(calc, "out_per_min", perMin);
        RJ.put(calc, "liquid_in_per_s", linS);
        RJ.put(calc, "liquid_out_per_s", lout);
        if(g instanceof AttributeCrafter a){
            RJ.fields(r, a, "baseEfficiency", "maxBoost", "minEfficiency", "boostScale", "outputScale");
            r.put("attribute", a.attribute.name);
        }
    }

    static void separator(Jval r, Separator s, Jval calc){
        RJ.fields(r, s, "craftTime:k");
        Jval res = RJ.obj();
        int total = 0;
        for(ItemStack st : s.results) total += st.amount;
        Jval perMin = RJ.obj();
        for(ItemStack st : s.results){
            res.put(st.item.name, st.amount);
            perMin.put(st.item.name, RJ.num((float)st.amount / total * 3600f / s.craftTime));
        }
        r.put("results", res);
        calc.put("craft_s", RJ.num(s.craftTime / 60f));
        calc.put("out_per_min_expected", perMin);
    }

    static void pump(Jval r, Pump p, Jval calc){
        RJ.fields(r, p, "pumpAmount");
        calc.put("liquid_per_s_per_tile", RJ.num(p.pumpAmount * 60f));
        calc.put("liquid_per_s_full", RJ.num(p.pumpAmount * 60f * p.size * p.size));
        if(p instanceof SolidPump s){
            RJ.fields(r, s, "baseEfficiency");
            if(s.result != null) r.put("result", s.result.name);
            if(s.attribute != null) r.put("attribute", s.attribute.name);
        }
    }

    static void conveyor(Jval r, Conveyor c, Jval calc){
        RJ.fields(r, c, "speed", "displayedSpeed");
        // Conveyor.update moves items speed*delta per tick with itemSpace 0.4 between them; the real throughput is
        // quantised by the per-tick acceptance test, so refgen measures it in the engine (Verify.measureConveyor).
        calc.put("items_per_s_displayed", RJ.num(c.displayedSpeed));
        calc.put("items_per_s_theory", RJ.num(c.speed * 60f / 0.4f));
        Double m = conveyorMeasured.get(c.name);
        calc.put("items_per_s", RJ.num(m != null ? m : c.displayedSpeed));
    }

    // ------------------------------------------------------------------ power

    static void generator(Jval r, PowerGenerator g, Jval calc){
        RJ.fields(r, g, "powerProduction:s");
        RJ.put(r, "explosionRadius", g.explosionRadius);
        calc.put("power_s", RJ.num(g.powerProduction * 60f));
        if(g instanceof ConsumeGenerator c){
            RJ.fields(r, c, "itemDuration");
            calc.put("items_per_min", RJ.num(3600f / c.itemDuration));
            if(c.filterItem != null){
                Jval by = RJ.obj();
                for(Item i : content.items()){
                    if(!c.filterItem.filter.get(i)) continue;
                    by.put(i.name, RJ.num(g.powerProduction * 60f * c.filterItem.itemEfficiencyMultiplier(i)));
                }
                calc.put("power_s_by_item", by);
            }
            if(c.outputLiquid != null) calc.put("liquid_out_per_s", RJ.lstacks(new LiquidStack[]{c.outputLiquid}, 60f));
        }
        if(g instanceof SolarGenerator) calc.put("note", "power_s at full light (rules.solarMultiplier x light)");
        if(g instanceof ThermalGenerator t){
            r.put("attribute", t.attribute.name);
            if(t.outputLiquid != null) calc.put("liquid_out_per_s", RJ.lstacks(new LiquidStack[]{t.outputLiquid}, 60f));
            calc.put("note", "power_s per unit of summed floor heat attribute (x tiles)");
        }
    }

    // ------------------------------------------------------------------ units production

    static void unitFactory(Jval r, UnitFactory x, Jval calc){
        Jval plans = RJ.arr();
        for(UnitFactory.UnitPlan p : x.plans){
            Jval e = RJ.obj();
            e.put("unit", p.unit.name);
            e.put("time_s", RJ.num(p.time / 60f));
            e.put("cost", RJ.stacks(p.requirements));
            plans.add(e);
        }
        r.put("plans", plans);
    }

    static void reconstructor(Jval r, Reconstructor x, Jval calc){
        RJ.fields(r, x, "constructTime");
        Jval up = RJ.arr();
        for(UnitType[] u : x.upgrades) up.add(u[0].name + ">" + u[1].name);
        r.put("upgrades", up);
        calc.put("time_s", RJ.num(x.constructTime / 60f));
    }

    static void assembler(Jval r, UnitAssembler x){
        RJ.fields(r, x, "areaSize", "droneConstructTime", "dronesCreated");
        Jval plans = RJ.arr();
        for(UnitAssembler.AssemblerUnitPlan p : x.plans){
            Jval e = RJ.obj();
            e.put("unit", p.unit.name);
            e.put("time_s", RJ.num(p.time / 60f));
            if(p.itemReq != null) e.put("cost", RJ.stacks(p.itemReq));
            if(p.liquidReq != null) e.put("liquid", RJ.lstacks(p.liquidReq, 1f));
            if(p.requirements != null){
                Jval pl = RJ.arr();
                for(PayloadStack s : p.requirements) pl.add(s.item.name + "x" + s.amount);
                e.put("payloads", pl);
            }
            plans.add(e);
        }
        r.put("plans", plans);
    }

    // ------------------------------------------------------------------ turrets and bullets

    static void turret(Jval r, Turret t, Jval calc){
        RJ.fields(r, t, "maxAmmo", "ammoPerShot", "inaccuracy", "minRange:t", "shootCone", "heatRequirement", "maxHeatEfficiency",
            "targetHealing", "alwaysShooting");
        String tg = (t.targetAir ? "air" : "") + (t.targetAir && t.targetGround ? "+" : "") + (t.targetGround ? "ground" : "");
        r.put("targets", tg.isEmpty() ? "none" : tg);
        if(!t.targetBlocks) r.put("targetBlocks", false);
        r.put("unitSort", unitSortName(t.unitSort));
        ShootPattern sp = t.shoot;
        int shots = sp.shots;
        r.put("shots", shots);
        RJ.put(r, "shotDelay", sp.shotDelay);
        RJ.put(r, "firstShotDelay", sp.firstShotDelay);
        if(sp.getClass() != ShootPattern.class) r.put("pattern", simpleName(sp.getClass()));
        if(t.coolant != null){
            Jval cl = RJ.obj();
            cl.put("per_s", RJ.num(t.coolant.amount * 60f));
            cl.put("reload_boost_water", RJ.num(1f + t.coolant.amount * t.coolantMultiplier * Liquids.water.heatCapacity));
            r.put("coolant", cl);
        }
        Jval ammo = RJ.arr();
        float rate = 60f / t.reload * shots; // shots per second at multiplier 1
        if(t instanceof ItemTurret it){
            for(var e : it.ammoTypes.entries()){
                ammo.add(ammoEntry(e.key.name, e.value, rate, t));
            }
            calc.put("shots_per_s", RJ.num(rate));
        }else if(t instanceof LiquidTurret lt){
            // the map's iteration order follows identity hashes of the liquids, which differ between JVM runs: sort by name
            Seq<Liquid> keys = new Seq<>();
            for(var e : lt.ammoTypes.entries()) keys.add(e.key);
            keys.sort((a, b) -> a.name.compareTo(b.name));
            for(Liquid l : keys){
                ammo.add(ammoEntry(l.name, lt.ammoTypes.get(l), rate, t));
            }
            calc.put("shots_per_s", RJ.num(rate));
        }else if(t instanceof PowerTurret pt){
            ammo.add(ammoEntry("power", pt.shootType, rate, t));
            calc.put("shots_per_s", RJ.num(rate));
        }else if(t instanceof ContinuousTurret ct){
            ammo.add(ammoEntry("power", ct.shootType, rate, t));
        }else if(t instanceof PayloadAmmoTurret pa){
            for(var e : pa.ammoTypes.entries()){
                ammo.add(ammoEntry(e.key.name, e.value, rate, t));
            }
        }
        r.put("ammo", ammo);
        if(t instanceof LaserTurret lt) RJ.fields(r, lt, "shootDuration");
    }

    static String unitSortName(Object sorter){
        for(Field f : UnitSorts.class.getFields()){
            try{
                if(f.get(null) == sorter) return f.getName();
            }catch(IllegalAccessException ignored){}
        }
        return "custom";
    }

    static Jval ammoEntry(String name, BulletType b, float shotsPerS, Turret t){
        Jval e = RJ.obj();
        e.put("ammo", name);
        Jval bs = bullet(b);
        for(var kv : bs.asObject()) e.put(kv.key, kv.value);
        float mult = b.reloadMultiplier;
        double perShot = perShotDamage(b);
        if(b instanceof ContinuousBulletType cb){
            e.put("dps", RJ.num(cb.damage * 60f / cb.damageInterval));
            e.put("continuous", true);
        }else{
            e.put("shots_per_s", RJ.num(shotsPerS * mult));
            e.put("dps", RJ.num(perShot * shotsPerS * mult));
        }
        e.put("dps_est", RJ.num(b.estimateDPS() * shotsPerS * mult));
        if(b.buildingDamageMultiplier != 1f) e.put("dps_vs_building", RJ.num((b.damage * b.buildingDamageMultiplier) * shotsPerS * mult));
        return e;
    }

    /** Sum of listed damage numbers per bullet (direct + splash + lightning), no armor, assuming every hit lands. */
    static double perShotDamage(BulletType b){
        double d = b.damage + b.splashDamage;
        if(b.lightning > 0) d += b.lightning * (b.lightningDamage >= 0 ? b.lightningDamage : b.damage);
        if(b.fragBullet != null && b.fragBullet != b) d += perShotDamage(b.fragBullet) * b.fragBullets / 2.0;
        return d;
    }

    static boolean sameStacks(ItemStack[] a, ItemStack[] b){
        if(a.length != b.length) return false;
        for(ItemStack x : a){
            boolean found = false;
            for(ItemStack y : b) if(y.item == x.item && y.amount == x.amount) found = true;
            if(!found) return false;
        }
        return true;
    }

    static String simpleName(Class<?> c){
        while(c.getSimpleName().isEmpty() && c.getSuperclass() != null) c = c.getSuperclass();
        return c.getSimpleName();
    }

    /** Compact summary of a bullet type: only the groups that apply to it are listed. */
    static Jval bullet(BulletType b){
        Jval o = RJ.obj();
        o.put("bullet", simpleName(b.getClass()));
        RJ.fields(o, b, "damage", "splashDamage", "knockback", "lifetime", "speed", "ammoMultiplier:k", "healPercent", "healAmount");
        if(b.splashDamage > 0 && b.splashDamageRadius > 0) o.put("splash_radius_tiles", RJ.num(b.splashDamageRadius / TILE));
        if(b.ammoMultiplier == 1f) o.remove("ammoMultiplier");
        if(b.pierce) o.put("pierce", true);
        if(b.pierceCap > 0) o.put("pierceCap", b.pierceCap);
        if(b.pierceBuilding) o.put("pierceBuilding", true);
        if(b.pierceArmor) o.put("pierceArmor", true);
        if(b.buildingDamageMultiplier != 1f) o.put("buildingDamageMultiplier", RJ.num(b.buildingDamageMultiplier));
        if(b.armorMultiplier != 1f) o.put("armorMultiplier", RJ.num(b.armorMultiplier));
        if(b.reloadMultiplier != 1f) o.put("reloadMultiplier", RJ.num(b.reloadMultiplier));
        if(b.homingPower > 0) o.put("homingPower", RJ.num(b.homingPower));
        if(!b.collidesAir) o.put("collidesAir", false);
        if(!b.collidesGround) o.put("collidesGround", false);
        if(b.status != null && b.status != StatusEffects.none){
            o.put("status", b.status.name);
            o.put("statusDuration", RJ.num(b.statusDuration));
        }
        if(b.lightning > 0){
            o.put("lightning", b.lightning);
            o.put("lightningLength", b.lightningLength);
            o.put("lightningDamage", RJ.num(b.lightningDamage >= 0 ? b.lightningDamage : b.damage));
        }
        if(b.fragBullet != null && b.fragBullet != b){
            o.put("fragBullets", b.fragBullets);
            o.put("fragDamage", RJ.num(b.fragBullet.damage + b.fragBullet.splashDamage));
        }
        if(b.makeFire || b.incendAmount > 0) o.put("fire", true);
        if(b.range > 0) o.put("range_tiles", RJ.num(b.range / TILE));
        if(b instanceof ContinuousBulletType cb){
            o.put("damageInterval", RJ.num(cb.damageInterval));
            o.put("length_tiles", RJ.num(cb.length / TILE));
        }
        if(b instanceof LaserBulletType lb) o.put("length_tiles", RJ.num(lb.length / TILE));
        return o;
    }

    // ------------------------------------------------------------------ units

    static String movementClass(UnitType u){
        String c = u.constructor.get().getClass().getSimpleName();
        if(c.startsWith("Mech")) return "mech";
        return switch(c){
            case "MechUnit" -> "mech";
            case "LegsUnit" -> "legs";
            case "UnitWaterMove" -> "naval";
            case "TankUnit" -> "tank";
            case "ElevationMoveUnit" -> "hover";
            case "CrawlUnit" -> "crawl";
            case "PayloadUnit" -> "payload";
            case "UnitEntity" -> u.flying ? "air" : "ground";
            default -> c.replace("Unit", "").toLowerCase(Locale.ROOT);
        };
    }

    static Jval unit(Jval r, UnitType u){
        head(r, "unit", u);
        r.put("move", movementClass(u));
        RJ.fields(r, u, "health:k", "armor", "hitSize:k", "mineTier", "mineSpeed", "buildSpeed", "itemCapacity", "ammoCapacity", "flying", "canBoost", "hovering",
            "allowLegStep", "naval", "targetAir", "targetGround", "isEnemy", "faceTarget", "circleTarget", "coreUnitDock", "useUnitCap", "crushDamage", "legSplashDamage",
            "range:t", "maxRange:t", "mineRange:t", "buildRange:t", "fogRadius", "targetPriority", "boostMultiplier", "canHeal", "mineWalls", "mineFloor");
        // speed in tiles per second
        r.put("speed_tiles_per_s", RJ.num(u.speed * 60f / TILE));
        if(u.canBoost) r.put("boost_speed_tiles_per_s", RJ.num(u.speed * u.boostMultiplier * 60f / TILE));
        if(u.payloadCapacity > 0 && u.payloadCapacity != 8) r.put("payloadTiles2", RJ.num(u.payloadCapacity / (TILE * TILE)));
        else if(u.payloadCapacity == 8) r.put("payloadTiles2", RJ.num(8f / (TILE * TILE)));
        if(u.mineTier >= 0 && u.mineSpeed > 0){
            Jval mi = RJ.arr();
            for(Item i : u.mineItems) if(i.hardness <= u.mineTier) mi.add(i.name);
            r.put("mineItems", mi);
        }
        if(u.fogRadius <= 0 && u.maxRange > 0) { /* fog radius defaults to range; omitted */ }
        RJ.put(r, "unitCapModifierNote", null);
        Jval cmds = RJ.arr();
        for(UnitCommand c : u.commands) cmds.add(c.name);
        RJ.put(r, "commands", cmds);
        ItemStack[] ureq = u.getFirstRequirements();
        if(ureq != null && ureq.length > 0) r.put("cost", RJ.stacks(ureq));
        ItemStack[] utot = u.getTotalRequirements();
        if(utot != null && utot.length > 0 && !sameStacks(utot, ureq == null ? new ItemStack[0] : ureq)) r.put("cost_total", RJ.stacks(utot));
        Jval imm = RJ.arr();
        for(StatusEffect s : u.immunities.toSeq().sort()) imm.add(s.name);
        RJ.put(r, "immunities", imm);
        // weapons (after UnitType.init: mirrored pairs are two weapons whose reload is already doubled)
        Jval weapons = RJ.arr();
        double total = 0;
        Jval prev = null;
        String prevKey = null;
        int prevCount = 0;
        for(Weapon w : u.weapons){
            if(w.bullet == null || w.noAttack) continue;
            Jval e = RJ.obj();
            if(w.name != null && !w.name.isEmpty()) e.put("name", w.name);
            e.put("reload", RJ.num(w.reload));
            RJ.fields(e, w, "inaccuracy", "continuous", "alwaysContinuous");
            ShootPattern sp = w.shoot;
            e.put("shots", sp.shots);
            BulletType b = w.bullet;
            Jval bs = bullet(b);
            for(var kv : bs.asObject()) e.put(kv.key, kv.value);
            double perShot = perShotDamage(b);
            double dps;
            if(b instanceof ContinuousBulletType cb) dps = cb.damage * 60.0 / cb.damageInterval;
            else if(w.reload > 0){
                // alternating mirrored pairs lose one tick per cycle (Weapon.update flips the side one tick after the reload passes half): measured by --verify
                double cycle = w.otherSide >= 0 && w.alternate ? w.reload + 1 : w.reload;
                if(cycle != w.reload) e.put("cycle", RJ.num(cycle));
                dps = perShot * sp.shots * 60.0 / cycle * b.reloadMultiplier;
            }
            else dps = 0;
            e.put("dps_each", RJ.num(dps));
            total += dps;
            String key = e.toString(Jval.Jformat.plain);
            if(key.equals(prevKey)){
                prevCount++;
                prev.put("count", prevCount);
                prev.put("dps", RJ.num(dps * prevCount));
            }else{
                prev = e;
                prevKey = key;
                prevCount = 1;
                weapons.add(e);
            }
        }
        RJ.put(r, "weapons", weapons);
        Jval calc = RJ.obj();
        if(total > 0) calc.put("dps", RJ.num(total));
        calc.put("build_speed", RJ.num(Math.max(u.buildSpeed, 0)));
        if(u.buildSpeed <= 0) calc.remove("build_speed");
        RJ.put(r, "calc", calc);
        // abilities
        Jval ab = RJ.arr();
        for(Ability a : u.abilities) ab.add(ability(a));
        RJ.put(r, "abilities", ab);
        return r;
    }

    static Jval ability(Ability a){
        Jval o = RJ.obj();
        o.put("ability", simpleName(a.getClass()));
        if(a instanceof ForceFieldAbility x) RJ.fields(o, x, "radius:t", "regen:s", "max", "cooldown", "sides");
        else if(a instanceof ShieldArcAbility x) RJ.fields(o, x, "radius:t", "regen:s", "max", "cooldown", "angle");
        else if(a instanceof RepairFieldAbility x) RJ.fields(o, x, "amount", "reload", "range:t", "healPercent");
        else if(a instanceof ShieldRegenFieldAbility x) RJ.fields(o, x, "amount", "max", "reload", "range:t");
        else if(a instanceof StatusFieldAbility x){
            RJ.fields(o, x, "duration", "reload", "range:t");
            if(x.effect != null) o.put("effect", x.effect.name);
        }else if(a instanceof EnergyFieldAbility x) RJ.fields(o, x, "damage", "reload", "range:t", "maxTargets", "healPercent", "hitBuildings");
        else if(a instanceof MoveLightningAbility x) RJ.fields(o, x, "damage", "chance", "length");
        else if(a instanceof RegenAbility x) RJ.fields(o, x, "percentAmount", "amount");
        else if(a instanceof UnitSpawnAbility x){
            RJ.fields(o, x, "spawnTime");
            if(x.unit != null) o.put("unit", x.unit.name);
        }else if(a instanceof SpawnDeathAbility x){
            RJ.fields(o, x, "amount", "randAmount");
            if(x.unit != null) o.put("unit", x.unit.name);
        }else if(a instanceof SuppressionFieldAbility x) RJ.fields(o, x, "reload", "range:t");
        else if(a instanceof ArmorPlateAbility x) RJ.fields(o, x, "healthMultiplier");
        else if(a instanceof LiquidRegenAbility x){
            RJ.fields(o, x, "slurpSpeed", "regenPerSlurp");
            if(x.liquid != null) o.put("liquid", x.liquid.name);
        }
        return o;
    }
}
