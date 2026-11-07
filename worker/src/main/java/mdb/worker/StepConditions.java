package mdb.worker;

import arc.math.*;
import arc.struct.*;
import arc.util.serialization.*;
import mdb.worker.net.*;
import mindustry.game.*;
import mindustry.game.MapObjectives.*;
import mindustry.gen.*;
import mindustry.type.*;
import mindustry.world.blocks.power.*;
import mindustry.world.blocks.storage.CoreBlock.*;

import static mindustry.Vars.*;

/**
 * Early-exit conditions for {@code step} (spec "Timing model"), parsed from the {@code until} object and evaluated after
 * every tick. Always on: {@code game_over}, {@code core_destroyed} and, in campaign episodes, {@code sector_captured} / {@code sector_lost}. Optional (all coordinates are tiles):
 * {@code core_damaged, building_destroyed, building_damaged: <min_hp_fraction>|{min_hp_fraction}, unit_lost,
 * enemy_near: {x,y,radius}, wave_spawned, wave_in: <seconds>, build_queue_empty, item_at_least: {item,amount},
 * power_balance_below: <per second>, objective_completed, team_message, tick_at_least: <tick>}.
 *
 * <p>Events for the watched team (param {@code team}, default the default team) are collected by {@link EventLog}
 * during the step and rendered at its end; conditions without a log entry (enemy_near, wave_in, ...) add their own.
 */
public class StepConditions{
    private boolean coreDamaged, buildingDestroyed, unitLost, waveSpawned, buildQueueEmpty, objectiveCompleted, teamMessage;
    private float damagedFraction = -1f;
    private float enemyX, enemyY, enemyRadius = -1f;
    private float waveIn = -1f;
    private Item itemKind;
    private int itemAmount;
    private boolean powerBelow;
    private float powerBelowValue;
    private long tickAtLeast = -1;
    /** Campaign: {@code research_affordable} (true = any newly affordable node, or a node name). */
    private boolean researchAffordable;
    private String researchNode;
    private java.util.Set<String> affordableAtStart = java.util.Set.of();
    public Team team = Team.sharded;

    private int startWave, startCaptures, startLosses;
    private float prevWavetime;
    private int prevPending;
    private int startMessages;

    public static StepConditions parse(Jval until, Team team){
        StepConditions c = new StepConditions();
        c.team = team;
        if(until == null || until.isNull()) return c;
        if(!until.isObject()) throw RpcException.invalidParams("'until' must be an object");
        for(var e : until.asObject()){
            Jval v = e.value;
            switch(e.key){
                case "core_damaged" -> c.coreDamaged = flag(e.key, v);
                case "building_destroyed" -> c.buildingDestroyed = flag(e.key, v);
                case "unit_lost" -> c.unitLost = flag(e.key, v);
                case "wave_spawned" -> c.waveSpawned = flag(e.key, v);
                case "build_queue_empty" -> c.buildQueueEmpty = flag(e.key, v);
                case "objective_completed" -> c.objectiveCompleted = flag(e.key, v);
                case "team_message" -> c.teamMessage = flag(e.key, v);
                case "building_damaged" -> {
                    if(v.isBoolean()){
                        if(v.asBool()) c.damagedFraction = 1.01f;
                    }else if(v.isNumber()){
                        c.damagedFraction = (float)v.asDouble();
                    }else if(v.isObject()){
                        c.damagedFraction = (float)Jx.num(v, "min_hp_fraction", 1.01);
                    }else throw RpcException.invalidParams("building_damaged takes true, a number (hp fraction) or {min_hp_fraction}");
                    if(c.damagedFraction <= 0) throw RpcException.invalidParams("min_hp_fraction must be > 0 (e.g. 0.5 fires when a hit building is below 50% hp)");
                }
                case "enemy_near" -> {
                    if(!v.isObject() || !Jx.has(v, "x") || !Jx.has(v, "y") || !Jx.has(v, "radius"))
                        throw RpcException.invalidParams("enemy_near needs {x, y, radius} in tiles");
                    c.enemyX = (float)Jx.num(v, "x", 0) * tilesize;
                    c.enemyY = (float)Jx.num(v, "y", 0) * tilesize;
                    c.enemyRadius = (float)Jx.num(v, "radius", 0) * tilesize;
                }
                case "wave_in" -> {
                    if(!v.isNumber()) throw RpcException.invalidParams("wave_in takes seconds");
                    c.waveIn = (float)v.asDouble() * 60f;
                }
                case "item_at_least" -> {
                    if(!v.isObject() || !Jx.has(v, "item") || !Jx.has(v, "amount")) throw RpcException.invalidParams("item_at_least needs {item, amount}");
                    try{
                        c.itemKind = Names.item(Jx.str(v, "item", null));
                    }catch(mdb.worker.actions.ActionError ae){
                        throw RpcException.invalidParams(ae.getMessage());
                    }
                    c.itemAmount = Jx.integer(v, "amount", 0);
                }
                case "power_balance_below" -> {
                    if(!v.isNumber()) throw RpcException.invalidParams("power_balance_below takes a number (power units per second)");
                    c.powerBelow = true;
                    c.powerBelowValue = (float)v.asDouble();
                }
                case "tick_at_least" -> c.tickAtLeast = v.asLong();
                case "research_affordable" -> {
                    if(v.isString()){
                        c.researchAffordable = true;
                        c.researchNode = v.asString();
                    }else c.researchAffordable = flag(e.key, v);
                    if(c.researchAffordable && !mdb.worker.campaign.Campaign.enabled) throw RpcException.invalidParams("research_affordable is only available in campaign episodes");
                }
                default -> throw RpcException.invalidParams("unknown until condition '" + e.key + "'; valid: core_damaged, building_destroyed, "
                    + "building_damaged, unit_lost, enemy_near, wave_spawned, wave_in, build_queue_empty, item_at_least, power_balance_below, "
                    + "objective_completed, team_message, tick_at_least, research_affordable (campaign only) (game_over, core_destroyed and, in campaign episodes, sector_captured and sector_lost always apply)");
            }
        }
        return c;
    }

