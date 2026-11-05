package mdb.worker.observe;

import arc.struct.*;
import arc.util.serialization.*;
import mdb.worker.*;
import mindustry.game.*;
import mindustry.type.*;

import static mindustry.Vars.*;

/** Wave composition from {@code state.rules.spawns} (game/SpawnGroup.java:25-77). */
final class Waves{
    private Waves(){}

    /** Ground and air spawn points. */
    static Jval spawns(){
        Jval a = Jval.newArray();
        for(var t : spawner.getSpawns()) a.add(Jx.obj("x", t.x, "y", t.y));
        return a;
    }

    /** The wave that will spawn after {@code ahead} more countdowns (0 = the next one). */
    static Jval wave(int ahead){
        int w = state.wave + ahead; // WaveSpawner spawns state.wave using group index (state.wave - 1)
        int idx = w - 1;
        Jval groups = Jval.newArray();
        int total = 0;
        for(SpawnGroup g : state.rules.spawns){
            if(g.type == null) continue;
            int n = g.getSpawned(idx);
            if(n <= 0) continue;
            total += n;
            float shield = g.getShield(idx);
            groups.add(Jx.obj("unit", g.type.name, "n", n, "shield", shield > 0 ? (double)Math.round(shield) : null,
                "air", g.type.flying ? true : null, "boss", g.effect != null && g.effect.name.equals("boss") ? true : null,
                "spawn", g.spawn >= 0 ? Jx.obj("x", arc.math.geom.Point2.x(g.spawn), "y", arc.math.geom.Point2.y(g.spawn)) : null));
        }
        float seconds;
        if(!state.rules.waves || !state.rules.waveTimer) seconds = -1;
        else seconds = (ahead == 0 ? state.wavetime : state.wavetime + ahead * state.rules.waveSpacing) / 60f;
        return Jx.obj("wave", w, "in", seconds >= 0 ? (double)Jx.r2(seconds) : null, "enemies", total, "groups", groups);
    }

    static Jval info(int n){
        Jval waves = Jval.newArray();
        for(int i = 0; i < n; i++) waves.add(wave(i));
        return Jx.obj("current_wave", state.wave, "waves_enabled", state.rules.waves, "timer", state.rules.waveTimer,
            "countdown", state.rules.waves && state.rules.waveTimer ? (double)Jx.r2(state.wavetime / 60f) : null,
            "win_wave", state.rules.winWave > 0 ? state.rules.winWave : null,
            "spawn_points", spawns(), "waves", waves);
    }

    /** Next waves in digest form: {"2": {"dagger": 3, "flare": 1}} keyed by wave number. */
    static Jval digest(int n){
        Jval out = Jval.newArray();
        for(int i = 0; i < n; i++){
            Jval w = wave(i);
            Jval comp = Jval.newObject();
            for(Jval g : w.get("groups").asArray()){
                String k = g.getString("unit", "?");
                comp.put(k, comp.getInt(k, 0) + g.getInt("n", 0));
            }
            out.add(Jx.obj("wave", w.getInt("wave", 0), "units", comp));
        }
        return out;
    }
}
