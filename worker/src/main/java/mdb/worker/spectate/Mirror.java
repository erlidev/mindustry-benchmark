package mdb.worker.spectate;

import arc.files.*;
import arc.struct.*;
import arc.util.*;
import arc.util.serialization.*;
import mdb.worker.*;
import mdb.worker.net.PlayerManager.*;
import mindustry.gen.*;
import mindustry.net.*;

import java.io.*;
import java.nio.charset.*;
import java.util.*;
import java.util.concurrent.*;

import static mindustry.Vars.*;

/**
 * The mirror worker (spec "Live spectating"): replays an episode from its run directory for spectators.
 *
 * <p>It loads the episode's scenario and seed, applies each {@code actions.jsonl} row at the logged tick and steps the logged
 * chunks, exactly like {@code mdb replay}, but paced at {@code speed} x real time and fed from the files the live service is
 * still appending to. It trails the live game and waits when it has caught up. At each keyframe it compares its state hash with the
 * live one and on a mismatch reloads the live keyframe. It hosts a real network server so the unmodified client can join as a
 * spectator ({@link SpectatorNet}); the live episode never knows it exists and never waits for it.
 */
public class Mirror{
    public static final int KEYFRAME_EVERY_TURNS = 10;
    /** How long a finished row waits for the keyframe entry the live service writes a moment after the row. */
    static final long KEYFRAME_WAIT_MS = 5000;

    public enum State{loading, playing, paused, waiting, ended, error}

    // configuration
    final Fi runDir, dataDir;
    final int port;
    final String statusFile;
    final double idleExitSeconds;
    final boolean watchStdin;
    boolean exitAtEnd;
    final PrintStream events;

    // playback (shared by all spectators; written by the main loop only, requests come through the queue)
    volatile double speed;       // ticks per real tick; <= 0 means "as fast as possible" (tests / measurements)
    volatile boolean paused;
    /** Tests / operator: play at full speed until this many turns are done, then pause. */
    volatile int runToTurn;
    final ConcurrentLinkedQueue<String> commands = new ConcurrentLinkedQueue<>();
    /** A seek asked for by a spectator or the operator; carried out by the main loop between steps (never inside an engine frame). */
    static class SeekReq{
        long tick = -1;
        int turn = -1;
        boolean live;
        String who, what;
    }
    volatile SeekReq pendingSeek;
    /** Wall-clock seconds a seek may take to stay on the exact timeline (replay from the start or from here); beyond it the nearest keyframe is loaded (approximate). */
    double seekBudget = 6;
    /** Start position: "live" (running episodes) or "begin". */
    String start = "begin";
    /** True while the world is the bit-exact replay of the live game (false after a keyframe reload: a branch with some transient state missing). */
    boolean exactTimeline = true;
    /** Entity snapshot interval in ms (the engine default is 200: units visibly step at 5 Hz). */
    int snapshotMs = 60;
    boolean inSeek;
    long nextSeekAt, lastSeekNanos;
    /** Measured fast-forward speed in ticks per second (prior until a seek measured it). */
    double ffRate = 20000;
    final Timeline timeline = new Timeline();
    final Seq<Jval> seekLog = new Seq<>();

    EpisodeLog log;
    Engine engine;
    Rpc rpc;
    final SpectatorNet spectators = new SpectatorNet();
    MirrorHud hud;
    State state = State.loading;
    String error;

    // replay position
    final Seq<EpisodeLog.Row> rows = new Seq<>();
    int nextRow;
    EpisodeLog.Row current;
    int remaining;
    int turnsDone;
    long tick;
    long liveTick;
    int liveTurn;
    final IntMap<EpisodeLog.Keyframe> keyframes = new IntMap<>();
    int latestKeyframeTurn = -1;
    int checkTurn = -1;
    long checkSince;

    // statistics
    int resyncs, keyframesChecked, keyframesOk;
    boolean initialOk, initialChecked;
    long ticksPlayed;
    long playNanos;
    final Seq<Jval> checks = new Seq<>();
    final Seq<Jval> joins = new Seq<>();
    final Seq<Jval> resyncLog = new Seq<>();
    long startMillis = Time.millis(), lastLeaveMillis;
    boolean everJoined;
    volatile boolean quit;
    String lobbyHost = "127.0.0.1";
    int lobbyPort = -1;
    String quitReason = "";

    double budget;
    long lastNanos = System.nanoTime();
    long lastLogPoll, lastStatus;
    StepConditions noUntil;

