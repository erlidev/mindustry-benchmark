package mdb.worker;

import arc.*;
import arc.files.*;
import arc.math.*;
import arc.struct.*;
import arc.util.*;
import arc.util.io.*;
import arc.util.serialization.*;
import arc.util.serialization.Jval.*;
import mindustry.*;
import mindustry.core.*;
import mindustry.entities.*;
import mindustry.core.GameState.*;
import mindustry.game.*;
import mindustry.game.EventType.*;
import mindustry.game.Teams.*;
import mindustry.gen.*;
import mindustry.io.*;
import mindustry.maps.*;
import mindustry.maps.Map;
import mindustry.net.*;
import mindustry.type.*;
import mindustry.ui.*;
import mindustry.world.blocks.storage.CoreBlock.*;

import java.io.*;
import java.util.*;
import java.util.zip.*;

import static mindustry.Vars.*;

/**
 * Owns the one Mindustry world of this JVM and all operations on it. Everything runs on the thread that called
 * {@link #boot()} (the RPC thread); the game advances only inside {@link #step}.
 *
 * <p>Boot sequence follows server/src/mindustry/server/ServerLauncher.java with the differences listed in
 * docs/worker-rpc.md: English bundle loaded first, per-episode data directory, no ServerControl, no mods,
 * stub network provider, block colours loaded, fixed 1/60 s frames.
 */
public class Engine{
    public static final int EXPECTED_BUILD = 160, EXPECTED_REVISION = 7;
    public static final String BENCHMARK_REVISION = "mdb-1.0";

    public final Fi dataDir;
    public final Properties engineInfo = new Properties();
    public StepApplication app;
    public String contentHash;
    public long bootMillis;
    /** Set when the engine threw during a frame; the world may be inconsistent, so game methods refuse. */
    public boolean faulted;
    /** Rules/mode of the last {@code load}, for observation. */
    public String modeName = "";
    public long seed;
    /** Run once before every tick of {@link #step} (gameplay: drives player movement). */
    public Runnable beforeTick;
    /** Campaign mode (mdb.worker.campaign): the data directory's settings.bin and saves/ are kept across boots, and sector worlds keep their rules.sector. */
    public static boolean campaignMode;
    /** Campaign mode: added to the displayed tick so it keeps counting across sector changes (state.tick restarts per sector). */
    public static long tickOffset;
    /** Network provider installed at boot: the stub (no sockets) by default; the spectator mirror/lobby use the real ArcNetProvider. */
    public static java.util.function.Supplier<Net.NetProvider> netProvider = StubNetProvider::new;

    private Throwable bootFailure;

    public Engine(Fi dataDir){
        this.dataDir = dataDir;
    }

    // ------------------------------------------------------------------ boot

    public void boot(){
        long t0 = System.nanoTime();
        loadEngineInfo();
        Locale.setDefault(Locale.ENGLISH);
        Vars.platform = new Platform(){};
        Vars.net = new Net(netProvider.get());
        Time.setDeltaProvider(() -> 1f);

        app = new StepApplication(new ApplicationListener(){
            @Override
            public void init(){
                try{
                    initGame();
                }catch(Throwable t){
                    bootFailure = t;
                }
            }
        }, t -> Log.err("fatal engine error", t));
        app.start();
        if(bootFailure != null) throw new IllegalStateException("engine boot failed: " + bootFailure, bootFailure);
        bootMillis = (System.nanoTime() - t0) / 1_000_000;
    }

    private void loadEngineInfo(){
        // written by engine/scripts/build-engine.sh into engine/dist/assets/ (on the worker classpath)
        try(InputStream in = Engine.class.getResourceAsStream("/engine-info.properties")){
            if(in != null) engineInfo.load(in);
        }catch(IOException e){
            Log.warn("could not read engine-info.properties: @", e);
        }
    }