    private static boolean flag(String key, Jval v){
        if(!v.isBoolean()) throw RpcException.invalidParams(key + " takes true/false");
        return v.asBool();
    }

    private static int pendingObjectives(){
        int n = 0;
        for(MapObjective o : state.rules.objectives.all) if(!o.isCompleted()) n++;
        return n;
    }

    /** Snapshot baseline values at the start of a step. */
    public void begin(){
        startWave = state.wave;
        startCaptures = mdb.worker.campaign.Campaign.captureSerial;
        startLosses = mdb.worker.campaign.Campaign.lossSerial;
        prevWavetime = state.wavetime;
        prevPending = pendingObjectives();
        startMessages = mdb.worker.GameplayMethods.messages.all.size;
        if(researchAffordable) affordableAtStart = mdb.worker.campaign.Research.affordableNodes();
        EventLog.start(team);
    }

    /** Returns the reason name of a condition that fired this tick, or null. Adds events for conditions that have no log entry. */
    public String check(Seq<Jval> events){
        EventLog.afterTick();
        String reason = null;
        if(state.gameOver || EventLog.gameOverSeen){
            Team w = EventLog.winner;
            EventLog.add(Jx.obj("type", "game_over", "tick", (long)state.tick, "winner", w == null ? null : w.name,
                "won", w == null ? null : w == team));
            reason = "game_over";
        }
        //campaign (always on): a captured or lost sector ends the wait, whatever the optional conditions say
        if(mdb.worker.campaign.Campaign.captureSerial != startCaptures){
            startCaptures = mdb.worker.campaign.Campaign.captureSerial;
            EventLog.add(Jx.obj("type", "sector_captured", "tick", (long)state.tick, "sector", mdb.worker.campaign.Campaign.lastCaptured));
            if(reason == null) reason = "sector_captured";
        }
        if(mdb.worker.campaign.Campaign.lossSerial != startLosses){
            startLosses = mdb.worker.campaign.Campaign.lossSerial;
            EventLog.add(Jx.obj("type", "sector_lost", "tick", (long)state.tick, "sector", mdb.worker.campaign.Campaign.lastLost));
            if(reason == null || reason.equals("game_over")) reason = "sector_lost";
        }
        if(EventLog.coreDestroyedThisTick && reason == null) reason = "core_destroyed";
        if(coreDamaged && EventLog.coreDamagedThisTick > 0 && reason == null) reason = "core_damaged";
        if(buildingDestroyed && EventLog.destroyedThisTick > 0 && reason == null) reason = "building_destroyed";
        if(damagedFraction > 0 && EventLog.damagedThisTick > 0 && EventLog.worstDamagedFraction < damagedFraction && reason == null) reason = "building_damaged";
        if(unitLost && EventLog.unitsLostThisTick > 0 && reason == null) reason = "unit_lost";
        if(waveSpawned && EventLog.wavesThisTick > 0 && reason == null) reason = "wave_spawned";

        if(waveIn >= 0 && state.rules.waves && state.rules.waveTimer){
            if(prevWavetime > waveIn && state.wavetime <= waveIn){
                EventLog.add(Jx.obj("type", "wave_in", "tick", (long)state.tick, "wave", state.wave, "seconds", Jx.r2(state.wavetime / 60f)));
                if(reason == null) reason = "wave_in";
            }
        }
        prevWavetime = state.wavetime;

        if(enemyRadius >= 0 && reason == null){
            Unit hit = null;
            float best = Float.MAX_VALUE;
            for(Unit u : Groups.unit){
                if(u.team == team || u.team == Team.derelict || !u.isValid()) continue;
                float d = u.dst(enemyX, enemyY);
                if(d <= enemyRadius && d < best){
                    best = d;
                    hit = u;
                }
            }
            if(hit != null){
                EventLog.add(Jx.obj("type", "enemy_near", "tick", (long)state.tick, "unit", hit.type.name, "id", hit.id,
                    "x", hit.tileX(), "y", hit.tileY(), "dist", Jx.r2(best / tilesize), "team", hit.team.name));
                reason = "enemy_near";
            }
        }
        if(buildQueueEmpty && reason == null){
            boolean any = false, allEmpty = true;
            for(PlayerManager.Slot s : mdb.worker.GameplayMethods.players.all()){
                if(s.team != team) continue;
                any = true;
                Unit u = s.player.unit();
                if(u != null && u.isValid() && u.plans().size > 0) allEmpty = false;
            }
            if(any && allEmpty){
                EventLog.add(Jx.obj("type", "build_queue_empty", "tick", (long)state.tick));
                reason = "build_queue_empty";
            }
        }
        if(itemKind != null && reason == null){
            CoreBuild core = team.core();
            if(core != null && core.items.get(itemKind) >= itemAmount){
                EventLog.add(Jx.obj("type", "item_at_least", "tick", (long)state.tick, "item", itemKind.name, "amount", core.items.get(itemKind)));
                reason = "item_at_least";
            }
        }
        if(researchAffordable && reason == null && state.updateId % 60 == 0){
            for(String n : mdb.worker.campaign.Research.affordableNodes()){
                if(researchNode != null ? n.equals(researchNode) : !affordableAtStart.contains(n)){
                    EventLog.add(Jx.obj("type", "research_affordable", "tick", (long)state.tick, "node", n));
                    reason = "research_affordable";
                    break;
                }
            }
        }
        if(powerBelow && reason == null){
            for(var u : Groups.powerGraph){
                PowerGraph g = u.graph();
                if(g == null || g.all.isEmpty() || g.all.first().team != team) continue;
                float needed = g.getLastPowerNeeded(), produced = g.getLastPowerProduced();
                if(needed <= 0 && produced <= 0) continue;
                float balance = (produced - needed) * 60f;
                if(balance < powerBelowValue){
                    Building b = g.all.first();
                    EventLog.add(Jx.obj("type", "power_balance_below", "tick", (long)state.tick, "balance", Jx.r2(balance), "x", b.tileX(), "y", b.tileY()));
                    reason = "power_balance_below";
                    break;
                }
            }
        }
        if(objectiveCompleted){
            int pending = pendingObjectives();
            if(pending < prevPending){
                EventLog.add(Jx.obj("type", "objective_completed", "tick", (long)state.tick, "n", prevPending - pending));
                if(reason == null) reason = "objective_completed";
            }
            prevPending = pending;
        }
        if(teamMessage && mdb.worker.GameplayMethods.messages.all.size > startMessages && reason == null){
            var m = mdb.worker.GameplayMethods.messages.all.peek();
            EventLog.add(Jx.obj("type", "team_message", "tick", (long)state.tick, "from", m.name, "text", m.text));
            reason = "team_message";
        }
        if(tickAtLeast >= 0 && state.tick >= tickAtLeast && reason == null){
            EventLog.add(Jx.obj("type", "tick_at_least", "tick", (long)state.tick));
            reason = "tick_at_least";
        }
        EventLog.resetTick();
        return reason;
    }

    /** Called when the step ends (any reason): renders the collected events. */
    public void end(Seq<Jval> events, Jval[] extra){
        int[] dropped = {0};
        EventLog.flush(events, dropped);
        EventLog.stop();
        extra[0] = Jx.obj("events_dropped", dropped[0] > 0 ? dropped[0] : null, "kills", EventLog.kills() > 0 ? EventLog.kills() : null);
    }
}
