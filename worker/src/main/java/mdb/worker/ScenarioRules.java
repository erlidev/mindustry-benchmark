package mdb.worker;

import arc.struct.*;
import arc.util.*;
import arc.util.serialization.*;
import mdb.worker.actions.*;
import mindustry.game.*;
import mindustry.io.*;
import mindustry.type.*;
import mindustry.world.*;

import java.lang.reflect.*;

import static mindustry.Vars.*;

/**
 * Scenario rule handling for {@code load} (spec "Game modes and scenario specification"): validates the {@code rules}
 * object against the v160.7 {@link Rules} schema with clear errors, accepts friendly encodings for loadout and name
 * lists, and applies per-team rules explicitly (the attack-mode engine quirk).
 */
public final class ScenarioRules{
    private ScenarioRules(){}

    private static final Seq<String> ruleNames = new Seq<>(), teamRuleNames = new Seq<>();

    static{
        for(Field f : Rules.class.getFields()) if(!Modifier.isStatic(f.getModifiers())) ruleNames.add(f.getName());
        for(Field f : Rules.TeamRule.class.getFields()) if(!Modifier.isStatic(f.getModifiers())) teamRuleNames.add(f.getName());
    }

    private static RpcException bad(String code, String msg, Seq<String> didYouMean){
        RpcException e = RpcException.app(code, msg + (didYouMean == null || didYouMean.isEmpty() ? "" : "; did you mean " + String.join(", ", didYouMean) + "?"));
        return e;
    }

    /** @return a normalised copy of the overrides, or null. Throws invalid_rules with the offending key and suggestions. */
    public static Jval prepare(Jval rules){
        if(rules == null || rules.isNull()) return null;
        if(!rules.isObject()) throw RpcException.invalidParams("'rules' must be an object");
        Jval out = Jval.newObject();
        for(var e : rules.asObject()){
            String key = e.key;
            Jval v = e.value;
            if(!ruleNames.contains(key)){
                throw bad("invalid_rules", "unknown rule '" + key + "' (not a field of Rules in v160.7)", Names.closest(ruleNames, key));
            }
            switch(key){
                case "sector", "tags" -> throw bad("invalid_rules", "rule '" + key + "' cannot be overridden", null);
                case "fog" -> {
                    if(v.isTrue()) throw RpcException.app("fog_unsupported", "rules.fog=true is not supported by this benchmark version (fog of war is deferred)");
                    out.add(key, v);
                }
                case "loadout" -> out.add(key, loadout(v));
                case "bannedBlocks", "revealedBlocks" -> out.add(key, names(key, v, "block"));
                case "bannedUnits" -> out.add(key, names(key, v, "unit"));
                case "blockLimits" -> {
                    if(!v.isObject()) throw bad("invalid_rules", "blockLimits must be an object {block: max}", null);
                    Jval lim = Jval.newObject();
                    for(var b : v.asObject()){
                        Block blk = block(key, b.key);
                        if(!b.value.isNumber()) throw bad("invalid_rules", "blockLimits." + b.key + " must be a number", null);
                        lim.put(blk.name, b.value.asInt());
                    }
                    out.add(key, lim);
                }
                default -> out.add(key, v);
            }
        }
        return out;
    }

    private static Block block(String key, String name){
        try{
            return Names.block(name);
        }catch(ActionError e){
            throw bad("invalid_rules", "rules." + key + ": " + e.getMessage(), null);
        }
    }

    private static Jval names(String key, Jval v, String kind){
        if(!v.isArray()) throw bad("invalid_rules", key + " must be an array of " + kind + " names", null);
        Jval out = Jval.newArray();
        for(Jval n : v.asArray()){
            if(!n.isString()) throw bad("invalid_rules", key + " entries must be names", null);
            try{
                out.add(kind.equals("block") ? Names.block(n.asString()).name : Names.unit(n.asString()).name);
            }catch(ActionError e){
                throw bad("invalid_rules", "rules." + key + ": " + e.getMessage(), null);
            }
        }
        return out;
    }