    private void initGame(){
        if(FixedGraphics.FRAME_SECONDS * 60f != 1f){
            throw new IllegalStateException("frame delta does not multiply to exactly one tick");
        }
        dataDir.mkdirs();
        Core.settings.setDataDirectory(dataDir);
        // Settings carry no benchmark state; start from defaults every boot (also avoids reading a half-written file).
        if(!campaignMode){
            dataDir.child("settings.bin").delete();
            dataDir.child("settings_backup.bin").delete();
        }
        Vars.loadLocales = false;
        Vars.headless = true;

        // English bundle before any content is created (names/descriptions are read from it).
        Core.bundle = I18NBundle.createBundle(Core.files.internal("bundles/bundle"), Locale.ENGLISH);
        StringMap globalBundle = new StringMap();
        PropertiesUtils.load(globalBundle, Core.files.internal("bundles/global.properties").reader("UTF-8"));
        Core.bundle.getProperties().putAll(globalBundle);

        Vars.loadSettings();
        Vars.init();

        // Version gate: the benchmark only runs the 160 line.
        if(Version.build != EXPECTED_BUILD){
            throw new IllegalStateException("unsupported Mindustry build " + Version.build + "." + Version.revision
                + " (expected " + EXPECTED_BUILD + "." + EXPECTED_REVISION + "); refusing to start");
        }
        if(Version.revision != EXPECTED_REVISION){
            Log.warn("Mindustry revision @ differs from pinned @ (benchmark revision @)", Version.revision, EXPECTED_REVISION, BENCHMARK_REVISION);
        }
        if(mods.list().size > 0){
            throw new IllegalStateException("mods are not allowed in the worker (found " + mods.list().size + ")");
        }

        UI.loadColors();
        Fonts.loadContentIconsHeadless();

        content.createBaseContent();
        content.init();
        // sprites/block_colors.png is excluded from the server jar; we ship it in engine/dist/assets (minimap colours).
        content.loadColors();
        bases.load();

        Core.app.addListener(new ApplicationListener(){ @Override public void update(){ asyncCore.begin(); } });
        Core.app.addListener(logic = new Logic());
        Core.app.addListener(netServer = new NetServer());
        Core.app.addListener(new ApplicationListener(){ @Override public void update(){ asyncCore.end(); } });

        contentHash = ContentHash.compute();
        Log.info("Engine ready: build @ rev @ commit @ content @", Version.build, Version.revision, Version.commitHash, contentHash);
    }

    // ------------------------------------------------------------------ game lifecycle

    public boolean hasGame(){
        return state != null && state.isGame() && world.tiles != null && world.width() > 0;
    }

    public void requireGame(){
        if(faulted) throw RpcException.app("engine_faulted", "the engine threw during a previous step; restart the worker");
        if(!hasGame()) throw RpcException.app("no_game", "no game loaded; call 'load' or 'restore' first");
    }

    /** Finds a built-in map by name (maps/{serpulo,default,erekir}/NAME.msav) or an existing .msav path. */
    public Fi resolveMap(String nameOrPath){
        boolean looksLikePath = nameOrPath.contains("/") || nameOrPath.endsWith("." + mapExtension);
        if(looksLikePath){
            Fi f = new Fi(nameOrPath);
            if(!f.exists()) throw RpcException.app("map_not_found", "map file not found: " + nameOrPath);
            return f;
        }
        for(String dir : new String[]{"serpulo/", "", "default/", "erekir/"}){
            Fi f = tree.get("maps/" + dir + nameOrPath + "." + mapExtension);
            if(f.exists()) return f;
        }
        throw RpcException.app("map_not_found", "no built-in map named '" + nameOrPath + "'");
    }

    public Rules buildRules(Map map, Gamemode mode, Jval overrides){
        Rules rules = map.applyRules(mode);
        if(overrides != null && overrides.isObject() && overrides.asObject().size > 0){
            try{
                JsonIO.read(rules, overrides.toString(Jformat.plain));
            }catch(Throwable t){
                throw RpcException.invalidParams("invalid rules overrides: " + Strings.getSimpleMessage(t));
            }
        }
        return rules;
    }

