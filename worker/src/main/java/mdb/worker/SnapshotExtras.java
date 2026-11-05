package mdb.worker;

import arc.math.*;
import arc.util.*;
import arc.util.serialization.*;
import mindustry.entities.*;
import mindustry.game.*;
import mindustry.logic.*;
import mindustry.type.*;

import static mindustry.Vars.*;

/**
 * State the save format omits but game logic depends on (spec "Snapshot extras"): the seeded random generators'
 * internal state, {@code Lightning.lastSeed}, {@code EntityGroup.lastId}, {@code state.updateId}, the internal game
 * time, and the episode seed. 64-bit values travel as strings (JSON numbers are doubles).
 *
 * <p>Not captured, by design (a snapshot is a branch point, see the spec): bullets in flight, AI state, pathfinder
 * caches, pending {@code Time.run} tasks, and the physics separation generators (re-derived from the seed at load).
 * {@code Time.globalTime} is visual only.
 */
public final class SnapshotExtras{
    private SnapshotExtras(){}

    public static final int FORMAT = 2;

    public static Jval capture(Engine engine){
        Jval x = Jval.newObject();
        x.put("format", FORMAT);
        x.put("tick", (long)state.tick);
        x.put("mode", engine.modeName);
        x.put("seed", Long.toString(engine.seed));
        x.put("determinism_seed", Long.toString(Determinism.seed));
        x.put("time_internal", Long.toHexString(Double.doubleToRawLongBits(Time.getInternalTime())));
        x.put("rand_mathf", rand(Mathf.rand));
        x.put("rand_global", rand(GlobalVars.rand));
        x.put("rand_weather", rand(Weather.rand));
        x.put("lightning_last_seed", Lightning.lastSeed);
        x.put("entity_last_id", EntityGroup.lastId);
        x.put("update_id", Long.toString(state.updateId));
        return x;
    }

    /** Applies the extras after the save has loaded. {@code seed} and {@code mode} are applied by the caller earlier. */
    public static void apply(Jval x){
        if(x.has("time_internal")) Time.setInternalTime(Double.longBitsToDouble(Long.parseUnsignedLong(x.get("time_internal").asString(), 16)));
        if(x.has("rand_mathf")) rand(Mathf.rand, x.get("rand_mathf").asString());
        if(x.has("rand_global")) rand(GlobalVars.rand, x.get("rand_global").asString());
        if(x.has("rand_weather")) rand(Weather.rand, x.get("rand_weather").asString());
        if(x.has("lightning_last_seed")) Lightning.lastSeed = x.get("lightning_last_seed").asInt();
        if(x.has("entity_last_id")) EntityGroup.lastId = x.get("entity_last_id").asInt();
        if(x.has("update_id")) state.updateId = Long.parseLong(x.get("update_id").asString());
    }

    private static String rand(Rand r){
        return Long.toHexString(r.seed0) + ":" + Long.toHexString(r.seed1);
    }

    private static void rand(Rand r, String s){
        String[] parts = s.split(":");
        r.setState(Long.parseUnsignedLong(parts[0], 16), Long.parseUnsignedLong(parts[1], 16));
    }
}