    public Mirror(Fi runDir, Fi dataDir, int port, double speed, boolean startPaused, String statusFile, double idleExitSeconds,
                  boolean watchStdin, PrintStream events){
        this.runDir = runDir;
        this.dataDir = dataDir;
        this.port = port;
        this.speed = speed;
        this.paused = startPaused;
        this.statusFile = statusFile;
        this.idleExitSeconds = idleExitSeconds;
        this.watchStdin = watchStdin;
        this.events = events;
    }

    // ------------------------------------------------------------------ lifecycle

    public int run(){
        try{
            log = new EpisodeLog(runDir);
            Engine.netProvider = SpectateNetProvider::new;
            engine = new Engine(dataDir);
            engine.boot();
            rpc = new Rpc(new PrintStream(OutputStream.nullOutputStream()));
            CoreMethods.register(rpc, engine);
            GameplayMethods.register(rpc, engine);
            ContentMethods.register(rpc, engine);

            loadInitial();
            net.host(port);
            SpectatorNet.disableDiscovery();
            addAgents();
            spectators.onJoin = this::spectatorJoined;
            spectators.onLeave = p -> lastLeaveMillis = Time.millis();
            spectators.install();
            spectators.reassign();
            // PlayerConnect fires in the same call (same tick) that serialised the world for the joiner: the hash recorded here is the
            // one the spectator's client can reproduce from the world stream it received.
            arc.Events.on(mindustry.game.EventType.PlayerConnect.class, e -> recordJoin(e.player));
            hud = new MirrorHud(this);
            noUntil = StepConditions.parse(null, state_defaultTeam());
            state = paused ? State.paused : State.waiting;
            if(watchStdin) startStdinReader();
            if(start.equals("live")) requestLive("start");
            Log.info("mirror of @ listening on port @ (speed @, @)", log.id(), port, speed, paused ? "paused" : "playing");
            event(Jx.obj("event", "ready", "port", port, "episode", log.id(), "pid", ProcessHandle.current().pid()));
            writeStatus(true);
            loop();
        }catch(Throwable t){
            Log.err("mirror failed", t);
            state = State.error;
            error = t.toString();
            try{ writeStatus(true); }catch(Throwable ignored){}
            event(Jx.obj("event", "error", "message", String.valueOf(t)));
            return 3;
        }finally{
            try{ if(engine != null) engine.shutdown(); }catch(Throwable ignored){}
        }
        Log.info("mirror exiting: @", quitReason);
        event(Jx.obj("event", "exit", "reason", quitReason));
        return 0;
    }

    private static mindustry.game.Team state_defaultTeam(){
        return mindustry.Vars.state.rules.defaultTeam;
    }

    void event(Jval o){
        if(events == null) return;
        synchronized(events){
            events.println(o.toString(Jval.Jformat.plain));
            events.flush();
        }
    }

    /** Same calls, in the same order, as {@code Episode.start} / {@code mdb replay}. */
    private void loadInitial() throws Exception{
        Jval sc = log.scenario();
        String map = EpisodeLog.str(sc, "map_file", "");
        if(map.isEmpty()) map = EpisodeLog.str(sc, "map", "");
        Jval params = Jval.newObject();
        params.put("map", map);
        params.put("mode", EpisodeLog.str(sc, "mode", "survival"));
        params.put("seed", log.seed());
        Jval rules = sc.get("rules");
        if(rules != null && rules.isObject() && rules.asObject().size > 0) params.add("rules", rules);
        Jval teamRules = sc.get("team_rules");
        if(teamRules != null && teamRules.isObject() && teamRules.asObject().size > 0) params.add("team_rules", teamRules);
        Jval load = rpc.call("load", params);
        tick = (long)EpisodeLog.num(load, "tick", 0);
        // The agents' players need a hosting net (net.server()); the real server is opened between load and add_player
        // by run(), so spectators can never connect to a half-built world.
    }

    void addAgents() throws Exception{
        Jval slots = log.episode.get("slots");
        if(slots != null && slots.isArray()){
            for(Jval s : slots.asArray()){
                int idx = (int)EpisodeLog.num(s, "index", 0);
                rpc.call("add_player", Jx.obj("slot", idx, "team", EpisodeLog.str(s, "team", null), "name", "agent" + idx));
            }
        }
        rpc.call("map_info", null);
        engine.snapshot(); // the live service snapshotted before hashing; snapshotting has side effects the hash can see
        String h0 = engine.stateHash();
        String want = log.initialHash();
        boolean ok0 = want == null || want.equals(h0);
        if(!initialChecked){
            initialChecked = true;
            initialOk = ok0;
        }
        if(!ok0 && !initialOk) Log.warn("mirror initial state hash @ differs from the live episode's @", h0, want);
        // PlayerManager.prepareServer turned off entity/block snapshots for in-process players; real spectators need them.
        mindustry.net.Administration.Config.snapshotInterval.set(snapshotMs);
        arc.Core.settings.put("blocksync", true);
        mindustry.net.Administration.Config.antiSpam.set(true);
        mindustry.net.Administration.Config.interactRateKick.set(1_000_000);
        if(spectators != null && hud != null) spectators.reassign();
    }