    /** Loads a map into a fresh game in the given mode and starts it (like ServerControl's host command). */
    public void load(String mapNameOrPath, String modeStr, Jval rulesOverrides, long seed){
        if(faulted) throw RpcException.app("engine_faulted", "the engine threw during a previous step; restart the worker");
        Gamemode mode;
        try{
            mode = Gamemode.valueOf(modeStr);
        }catch(IllegalArgumentException e){
            throw RpcException.invalidParams("unknown mode '" + modeStr + "' (survival|sandbox|attack|pvp)");
        }
        if(rulesOverrides != null && rulesOverrides.isObject() && rulesOverrides.has("fog") && rulesOverrides.get("fog").isTrue()){
            throw RpcException.app("fog_unsupported", "rules.fog=true is not supported by this benchmark version (fog of war is deferred)");
        }

        Fi file = resolveMap(mapNameOrPath);
        Map map;
        try{
            map = MapIO.createMap(file, false);
        }catch(Throwable t){
            throw RpcException.app("load_failed", "could not read map: " + Strings.getSimpleMessage(t));
        }
        Rules effective = buildRules(map, mode, rulesOverrides);
        if(effective.fog){
            throw RpcException.app("fog_unsupported", "map '" + map.name() + "' enables fog; pass rules {\"fog\": false} to override (fog of war is not supported)");
        }

        try{
            resetForNewWorld();
            // Map loading scatters boulders etc. with the global Mathf.rand, which Team's static init seeds randomly
            // (game/Team.java:44-53). Determinism.reseed seeds it (and GlobalVars.rand, Weather.rand, the physics
            // separation generators via Determinism.derive) from the episode seed before anything draws from them.
            Determinism.reseed(seed);
            world.loadMap(map, map.applyRules(mode));
            if(state.map != map) throw new MapException(map, "map failed to load (see log)");
            state.rules = buildRules(map, mode, rulesOverrides);
            state.rules.sector = null;
            Events.fire(new RulesLoadEvent(state.rules));
            logic.play();
        }catch(Throwable t){
            logic.reset();
            throw RpcException.app("load_failed", "loading map '" + mapNameOrPath + "' failed: " + Strings.getSimpleMessage(t));
        }
        this.modeName = mode.name();
        this.seed = seed;
        ScoreStats.reset();
        Log.info("Loaded map '@' (@x@) mode @", map.name(), world.width(), world.height(), mode);
    }

    /**
     * Brings JVM-global state to what a fresh JVM has before a world is created (so that a load or restore in a
     * long-lived worker is indistinguishable from one in a new JVM): pending main-thread posts and {@code Time.run}
     * tasks from the previous world are discarded, id counters and the internal clock restart.
     */
    public void resetForNewWorld(){
        app.drainPosts(); // e.g. Pathfinder's mainList.add(path) posted by the previous world must not leak into the next
        logic.reset(); // also clears Time.run tasks
        Groups.updatePooling(); // entities removed by the reset are freed (and re-id'd: Bullet.reset draws EntityGroup.nextId) on the next frame otherwise
        app.drainPosts();
        clearPools();
        Time.setInternalTime(0);
        EntityGroup.lastId = 0;
    }

    /**
     * Empties every Arc object pool. Pooled objects (bullets, status entries, ...) come back from {@code Pools} with
     * whatever their previous life left behind in fields that {@code reset()} does not clear, so a world created in a
     * JVM that already ran one would otherwise differ from the same world in a fresh JVM.
     */
    @SuppressWarnings({"unchecked", "rawtypes"})
    private static void clearPools(){
        try{
            java.lang.reflect.Field f = arc.util.pooling.Pools.class.getDeclaredField("typePools");
            f.setAccessible(true);
            ObjectMap<Class, arc.util.pooling.Pool> pools = (ObjectMap<Class, arc.util.pooling.Pool>)f.get(null);
            synchronized(arc.util.pooling.Pools.class){
                for(arc.util.pooling.Pool p : pools.values()) p.clear();
            }
        }catch(Throwable t){
            Log.warn("could not clear object pools: @", t);
        }
    }

    // ------------------------------------------------------------------ stepping

    public static final class StepResult{
        public long ticks;
        public long tick;
        public String reason = "max_ticks";
        public final Seq<Jval> events = new Seq<>();
        /** Extra result fields (events_dropped, kills) from {@link StepConditions#end}. */
        public Jval extra;
    }