    /** {"copper": 300} or [{"item": "copper", "amount": 300}] -> engine form. */
    private static Jval loadout(Jval v){
        Jval out = Jval.newArray();
        if(v.isObject()){
            for(var e : v.asObject()){
                if(!e.value.isNumber()) throw bad("invalid_rules", "loadout." + e.key + " must be a number", null);
                try{
                    out.add(Jx.obj("item", Names.item(e.key).name, "amount", e.value.asInt()));
                }catch(ActionError ae){
                    throw bad("invalid_rules", "rules.loadout: " + ae.getMessage(), null);
                }
            }
        }else if(v.isArray()){
            for(Jval s : v.asArray()){
                try{
                    out.add(Jx.obj("item", Names.item(Jx.str(s, "item", null)).name, "amount", Jx.integer(s, "amount", 0)));
                }catch(ActionError ae){
                    throw bad("invalid_rules", "rules.loadout: " + ae.getMessage(), null);
                }
            }
        }else throw bad("invalid_rules", "loadout must be {item: amount} or [{item, amount}]", null);
        return out;
    }

    /**
     * Applied after the map is loaded and rules are installed. Sets the wave team's infiniteResources for attack mode
     * explicitly (Gamemode.attack sets it through {@code Team.rules()}, which resolves through the *current* state.rules
     * and is lost when Map.applyRules builds a new Rules object; game/Gamemode.java:25-31, game/Team.java:88-90), then
     * applies the scenario's {@code team_rules}.
     */
    public static void postLoad(String mode, Jval teamRules){
        if(mode.equals("attack")){
            state.rules.waveTeam.rules().infiniteResources = true;
        }
        if(teamRules == null || teamRules.isNull()) return;
        if(!teamRules.isObject()) throw RpcException.invalidParams("'team_rules' must be an object {team: {rule: value}}");
        for(var e : teamRules.asObject()){
            Team team;
            try{
                team = Names.team(e.key);
            }catch(ActionError ae){
                throw bad("invalid_rules", "team_rules: " + ae.getMessage(), null);
            }
            if(!e.value.isObject()) throw bad("invalid_rules", "team_rules." + e.key + " must be an object", null);
            for(var r : e.value.asObject()){
                if(!teamRuleNames.contains(r.key)){
                    throw bad("invalid_rules", "unknown team rule '" + r.key + "' (TeamRule fields)", Names.closest(teamRuleNames, r.key));
                }
            }
            try{
                JsonIO.read(team.rules(), e.value.toString(Jval.Jformat.plain));
            }catch(Throwable t){
                throw bad("invalid_rules", "team_rules." + e.key + ": " + Strings.getSimpleMessage(t), null);
            }
            if(team.rules().cheat) seedCheatTurrets(team);
        }
    }

    /**
     * A turret of a team with {@code TeamRule.cheat} never uses up ammo ({@code Turret.java:685} {@code useAmmo}) but
     * needs one ammo entry to start shooting ({@code hasAmmo}). The engine adds that first item in
     * {@code ItemTurretBuild.onProximityAdded} (ItemTurret.java:106-111), which runs when the building is placed. Turrets that come
     * with the map were placed before the team rule existed, so they have none and never fire; add it here. Buildings the team builds
     * later (buildAi rebuilds) get theirs from the engine because the rule is set by then. Ammo: the first ammo type of the block.
     */
    private static void seedCheatTurrets(Team team){
        for(mindustry.gen.Building b : team.data().buildings){
            if(b instanceof mindustry.world.blocks.defense.turrets.ItemTurret.ItemTurretBuild t && !t.hasAmmo() && t.cheating() && t.block instanceof mindustry.world.blocks.defense.turrets.ItemTurret it && it.ammoTypes.size > 0){
                t.handleItem(t, it.ammoTypes.keys().next());
            }
        }
    }

    /** Extra scenario facts for the load result: spawn points, cores per team. */
    public static Jval describe(){
        Jval o = Jval.newObject();
        o.put("spawn_points", spawner.countSpawns());
        Jval teams = Jval.newObject();
        for(Teams.TeamData td : state.teams.getActive()){
            if(td.team == Team.derelict) continue;
            Rules.TeamRule tr = td.team.rules();
            teams.add(td.team.name, Jx.obj("cores", td.cores.size, "buildings", td.buildings.size,
                "infinite_resources", tr.infiniteResources ? true : null, "build_ai", tr.buildAi ? true : null, "rts_ai", tr.rtsAi ? true : null,
                "cheat", tr.cheat ? true : null, "fill_items", tr.fillItems ? true : null));
        }
        o.add("teams", teams);
        return o;
    }
}