    // ------------------------------------------------------------------ main loop

    private void loop() throws Exception{
        while(!quit){
            long now = System.nanoTime();
            long millis = Time.millis();
            drainCommands();
            if(millis - lastLogPoll >= 100){
                lastLogPoll = millis;
                pollLog();
            }
            SeekReq sk = pendingSeek;
            if(sk != null && now >= nextSeekAt){
                pendingSeek = null;
                doSeek(sk);
                // a seek is a burst of full-speed simulation: leave at least twice its duration before the next one (a newer request
                // replaces the waiting one), so repeated clicking cannot keep a core busy next to the live game
                nextSeekAt = System.nanoTime() + Math.max(300_000_000L, 2 * lastSeekNanos);
                continue;
            }
            advance(now);
            hud.update(millis);
            if(millis - lastStatus >= 500) writeStatus(false);
            checkIdleExit(millis);
            if((speed > 0 && runToTurn <= 0) || paused || state != State.playing) Thread.sleep(2);
        }
        writeStatus(true);
    }

    private void checkIdleExit(long millis){
        if(exitAtEnd && state == State.ended){
            quit = true;
            quitReason = "end of replay";
            return;
        }
        if(idleExitSeconds <= 0) return;
        int n = SpectatorNet.spectators().size;
        if(n > 0){
            everJoined = true;
            return;
        }
        long since = everJoined ? millis - lastLeaveMillis : millis - startMillis;
        long limit = (long)(idleExitSeconds * 1000) * (everJoined ? 1 : 6);
        if(since > limit){
            quit = true;
            quitReason = everJoined ? "last spectator left" : "no spectator joined";
        }
    }

    private void drainCommands(){
        String c;
        while((c = commands.poll()) != null){
            try{
                Jval j = Jval.read(c);
                String cmd = EpisodeLog.str(j, "cmd", "");
                switch(cmd){
                    case "speed" -> {
                        setSpeed(EpisodeLog.num(j, "value", 1), "operator");
                    }
                    case "pause" -> setPaused(j.has("value") ? j.get("value").asBool() : true, "operator");
                    case "live" -> requestLive("operator");
                    case "seek" -> requestSeekTick((long)EpisodeLog.num(j, "tick", 0), "operator");
                    case "seek_turn" -> requestSeekTurn((int)EpisodeLog.num(j, "turn", 0), "operator");
                    case "run_to" -> {
                        runToTurn = (int)EpisodeLog.num(j, "turn", 0);
                        paused = false;
                    }
                    case "dump" -> dumpBuildings(EpisodeLog.str(j, "file", "/dev/null"));
                    case "quit" -> {
                        quit = true;
                        quitReason = "quit command";
                    }
                    default -> Log.warn("unknown mirror command @", c);
                }
            }catch(Throwable t){
                Log.warn("bad mirror command @: @", c, t.getMessage());
            }
        }
    }

