package mdb.worker;

import arc.struct.*;
import arc.util.serialization.*;
import mindustry.game.*;
import mindustry.type.*;
import mindustry.world.blocks.power.*;
import mindustry.world.blocks.storage.CoreBlock.*;
import mindustry.gen.*;

import static mindustry.Vars.*;

/**
 * Measurements the scoring needs (spec "Scoring and metrics"): items delivered to the player team's cores (cumulative,
 * sampled every 60 ticks), power produced and demanded (sampled every 60 ticks), and the enemy cores' health at load.
 *
 * <p>Deliveries come from the engine's own counter {@code state.stats.coreItemCount}, which {@code CoreBuild.handleItem}
 * increments for every item that enters the core of the default team through a block (conveyor, drill, unloader...;
 * game/GameStats.java:28, world/blocks/storage/CoreBlock.java:889-894). It is read-only here; nothing in the simulation
 * depends on it, so it does not touch determinism. Scenarios ban unloaders where a core-to-core loop would inflate it.
 *
 * <p>Samples are taken after the tick whose number is a multiple of 60 (counted from the tick of the last load/restore),
 * which is independent of how the API chunks {@code step} calls.
 */
public final class ScoreStats{
    private ScoreStats(){}

    private static final int PERIOD = 60;
    private static long tick0;
    private static final Seq<int[]> items = new Seq<>(); // per sample: coreItemCount per item id
    private static final FloatSeq produced = new FloatSeq(), needed = new FloatSeq();
    private static double initHealth, initMax;
    private static int initCores;

    public static void register(Rpc rpc, Engine engine){
        rpc.register("score_stats", p -> {
            engine.requireGame();
            return report();
        });
    }

    /** Call after every load and restore. */
    public static void reset(){
        items.clear();
        produced.clear();
        needed.clear();
        tick0 = (long)state.tick;
        initHealth = initMax = 0;
        initCores = 0;
        for(Teams.TeamData td : state.teams.getActive()){
            if(td.team == state.rules.defaultTeam || td.team == Team.derelict) continue;
            for(CoreBuild c : td.cores){
                initCores++;
                initHealth += c.health;
                initMax += c.maxHealth;
            }
        }
        sample();
    }

    /** Call after each simulated tick. */
    public static void afterTick(){
        if(((long)state.tick - tick0) % PERIOD == 0) sample();
    }

    private static void sample(){
        int[] counts = new int[content.items().size];
        for(Item it : content.items()) counts[it.id] = state.stats.coreItemCount.get(it, 0);
        items.add(counts);
        float prod = 0, need = 0;
        IntSet seen = new IntSet();
        for(Building b : state.rules.defaultTeam.data().buildings){
            if(b.power == null) continue;
            PowerGraph g = b.power.graph;
            if(g == null || !seen.add(g.getID())) continue;
            prod += g.getLastPowerProduced();
            need += g.getLastPowerNeeded();
        }
        produced.add(prod * 60f); // per second
        needed.add(need * 60f);
    }

    static Jval report(){
        Jval o = Jval.newObject();
        o.put("tick", (long)state.tick);
        o.put("tick0", tick0);
        o.put("period", PERIOD);
        Jval series = Jval.newObject(), now = Jval.newObject();
        for(Item it : content.items()){
            int last = state.stats.coreItemCount.get(it, 0);
            if(last == 0) continue;
            now.put(it.name, last);
            Jval a = Jval.newArray();
            for(int[] s : items) a.add(s[it.id]);
            series.add(it.name, a);
        }
        o.add("delivered", series);
        o.add("delivered_now", now);
        Jval pw = Jval.newObject();
        Jval pa = Jval.newArray(), na = Jval.newArray();
        for(int i = 0; i < produced.size; i++){
            pa.add(Math.round(produced.get(i) * 10.0) / 10.0);
            na.add(Math.round(needed.get(i) * 10.0) / 10.0);
        }
        pw.add("produced", pa);
        pw.add("needed", na);
        o.add("power", pw);
        double h = 0, mx = 0;
        int n = 0;
        for(Teams.TeamData td : state.teams.getActive()){
            if(td.team == state.rules.defaultTeam || td.team == Team.derelict) continue;
            for(CoreBuild c : td.cores){
                n++;
                h += c.health;
                mx += c.maxHealth;
            }
        }
        o.add("enemy", Jx.obj("cores", n, "health", h, "max_health", mx, "initial_cores", initCores, "initial_health", initHealth, "initial_max_health", initMax));
        return o;
    }
}
