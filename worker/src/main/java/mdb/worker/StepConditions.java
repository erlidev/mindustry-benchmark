package mdb.worker;

import arc.struct.*;
import arc.util.serialization.*;
import mindustry.game.*;

import static mindustry.Vars.*;

/**
 * Early-exit conditions for {@code step}. Parsed from the {@code until} object; checked after every tick.
 *
 * <p>Always active: {@code game_over}. Currently optional: {@code wave_spawned: true}, {@code tick_at_least: N}.
 * Part C extends {@link #parse} and {@link #check} with the spec's list (core_damaged, enemy_near, ...). Each condition
 * that fires appends an event object ({@code type}, {@code tick}) to the events list and returns its reason name.
 */
public class StepConditions{
    private boolean waveSpawned;
    private long tickAtLeast = -1;
    private int startWave;

    public static StepConditions parse(Jval until){
        StepConditions c = new StepConditions();
        if(until == null || until.isNull()) return c;
        if(!until.isObject()) throw RpcException.invalidParams("'until' must be an object");
        for(var e : until.asObject()){
            switch(e.key){
                case "wave_spawned" -> c.waveSpawned = e.value.asBool();
                case "tick_at_least" -> c.tickAtLeast = e.value.asLong();
                default -> throw RpcException.invalidParams("unknown until condition '" + e.key + "'");
            }
        }
        return c;
    }

    /** Snapshot baseline values at the start of a step. */
    public void begin(){
        startWave = state.wave;
    }

    /** Returns the reason name of a condition that fired this tick, or null. Adds an event for it. */
    public String check(Seq<Jval> events){
        if(state.gameOver) return fire(events, "game_over");
        if(waveSpawned && state.wave != startWave) return fire(events, "wave_spawned");
        if(tickAtLeast >= 0 && state.tick >= tickAtLeast) return fire(events, "tick_at_least");
        return null;
    }

    private static String fire(Seq<Jval> events, String type){
        Jval e = Jval.newObject();
        e.put("type", type);
        e.put("tick", (long)state.tick);
        events.add(e);
        return type;
    }
}