    /** Diagnostics (stdin {"cmd":"dump","file":F}): one line per building and per unit with every primitive field, for diffing two mirrors (see docs/spectating.md, keyframe drift). */
    void dumpBuildings(String file){
        try(PrintWriter w = new PrintWriter(new File(file), "UTF-8")){
            Seq<mindustry.gen.Building> bs = new Seq<>();
            for(var b : Groups.build) bs.add(b);
            bs.sort((a, b) -> Integer.compare(a.pos(), b.pos()));
            for(var b : bs){
                StringBuilder sb = new StringBuilder();
                sb.append(b.tileX()).append(',').append(b.tileY()).append(' ').append(b.block.name).append(" hp=").append(b.health);
                if(b.items != null) sb.append(" items=").append(b.items.toString());
                Class<?> c = b.getClass();
                while(c != null && c != Object.class){
                    for(var f : c.getDeclaredFields()){
                        if(java.lang.reflect.Modifier.isStatic(f.getModifiers())) continue;
                        Class<?> t = f.getType();
                        if(!(t == int.class || t == float.class || t == boolean.class || t == long.class || t == short.class || t == byte.class)) continue;
                        try{
                            f.setAccessible(true);
                            sb.append(' ').append(f.getName()).append('=').append(f.get(b));
                        }catch(Throwable ignored){}
                    }
                    c = c.getSuperclass();
                }
                w.println(sb);
            }
            for(var u : Groups.unit){
                StringBuilder sb = new StringBuilder();
                sb.append("U ").append(u.type.name).append(" id=").append(u.id).append(" team=").append(u.team.name);
                sb.append(" ctrl=").append(u.controller().getClass().getSimpleName());
                if(u.plans != null) for(var pl : u.plans) sb.append(" plan(").append(pl.x).append(',').append(pl.y).append(',').append(pl.block == null ? "-" : pl.block.name).append(',').append(pl.progress).append(',').append(pl.initialized).append(',').append(pl.stuck).append(')');
                Object[] objs = {u, u.controller()};
                for(Object o : objs){
                    for(Class<?> c = o.getClass(); c != null && c != Object.class; c = c.getSuperclass()){
                        for(var f : c.getDeclaredFields()){
                            if(java.lang.reflect.Modifier.isStatic(f.getModifiers())) continue;
                            Class<?> t = f.getType();
                            if(!(t == int.class || t == float.class || t == boolean.class || t == long.class || t == short.class || t == byte.class)) continue;
                            try{ f.setAccessible(true); sb.append(' ').append(f.getName()).append('=').append(f.get(o)); }catch(Throwable ignored){}
                        }
                    }
                }
                w.println(sb);
            }
        }catch(Exception e){
            Log.warn("dump failed: @", e);
        }
    }

    private void startStdinReader(){
        Thread t = new Thread(() -> {
            try(BufferedReader r = new BufferedReader(new InputStreamReader(System.in, StandardCharsets.UTF_8))){
                String line;
                while((line = r.readLine()) != null) if(!line.isBlank()) commands.add(line);
            }catch(IOException ignored){
            }
            commands.add("{\"cmd\":\"quit\"}"); // the parent (lobby) is gone
        }, "mirror-stdin");
        t.setDaemon(true);
        t.start();
    }

    // ------------------------------------------------------------------ shared playback controls

    public void setSpeed(double s, String who){
        speed = s;
        if(paused) paused = false;
        announce(who + " set the speed to " + speedLabel());
    }

    public void setPaused(boolean p, String who){
        paused = p;
        announce(who + (p ? " paused the replay" : " resumed the replay"));
    }

    public String speedLabel(){
        return speed <= 0 ? "max" : (speed == Math.rint(speed) ? (int)speed + "x" : speed + "x");
    }

    void announce(String text){
        Log.info("mirror: @", text);
        if(hud != null) hud.broadcast("[accent]" + text);
    }

    public void requestSeekTick(long tick, String who){
        SeekReq r = new SeekReq();
        r.tick = tick;
        r.who = who;
        pendingSeek = r;
    }

    public void requestSeekTurn(int turn, String who){
        SeekReq r = new SeekReq();
        r.turn = turn;
        r.who = who;
        pendingSeek = r;
    }

    /** Jump to the live edge: everything the live game has logged so far, replayed exactly (spec "jump to live"). */
    public void requestLive(String who){
        SeekReq r = new SeekReq();
        r.live = true;
        r.who = who;
        pendingSeek = r;
    }

    // ------------------------------------------------------------------ log feed

    void pollLog(){
        for(Jval j : log.actions.poll()){
            EpisodeLog.Row r = EpisodeLog.parseRow(j);
            rows.add(r);
            liveTick = r.tickAfter;
            liveTurn = r.turn;
        }
        for(Jval j : log.keyframes.poll()){
            EpisodeLog.Keyframe k = EpisodeLog.parseKeyframe(j);
            keyframes.put(k.turn, k);
            latestKeyframeTurn = Math.max(latestKeyframeTurn, k.turn);
        }
        Seq<Jval> tr = log.transcript.poll();
        for(Jval j : tr) timeline.add(j);
        hud.transcriptPoll(tr);
    }

    // ------------------------------------------------------------------ stepping

