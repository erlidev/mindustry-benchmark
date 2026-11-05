package mdb.worker;

import arc.util.serialization.*;
import mindustry.core.*;

import java.util.*;

import static mindustry.Vars.*;

/**
 * Core RPC methods: info, load, step, observe, snapshot, restore, shutdown, plus ping/methods.
 * Other modules follow the same pattern: a static {@code register(Rpc rpc, Engine engine)} adding
 * entries with {@code rpc.register("name", params -> result)}, wired in {@link Main}.
 */
public final class CoreMethods{
    private CoreMethods(){}

    public static void register(Rpc rpc, Engine engine){
        rpc.register("ping", p -> Jval.valueOf("pong"));

        rpc.register("methods", p -> {
            Jval a = Jval.newArray();
            for(String m : rpc.methodNames()) a.add(m);
            return a;
        });

        rpc.register("info", p -> info(engine));

        rpc.register("load", p -> {
            String map = p.str("map", p.str("path", null));
            if(map == null) throw RpcException.invalidParams("missing required parameter 'map' (built-in map name or path to a .msav)");
            String mode = p.str("mode", "survival");
            long seed = p.integer("seed", 0);
            long t0 = System.nanoTime();
            engine.load(map, mode, p.object("rules"), seed);
            Jval r = Jval.newObject();
            r.put("map", state.map.name());
            r.put("width", world.width());
            r.put("height", world.height());
            r.put("mode", mode);
            r.put("seed", seed);
            r.put("tick", (long)state.tick);
            r.put("load_ms", (System.nanoTime() - t0) / 1_000_000.0);
            r.put("fog", state.rules.fog);
            r.add("rules", rulesSummary());
            return r;
        });

        rpc.register("step", p -> {
            long max = p.integer("max_ticks", 1);
            if(max < 0 || max > 10_000_000) throw RpcException.invalidParams("'max_ticks' must be in 0..10000000");
            StepConditions until = StepConditions.parse(p.raw("until"));
            Engine.StepResult res = engine.step(max, until);
            Jval r = Jval.newObject();
            r.put("ticks", res.ticks);
            r.put("tick", res.tick);
            r.put("reason", res.reason);
            Jval events = Jval.newArray();
            for(Jval e : res.events) events.add(e);
            r.add("events", events);
            return r;
        });

        rpc.register("observe", p -> engine.observe());

        rpc.register("state_hash", p -> {
            engine.requireGame();
            StateHash.Result h = StateHash.compute();
            Jval r = Jval.newObject();
            r.put("state_hash", h.total);
            Jval parts = Jval.newObject();
            for(var e : h.parts) parts.put(e.key, e.value);
            r.add("parts", parts);
            r.put("tick", (long)state.tick);
            return r;
        });

        rpc.register("snapshot", p -> {
            long t0 = System.nanoTime();
            Engine.Snapshot s = engine.snapshot();
            Jval r = Jval.newObject();
            r.put("data", Base64.getEncoder().encodeToString(s.save));
            r.put("size", s.save.length);
            r.add("extras", s.extras);
            r.put("tick", (long)state.tick);
            r.put("save_ms", (System.nanoTime() - t0) / 1_000_000.0);
            return r;
        });

        rpc.register("restore", p -> {
            String data = p.requireStr("data");
            byte[] bytes;
            try{
                bytes = Base64.getDecoder().decode(data);
            }catch(IllegalArgumentException e){
                throw RpcException.invalidParams("'data' is not valid base64");
            }
            long t0 = System.nanoTime();
            engine.restore(bytes, p.object("extras"));
            Jval r = Jval.newObject();
            r.put("tick", (long)state.tick);
            r.put("load_ms", (System.nanoTime() - t0) / 1_000_000.0);
            return r;
        });

        rpc.register("shutdown", p -> {
            rpc.requestStop();
            return Jval.valueOf("bye");
        });
    }

    /** Key rules for the loaded game (full rules JSON is available via a future 'rules' method). */
    static Jval rulesSummary(){
        Jval r = Jval.newObject();
        r.put("waves", state.rules.waves);
        r.put("wave_timer", state.rules.waveTimer);
        r.put("wave_spacing", (double)state.rules.waveSpacing);
        r.put("initial_wave_spacing", (double)state.rules.initialWaveSpacing);
        r.put("win_wave", state.rules.winWave);
        r.put("wait_enemies", state.rules.waitEnemies);
        r.put("attack_mode", state.rules.attackMode);
        r.put("pvp", state.rules.pvp);
        r.put("infinite_resources", state.rules.infiniteResources);
        r.put("can_game_over", state.rules.canGameOver);
        r.put("fog", state.rules.fog);
        r.put("objectives", state.rules.objectives.all.size);
        Jval loadout = Jval.newObject();
        for(var stack : state.rules.loadout) loadout.put(stack.item.name, stack.amount);
        r.add("loadout", loadout);
        return r;
    }

    static Jval info(Engine engine){
        Jval r = Jval.newObject();
        Jval eng = Jval.newObject();
        eng.put("version", Version.buildString());
        eng.put("build", Version.build);
        eng.put("revision", Version.revision);
        eng.put("type", Version.type);
        eng.put("modifier", Version.modifier);
        eng.put("version_commit_hash", Version.commitHash);
        eng.put("pinned_build", Engine.EXPECTED_BUILD);
        eng.put("pinned_revision", Engine.EXPECTED_REVISION);
        for(String k : new String[]{"engine_commit", "arc_hash", "arc_source", "patchset_sha256", "jar_sha256", "jar_content_sha256"}){
            String v = engine.engineInfo.getProperty(k);
            if(v != null) eng.put(k, v);
        }
        eng.put("benchmark_revision", engine.engineInfo.getProperty("benchmark_revision", Engine.BENCHMARK_REVISION));
        eng.put("content_hash", engine.contentHash);
        r.add("engine", eng);
        Jval w = Jval.newObject();
        w.put("java", System.getProperty("java.version"));
        w.put("data_dir", engine.dataDir.absolutePath());
        w.put("boot_ms", engine.bootMillis);
        w.put("has_game", engine.hasGame());
        w.put("faulted", engine.faulted);
        r.add("worker", w);
        r.put("frame_seconds", (double)FixedGraphics.FRAME_SECONDS);
        // flat copies for convenience
        r.put("build", Version.build);
        r.put("content_hash", engine.contentHash);
        return r;
    }
}
