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
    boolean initialOk;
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
            Engine.netProvider = ArcNetProvider::new;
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
        initialOk = want == null || want.equals(h0);
        if(!initialOk) Log.warn("mirror initial state hash @ differs from the live episode's @", h0, want);
        // PlayerManager.prepareServer turned off entity/block snapshots for in-process players; real spectators need them.
        mindustry.net.Administration.Config.snapshotInterval.set(mindustry.net.Administration.Config.snapshotInterval.defaultValue);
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
                    case "live" -> jumpToLive("operator");
                    case "run_to" -> {
                        runToTurn = (int)EpisodeLog.num(j, "turn", 0);
                        paused = false;
                    }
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

    /** Loads the newest live keyframe (spec: "jump to live"). */
    public void jumpToLive(String who){
        pollLog();
        EpisodeLog.Keyframe k = latestKeyframeTurn >= 0 ? keyframes.get(latestKeyframeTurn) : null;
        if(k == null || k.turn <= turnsDone){
            announce(who + " asked for live: already at the latest keyframe");
            return;
        }
        announce(who + " jumped to live (turn " + k.turn + ")");
        reloadFrom(k, "live");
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
        hud.transcriptPoll(log.transcript.poll());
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
        engine.app.drainPosts();
        netServer.update();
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
        if(k == null){
            if(log.finished() || Time.millis() - checkSince > KEYFRAME_WAIT_MS){
                checkTurn = -1; // no keyframe was written for this turn (e.g. the episode ended on it)
                return false;
            }
            return true;
        }
        checkTurn = -1;
        long t0 = System.nanoTime();
        engine.snapshot(); // as the live service and `mdb replay` do before hashing
        String mine = engine.stateHash();
        boolean ok = mine.equals(k.hash);
        keyframesChecked++;
        if(ok) keyframesOk++;
        checks.add(Jx.obj("turn", k.turn, "tick", k.tick, "mirror_tick", tick, "live_hash", k.hash, "mirror_hash", mine, "ok", ok,
            "ms", (System.nanoTime() - t0) / 1_000_000.0));
        if(!ok){
            Log.warn("keyframe @ hash mismatch (mirror @, live @): reloading the live keyframe", k.turn, mine, k.hash);
            reloadFrom(k, "hash_mismatch");
        }
        return false;
    }

    /** Replaces the world by a live keyframe, re-adds the agents and re-sends the world to every spectator. */
    void reloadFrom(EpisodeLog.Keyframe k, String why){
        long t0 = System.nanoTime();
        try{
            Fi f = runDir.child(k.file);
            byte[] save = f.readBytes();
            Fi ex = runDir.child(k.file.replace(".msav", ".extras.json"));
            Jval extras = ex.exists() ? EpisodeLog.readJson(ex) : null;

            Seq<Player> specs = SpectatorNet.spectators();
            for(Player p : specs) p.clearUnit();
            Call.worldDataBegin();
            Jval params = Jx.obj("data", Base64.getEncoder().encodeToString(save));
            if(extras != null) params.add("extras", extras);
            rpc.call("restore", params);
            addAgents();
            spectators.reassign();
            for(Player p : specs){
                if(p.con == null) continue;
                p.reset();
                p.team(SpectatorNet.TEAM);
                netServer.sendWorldAndAssets(p);
            }
            tick = k.tick;
            turnsDone = k.turn;
            current = null;
            remaining = 0;
            checkTurn = -1;
            resyncs++;
            // with the snapshot extras the restored world hashes exactly like the live keyframe (older runs without extras files do not)
            boolean exact = extras != null && engine.stateHash().equals(k.hash);
            resyncLog.add(Jx.obj("turn", k.turn, "tick", k.tick, "reason", why, "ms", (System.nanoTime() - t0) / 1_000_000.0,
                "extras", extras != null, "hash_exact", exact));
            Log.info("reloaded keyframe @ (tick @) in @ ms (extras @, exact @)", k.turn, k.tick, (System.nanoTime() - t0) / 1_000_000, extras != null, exact);
        }catch(Throwable t){
            Log.err("keyframe reload failed", t);
            state = State.error;
            error = "keyframe reload failed: " + t;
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