    private void advance(long now){
        double dt = (now - lastNanos) / 1e9;
        lastNanos = now;
        if(state == State.ended || state == State.error){
            idleFrame();
            return;
        }
        if(runToTurn > 0 && turnsDone >= runToTurn && checkTurn < 0){
            runToTurn = 0;
            paused = true;
        }
        if(paused){
            state = State.paused;
            budget = 0;
            idleFrame();
            return;
        }
        if(tryCheck() || (current == null && !loadNextRow())){
            budget = 0;
            if(state != State.waiting) state = State.waiting;
            idleFrame();
            return;
        }
        state = State.playing;
        long t0 = System.nanoTime();
        int ran = 0;
        double sp = runToTurn > 0 ? 0 : speed;
        if(sp > 0){
            budget = Math.min(budget + dt * 60.0 * sp, 60.0 * sp);
            int want = (int)budget;
            while(want > 0 && !quit && state == State.playing){
                int k = stepChunk(want);
                if(k <= 0) break;
                want -= k;
                budget -= k;
                ran += k;
                if(tryCheck() || (current == null && !loadNextRow())) break;
            }
        }else{
            // as fast as possible, in ~8 ms slices so the net keeps being served
            while(!quit && System.nanoTime() - t0 < 8_000_000L && state == State.playing){
                int k = stepChunk(64);
                if(k <= 0) break;
                ran += k;
                if(tryCheck() || (current == null && !loadNextRow())) break;
            }
        }
        if(ran == 0) idleFrame();
        ticksPlayed += ran;
        playNanos += System.nanoTime() - t0;
    }

    /** Frame without simulation: serve the network (posted packet handlers, snapshots) while paused or waiting for the live game. */
    private void idleFrame(){
        simPaused(true);
        engine.app.drainPosts();
        netServer.update();
    }

    /**
     * Mirrors the replay's pause into the engine's game state: the state snapshot then tells every client that the game is paused
     * (as a paused multiplayer game), so bullets, units and turrets freeze there instead of carrying on while the mirror waits.
     * Stepping and hash checks run with the state playing.
     */
    void simPaused(boolean p){
        var gs = mindustry.Vars.state;
        if(gs.isMenu()) return;
        if(p && gs.isPlaying()) gs.set(mindustry.core.GameState.State.paused);
        else if(!p && gs.isPaused()) gs.set(mindustry.core.GameState.State.playing);
    }

    /** Applies the next row's actions when one is available. Returns false when the log has nothing new. */
    private boolean loadNextRow(){
        if(nextRow >= rows.size){
            if(log.finished()){
                pollLog();
                if(nextRow >= rows.size && turnsDone > 0) state = State.ended;
                else if(nextRow < rows.size) return loadNextRow();
            }
            return false;
        }
        EpisodeLog.Row r = rows.get(nextRow++);
        if(r.turn <= turnsDone) return loadNextRow(); // already covered by a keyframe jump
        simPaused(false);
        if(r.applyTick != tick){
            Log.warn("mirror out of step: turn @ applies at tick @, mirror is at @", r.turn, r.applyTick, tick);
            resyncLog.add(Jx.obj("turn", r.turn, "reason", "tick_mismatch", "mirror_tick", tick, "live_tick", r.applyTick));
        }
        try{
            if(r.actions != null && r.actions.isArray() && r.actions.asArray().size > 0){
                Jval acts = Jval.newArray();
                for(Jval a : r.actions.asArray()){
                    Jval c = Jval.newObject();
                    for(var e : a.asObject()) if(!e.key.equals("id") && !e.key.equals("tool")) c.add(e.key, e.value);
                    acts.add(c);
                }
                rpc.call("apply_actions", Jx.obj("slot", r.slot, "actions", acts));
            }
        }catch(Throwable t){
            Log.warn("apply_actions failed on turn @: @", r.turn, t.getMessage());
        }
        remaining = 0;
        for(int s : r.steps) remaining += s;
        current = r;
        if(remaining <= 0) finishRow();
        return true;
    }

    /** Steps up to {@code want} ticks of the current row; returns the number run. */
    private int stepChunk(int want){
        if(current == null) return 0;
        int n = Math.min(want, remaining);
        if(n <= 0){
            finishRow();
            return 0;
        }
        Engine.StepResult res;
        simPaused(false);
        try{
            res = engine.step(n, noUntil);
        }catch(Throwable t){
            Log.err("mirror step failed", t);
            state = State.error;
            error = String.valueOf(t);
            return 0;
        }
        tick = res.tick;
        remaining -= n;
        if(res.reason.equals("game_over")) remaining = 0; // identical to the live game, which stopped there too
        if(remaining <= 0) finishRow();
        return (int)Math.max(res.ticks, 1);
    }

    private void finishRow(){
        turnsDone = current.turn;
        current = null;
        remaining = 0;
        if(turnsDone % KEYFRAME_EVERY_TURNS == 0){
            checkTurn = turnsDone;
            checkSince = Time.millis();
        }
    }