    /**
     * Advances up to {@code maxTicks} frames (one frame = one tick), stopping early when a condition fires.
     * {@code until} is the hook part C extends with the full list of wait conditions.
     */
    public StepResult step(long maxTicks, StepConditions until){
        requireGame();
        StepResult r = new StepResult();
        if(state.gameOver){
            r.reason = "game_over";
            r.tick = (long)state.tick + tickOffset;
            return r;
        }
        until.begin();
        try{
            for(long i = 0; i < maxTicks; i++){
                if(beforeTick != null) beforeTick.run();
                app.frame();
                ScoreStats.afterTick();
                r.ticks++;
                String why = until.check(r.events);
                if(why != null){
                    r.reason = why;
                    break;
                }
            }
        }catch(Throwable t){
            faulted = true;
            Log.err("engine fault during step", t);
            throw RpcException.app("engine_fault", "engine threw during step: " + Strings.getSimpleMessage(t));
        }
        Jval[] extra = new Jval[1];
        until.end(r.events, extra);
        r.extra = extra[0];
        r.tick = (long)state.tick + tickOffset;
        return r;
    }

    // ------------------------------------------------------------------ observation

    public Jval observe(){
        requireGame();
        Jval o = Jval.newObject();
        o.put("tick", (long)state.tick + tickOffset);
        o.put("wave", state.wave);
        o.put("wavetime", (double)state.wavetime);
        o.put("enemies", state.enemies);
        o.put("game_over", state.gameOver);
        o.put("mode", modeName);
        Jval map = Jval.newObject();
        map.put("name", state.map == null ? "" : state.map.name());
        map.put("width", world.width());
        map.put("height", world.height());
        o.add("map", map);

        Jval cores = Jval.newArray();
        Seq<TeamData> teams = new Seq<>(state.teams.getActive());
        teams.sort((a, b) -> Integer.compare(a.team.id, b.team.id));
        for(TeamData td : teams){
            Seq<CoreBuild> sorted = new Seq<>(td.cores);
            sorted.sort((a, b) -> Integer.compare(a.pos(), b.pos()));
            for(CoreBuild core : sorted){
                Jval c = Jval.newObject();
                c.put("team", td.team.name);
                c.put("x", core.tileX());
                c.put("y", core.tileY());
                c.put("health", (double)core.health);
                Jval items = Jval.newObject();
                for(Item item : content.items()){
                    int amt = core.items.get(item);
                    if(amt > 0) items.put(item.name, amt);
                }
                c.add("items", items);
                cores.add(c);
            }
        }
        o.add("cores", cores);

        StateHash.Result h = StateHash.compute();
        o.put("state_hash", h.total);
        Jval parts = Jval.newObject();
        for(var e : h.parts) parts.put(e.key, e.value);
        o.add("state_hash_parts", parts);
        return o;
    }

    public String stateHash(){
        return StateHash.compute().total;
    }

    // ------------------------------------------------------------------ snapshot / restore

    public static final class Snapshot{
        public byte[] save;
        public Jval extras;
    }

    public Snapshot snapshot(){
        requireGame();
        Snapshot s = new Snapshot();
        ByteArrayOutputStream bos = new ByteArrayOutputStream(1 << 17);
        // same stream stack as SaveIO.write(Fi): deflate, then the DataOutputStream inside SaveIO.write
        SaveIO.write(new FastDeflaterOutputStream(bos), new SaveOptions());
        s.save = bos.toByteArray();
        s.extras = SnapshotExtras.capture(this);
        return s;
    }

    public void restore(byte[] save, Jval extras){
        if(faulted) throw RpcException.app("engine_faulted", "the engine threw during a previous step; restart the worker");
        boolean haveExtras = extras != null && extras.isObject();
        try{
            resetForNewWorld();
            // seed first: the physics generators are derived from it when the world loads
            long episodeSeed = haveExtras && extras.has("determinism_seed") ? Long.parseLong(extras.get("determinism_seed").asString()) : seed;
            Determinism.reseed(episodeSeed);
            SaveIO.load(new InflaterInputStream(new ByteArrayInputStream(save)), world.context);
        }catch(Throwable t){
            logic.reset();
            throw RpcException.app("restore_failed", "could not load snapshot: " + Strings.getSimpleMessage(t));
        }
        if(!campaignMode) state.rules.sector = null;
        state.set(State.playing);
        Time.clear(); // pending Time.run tasks are not part of the save
        if(haveExtras){
            if(extras.has("mode")) modeName = extras.get("mode").asString();
            if(extras.has("seed")) seed = Long.parseLong(extras.get("seed").asString());
            SnapshotExtras.apply(extras);
        }
        ScoreStats.reset();
    }

    public void shutdown(){
        try{
            app.shutdown();
        }catch(Throwable t){
            Log.err(t);
        }
    }
}