    /** Keyframe comparison after a row; true while still waiting for the live service to write the keyframe entry. */
    private boolean tryCheck(){
        if(checkTurn < 0) return false;
        EpisodeLog.Keyframe k = keyframes.get(checkTurn);
        if(k == null){
            pollLog();
            k = keyframes.get(checkTurn);
        }
        if(k == null && inSeek){
            engine.snapshot(); // the live game snapshotted here: keep the timeline identical even without a keyframe entry to compare to
            checkTurn = -1;
            return false;
        }
        if(k == null){
            if(log.finished() || Time.millis() - checkSince > KEYFRAME_WAIT_MS){
                checkTurn = -1; // no keyframe was written for this turn (e.g. the episode ended on it)
                return false;
            }
            return true;
        }
        checkTurn = -1;
        long t0 = System.nanoTime();
        simPaused(false);
        engine.snapshot(); // as the live service and `mdb replay` do before hashing
        String mine = engine.stateHash();
        boolean ok = mine.equals(k.hash);
        keyframesChecked++;
        if(ok) keyframesOk++;
        checks.add(Jx.obj("turn", k.turn, "tick", k.tick, "mirror_tick", tick, "live_hash", k.hash, "mirror_hash", mine, "ok", ok,
            "ms", (System.nanoTime() - t0) / 1_000_000.0));
        if(!ok){
            if(inSeek){
                exactTimeline = false;
                Log.warn("keyframe @ hash mismatch during a seek (mirror @, live @)", k.turn, mine, k.hash);
            }else{
                Log.warn("keyframe @ hash mismatch (mirror @, live @): reloading the live keyframe", k.turn, mine, k.hash);
                reloadFrom(k, "hash_mismatch");
            }
        }
        return false;
    }

    /** Replaces the world by a keyframe and positions the replay right after its turn. No network traffic. Returns whether the hash is exact. */
    private boolean loadKeyframeWorld(EpisodeLog.Keyframe k) throws Exception{
        byte[] save = runDir.child(k.file).readBytes();
        Fi ex = runDir.child(k.file.replace(".msav", ".extras.json"));
        Jval extras = ex.exists() ? EpisodeLog.readJson(ex) : null;
        for(Player p : SpectatorNet.spectators()) p.clearUnit();
        Jval params = Jx.obj("data", Base64.getEncoder().encodeToString(save));
        if(extras != null) params.add("extras", extras);
        rpc.call("restore", params);
        addAgents();
        spectators.reassign();
        tick = k.tick;
        turnsDone = k.turn;
        nextRow = firstRowAfter(k.turn);
        current = null;
        remaining = 0;
        checkTurn = -1;
        exactTimeline = false;
        // with the snapshot extras the restored world hashes exactly like the live keyframe (older runs without extras files do not)
        return extras != null && engine.stateHash().equals(k.hash);
    }

    /** Back to tick 0 exactly as {@code mdb replay} starts. */
    private void loadStart() throws Exception{
        for(Player p : SpectatorNet.spectators()) p.clearUnit();
        loadInitial();
        addAgents();
        spectators.reassign();
        turnsDone = 0;
        nextRow = 0;
        current = null;
        remaining = 0;
        checkTurn = -1;
        exactTimeline = true;
    }

    int firstRowAfter(int turn){
        int lo = 0, hi = rows.size;
        while(lo < hi){
            int mid = (lo + hi) >>> 1;
            if(rows.get(mid).turn <= turn) lo = mid + 1;
            else hi = mid;
        }
        return lo;
    }

    /** Sends the current world to the given spectators (same flow as {@code ServerControl.reload}: begin, then a world stream each). */
    private void sendWorld(Seq<Player> specs){
        Call.worldDataBegin();
        for(Player p : specs){
            if(p.con == null || !p.con.isConnected()) continue;
            p.reset();
            p.team(SpectatorNet.TEAM);
            netServer.sendWorldAndAssets(p);
        }
    }

    /** Replaces the world by a live keyframe, re-adds the agents and re-sends the world to every spectator (hash mismatch recovery). */
    void reloadFrom(EpisodeLog.Keyframe k, String why){
        long t0 = System.nanoTime();
        try{
            Seq<Player> specs = SpectatorNet.spectators();
            Call.worldDataBegin();
            boolean exact = loadKeyframeWorld(k);
            sendWorld(specs);
            resyncs++;
            resyncLog.add(Jx.obj("turn", k.turn, "tick", k.tick, "reason", why, "ms", (System.nanoTime() - t0) / 1_000_000.0,
                "extras", runDir.child(k.file.replace(".msav", ".extras.json")).exists(), "hash_exact", exact));
            Log.info("reloaded keyframe @ (tick @) in @ ms (exact @)", k.turn, k.tick, (System.nanoTime() - t0) / 1_000_000, exact);
        }catch(Throwable t){
            Log.err("keyframe reload failed", t);
            state = State.error;
            error = "keyframe reload failed: " + t;
        }
    }

    // ------------------------------------------------------------------ seeking

    /** Latest keyframe at or before {@code target}, or null. */
    EpisodeLog.Keyframe keyframeBefore(long target){
        EpisodeLog.Keyframe best = null;
        for(var e : keyframes) if(e.value.tick <= target && (best == null || e.value.tick > best.tick)) best = e.value;
        return best;
    }

    long tickOfTurn(int turn){
        if(turn <= 0) return 0;
        for(int i = firstRowAfter(turn - 1); i < rows.size; i++){
            if(rows.get(i).turn == turn) return rows.get(i).tickAfter;
            if(rows.get(i).turn > turn) break;
        }
        return turn > liveTurn ? liveTick : tick;
    }

    /**
     * Moves the replay to {@code req}'s target, for everybody. The world is replaced and fast-forwarded with the network muted, then
     * sent to every spectator once. Three ways to get there, cheapest exact one within {@link #seekBudget} wins:
     * continue forward from here, replay from tick 0 (both bit-exact: the same stepping as the live game), or load the nearest
     * keyframe at or before the target and fast-forward from it (approximate: the save omits transient state, so this branch may
     * drift from the live game; the next keyframe check re-syncs it).
     */
    void doSeek(SeekReq req){
        pollLog();
        long target = req.live ? liveTick : req.turn >= 0 ? tickOfTurn(req.turn) : req.tick;
        target = Math.max(0, Math.min(target, liveTick));
        if(target == tick){
            announce(req.who + ": already at " + (req.live ? "the live edge" : "tick " + tick));
            hud.menus.flushReopen();
            return;
        }
        long startTick = tick;
        int startTurn = turnsDone;
        long t0 = System.nanoTime();
        EpisodeLog.Keyframe k = keyframeBefore(target);
        double rate = Math.max(ffRate, 1000);
        // candidates: {cost seconds, exact}
        double costContinue = target >= tick ? (target - tick) / rate : Double.MAX_VALUE;
        double costZero = target / rate;
        double costKey = k != null && !(target >= tick && k.tick <= tick) ? (target - k.tick) / rate + 0.15 : Double.MAX_VALUE;
        String method;
        double costExactContinue = exactTimeline ? costContinue : Double.MAX_VALUE;
        double exactBest = Math.min(costExactContinue, costZero);
        if(exactBest <= seekBudget){
            method = costExactContinue <= costZero ? "continue" : "replay0";
        }else{
            double any = Math.min(costKey, Math.min(costContinue, costZero));
            method = any == costKey ? "keyframe" : any == costContinue ? "continue" : "replay0";
        }
        Seq<Player> specs = SpectatorNet.spectators();
        simPaused(false);
        int checks0 = keyframesChecked, ok0 = keyframesOk;
        boolean landedExact = true;
        inSeek = true;
        SpectateNetProvider.muted = true;
        String err = null;
        long ffTicks = 0;
        Boolean kfExact = null;
        try{
            switch(method){
                case "replay0" -> loadStart();
                case "keyframe" -> kfExact = loadKeyframeWorld(k);
                default -> {}
            }
            long from = tick;
            long lastKeep = 0, ffStart = System.nanoTime();
            while(!quit && tick < target){
                if(current == null && !loadNextRow()) break;
                int n = (int)Math.min(Math.min(remaining, target - tick), 600);
                if(n <= 0){
                    if(remaining <= 0) finishRow();
                    continue;
                }
                stepChunk(n);
                if(state == State.error) break;
                if(checkTurn >= 0) tryCheck();
                long now = Time.millis();
                if(now - lastKeep > 1000){
                    lastKeep = now;
                    seekProgress(specs, req, from, target);
                }
            }
            if(checkTurn >= 0) tryCheck();
            ffTicks = tick - from;
            double secs = (System.nanoTime() - ffStart) / 1e9;
            if(ffTicks > 3000 && secs > 0.02) ffRate = 0.5 * ffRate + 0.5 * (ffTicks / secs);
            landedExact = exactTimeline;
        }catch(Throwable t){
            Log.err("seek failed", t);
            state = State.error;
            error = "seek failed: " + t;
            err = String.valueOf(t);
        }finally{
            SpectateNetProvider.muted = false;
            inSeek = false;
        }
        if(state == State.error) return;
        state = paused ? State.paused : State.waiting;
        runToTurn = 0;
        budget = 0;
        lastNanos = System.nanoTime();
        announce(req.who + " went to " + describe() + (landedExact ? "" : " [approximate: keyframe branch]"));
        sendWorld(specs);
        lastSeekNanos = System.nanoTime() - t0;
        double ms = lastSeekNanos / 1e6;
        StateHash.Result hr = StateHash.compute();
        String hash = hr.total;
        Jval hparts = Jval.newObject();
        for(var e : hr.parts) hparts.put(e.key, e.value.length() > 12 ? e.value.substring(0, 12) : e.value);
        seekLog.add(Jx.obj("target_tick", target, "method", method, "from_tick", startTick, "from_turn", startTurn, "landed_tick", tick,
            "landed_turn", turnsDone, "ff_ticks", ffTicks, "ms", ms, "exact", landedExact, "hash", hash,
            "keyframes_checked", keyframesChecked - checks0, "keyframes_ok", keyframesOk - ok0, "who", req.who, "error", err,
            "keyframe_turn", k != null && method.equals("keyframe") ? (Object)k.turn : null, "keyframe_hash_exact", kfExact, "parts", hparts));
        if(seekLog.size > 60) seekLog.remove(0);
        Log.info("seek to tick @ via @: landed at tick @ turn @ in @ ms (exact @)", target, method, tick, turnsDone, (long)ms, landedExact);
        writeStatus(true);
    }

    String describe(){
        return "turn " + turnsDone + ", tick " + tick;
    }

    private void seekProgress(Seq<Player> specs, SeekReq req, long from, long target){
        int pct = target > from ? (int)(100 * (tick - from) / (target - from)) : 100;
        String text = "[accent]Seeking to tick " + target + " ... " + pct + "%[]";
        for(Player p : specs){
            if(p.con == null || !p.con.isConnected()) continue;
            Call.setHudText(p.con, text);
            Call.entitySnapshot(p.con, (short)0, new byte[0]); // keeps the client's "no entity snapshots for 20 s" timeout away
        }
    }

    // ------------------------------------------------------------------ spectators

    void spectatorJoined(Player p){
        everJoined = true;
        hud.welcome(p);
    }

    void recordJoin(Player p){
        if(!SpectatorNet.isSpectator(p)) return;
        Jval parts = Jval.newObject();
        StateHash.Result h = StateHash.compute();
        for(var e : h.parts) parts.put(e.key, e.value);
        joins.add(Jx.obj("name", p.plainName(), "tick", (long)mindustry.Vars.state.tick, "hash", h.total, "parts", parts, "id", p.id));
        writeStatus(true);
    }

    // ------------------------------------------------------------------ status file

    void writeStatus(boolean force){
        lastStatus = Time.millis();
        if(statusFile == null) return;
        Jval s = Jx.obj("episode", log.id(), "scenario", log.scenarioId(), "agent", log.agent(), "state", state.name(),
            "speed", speedLabel(), "paused", paused, "port", port, "pid", ProcessHandle.current().pid(),
            "tick", tick, "turn", turnsDone, "live_tick", liveTick, "live_turn", liveTurn,
            "lag_ticks", Math.max(0, liveTick - tick), "log_finished", log.finished(),
            "spectators", SpectatorNet.spectators().size, "ever_joined", everJoined,
            "resyncs", resyncs, "keyframes_checked", keyframesChecked, "keyframes_ok", keyframesOk, "initial_hash_ok", initialOk,
            "rejected_actions", SpectatorNet.rejectedActions.get(), "last_rejected", SpectatorNet.lastRejected,
            "ticks_played", ticksPlayed, "play_seconds", playNanos / 1e9,
            "ticks_per_second", playNanos > 0 ? ticksPlayed / (playNanos / 1e9) : 0,
            "error", error);
        s.add("checks", Jx.arr(checks));
        s.add("joins", Jx.arr(joins));
        s.add("resync_log", Jx.arr(resyncLog));
        s.add("seeks", Jx.arr(seekLog));
        if(state != State.loading) s.add("groups", mdb.worker.spectate.client.SpectateClient.groupCounts());
        s.put("exact_timeline", exactTimeline);
        s.put("ff_ticks_per_second", ffRate);
        s.put("timeline_events", timeline.events.size);
        s.put("max_wave", timeline.maxWave);
        if(force && state != State.loading){
            try{
                StateHash.Result h = StateHash.compute();
                s.put("state_hash", h.total);
            }catch(Throwable ignored){}
        }
        try{
            File out = new File(statusFile);
            File tmp = new File(statusFile + ".tmp");
            try(Writer w = new OutputStreamWriter(new FileOutputStream(tmp), StandardCharsets.UTF_8)){
                w.write(s.toString(Jval.Jformat.plain));
            }
            if(!tmp.renameTo(out)){
                out.delete();
                tmp.renameTo(out);
            }
        }catch(IOException e){
            Log.warn("could not write status file: @", e.getMessage());
        }
    }
}
