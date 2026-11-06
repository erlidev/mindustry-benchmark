package mdb.worker.spectate;

import arc.files.*;
import arc.struct.*;
import arc.util.*;
import arc.util.serialization.*;
import mdb.worker.*;
import mindustry.gen.*;
import mindustry.net.*;
import mindustry.ui.*;

import java.io.*;
import java.net.*;
import java.nio.charset.*;
import java.util.*;
import java.util.concurrent.*;

import static mindustry.Vars.*;

/**
 * The lobby server (spec "Live spectating", "Joining"): the one address spectators use. It answers LAN discovery, so it shows up
 * in the official client's Join list, and puts a server-driven menu in front of every spectator that lists the running and
 * finished episodes. Picking one starts that episode's mirror (a separate JVM, once per episode, stopping itself when the last
 * spectator leaves) and redirects the client there with {@code Call.connect(ip, port)} ({@code core/NetClient.java:393-394}).
 */
public class Lobby{
    /** A running mirror process. */
    static class Proc{
        String episode;
        int port;
        Process process;
        Writer stdin;
        volatile boolean ready, dead;
        volatile String failure;
        long started = Time.millis();
    }

    /** What the menu shows for one episode. */
    static class Entry{
        String id, scenario, agent, status;
        int wave;
        long tick;
        double created;
        boolean running;

        String label(){
            String s = MirrorHud.esc(scenario, 28) + " | " + MirrorHud.esc(agent, 22);
            if(wave > 0) s += " | wave " + wave;
            return s + " | " + status;
        }
    }

    final Fi runsDir, dataDir;
    final int port;
    final String publicHost;
    final int mirrorPortBase;
    final String mirrorXmx;
    final double mirrorSpeed, idleExitSeconds;
    final String serverName;
    final PrintStream events;

    Engine engine;
    Rpc rpc;
    final SpectatorNet spectators = new SpectatorNet();
    final Map<String, Proc> procs = new ConcurrentHashMap<>();
    final ObjectMap<Integer, Seq<String>> offered = new ObjectMap<>();
    final Seq<Object[]> pending = new Seq<>(); // {Player, episodeId, startMillis}
    int menuId;
    volatile boolean quit;

    public Lobby(Fi runsDir, Fi dataDir, int port, String publicHost, int mirrorPortBase, String mirrorXmx, double mirrorSpeed,
                 double idleExitSeconds, String serverName, PrintStream events){
        this.runsDir = runsDir;
        this.dataDir = dataDir;
        this.port = port;
        this.publicHost = publicHost;
        this.mirrorPortBase = mirrorPortBase;
        this.mirrorXmx = mirrorXmx;
        this.mirrorSpeed = mirrorSpeed;
        this.idleExitSeconds = idleExitSeconds;
        this.serverName = serverName;
        this.events = events;
    }

    public int run(){
        try{
            Engine.netProvider = ArcNetProvider::new;
            engine = new Engine(dataDir.child("lobby-data"));
            engine.boot();
            rpc = new Rpc(new PrintStream(OutputStream.nullOutputStream()));
            CoreMethods.register(rpc, engine);
            GameplayMethods.register(rpc, engine);

            // A tiny sandbox world to park spectators in (they are on a core-less team, so nothing spawns for them).
            rpc.call("load", Jx.obj("map", "groundZero", "mode", "sandbox", "seed", 0,
                "rules", Jx.obj("waves", false, "waveTimer", false, "fog", false)));
            state.map.tags.put("name", "Benchmark spectator lobby");
            state.map.tags.put("description", "Pick an episode to watch.");
            mindustry.net.Administration.Config.serverName.set(serverName);
            mindustry.net.Administration.Config.desc.set("Live and finished benchmark episodes (spectate only)");
            arc.Core.settings.put("port", port);
            net.host(port);
            spectators.onJoin = this::joined;
            spectators.install();
            registerMenu();
            Runtime.getRuntime().addShutdownHook(new Thread(() -> { for(Proc p : procs.values()) stop(p); }));
            Log.info("lobby listening on port @ (runs: @)", port, runsDir.path());
            event(Jx.obj("event", "ready", "port", port, "pid", ProcessHandle.current().pid()));
            loop();
        }catch(Throwable t){
            Log.err("lobby failed", t);
            event(Jx.obj("event", "error", "message", String.valueOf(t)));
            return 3;
        }finally{
            for(Proc p : procs.values()) stop(p);
            try{ if(engine != null) engine.shutdown(); }catch(Throwable ignored){}
        }
        return 0;
    }

    void event(Jval o){
        if(events == null) return;
        synchronized(events){
            events.println(o.toString(Jval.Jformat.plain));
            events.flush();
        }
    }

    private void loop() throws Exception{
        long lastReap = 0;
        while(!quit){
            engine.app.drainPosts();
            netServer.update();
            long now = Time.millis();
            if(now - lastReap > 500){
                lastReap = now;
                reap();
            }
            servePending(now);
            Thread.sleep(8);
        }
    }

    // ------------------------------------------------------------------ menu

    void registerMenu(){
        menuId = Menus.registerMenu(this::chose);
        netServer.clientCommands.<Player>register("episodes", "Show the episode list.", (a, p) -> showMenu(p));
    }

    void joined(Player p){
        Call.infoToast(p.con, "[accent]Benchmark spectator lobby\n[lightgray]Pick an episode. /episodes reopens the list.", 6f);
        showMenu(p);
    }

    void showMenu(Player p){
        if(p.con == null) return;
        Seq<Entry> list = listEpisodes(10);
        Seq<String> ids = new Seq<>();
        Seq<String[]> rows = new Seq<>();
        for(Entry e : list){
            ids.add(e.id);
            rows.add(new String[]{(e.running ? "[green]> [] " : "") + e.label()});
        }
        rows.add(new String[]{"Refresh"});
        offered.put(p.id, ids);
        String msg = list.isEmpty()
            ? "No episodes found under the runs directory yet.\nStart one with `mdb serve` / `mdb baseline` and press Refresh."
            : "[lightgray]Newest first. Running episodes are marked. Picking one starts its mirror and moves you there.[]";
        Call.menu(p.con, menuId, "Episodes", msg, rows.toArray(String[].class));
    }

    void chose(Player p, int option){
        Seq<String> ids = offered.get(p.id);
        if(ids == null || option < 0) return;
        if(option >= ids.size){
            showMenu(p);
            return;
        }
        String id = ids.get(option);
        try{
            Proc proc = ensureMirror(id);
            pending.add(new Object[]{p, id, Time.millis()});
            p.sendMessage("[accent]Starting the replay of " + MirrorHud.esc(id, 60) + "...");
            if(proc.ready) servePending(Time.millis());
        }catch(Throwable t){
            Log.err("could not start a mirror for @", id, t);
            p.sendMessage("[scarlet]Could not start the mirror: " + MirrorHud.esc(String.valueOf(t.getMessage()), 120));
        }
    }

    /** Redirects spectators whose mirror is ready; reports mirrors that died while starting. */
    void servePending(long now){
        for(int i = pending.size - 1; i >= 0; i--){
            Object[] r = pending.get(i);
            Player p = (Player)r[0];
            String id = (String)r[1];
            Proc proc = procs.get(id);
            if(p.con == null || !p.con.isConnected()){
                pending.remove(i);
            }else if(proc == null || proc.dead){
                pending.remove(i);
                p.sendMessage("[scarlet]The mirror for " + MirrorHud.esc(id, 60) + " stopped: " + MirrorHud.esc(proc != null && proc.failure != null ? proc.failure : "unknown reason", 120));
            }else if(proc.ready){
                pending.remove(i);
                String host = hostFor(p);
                Log.info("redirecting @ to @:@ (@)", p.plainName(), host, proc.port, id);
                event(Jx.obj("event", "redirect", "episode", id, "host", host, "port", proc.port));
                Call.connect(p.con, host, proc.port);
            }else if(now - (long)r[2] > 90_000){
                pending.remove(i);
                p.sendMessage("[scarlet]The mirror took too long to start.");
            }
        }
    }

    String hostFor(Player p){
        String addr = p.con == null ? "" : p.con.address;
        try{
            if(addr != null && !addr.isEmpty() && InetAddress.getByName(addr).isLoopbackAddress()) return "127.0.0.1";
        }catch(Exception ignored){}
        return publicHost;
    }

    // ------------------------------------------------------------------ episodes

    Seq<Entry> listEpisodes(int max){
        Seq<Entry> out = new Seq<>();
        Fi[] dirs = runsDir.list();
        if(dirs == null) return out;
        for(Fi d : dirs){
            if(!d.isDirectory() || d.name().startsWith(".") || !d.child("episode.json").exists()) continue;
            Jval ep = EpisodeLog.readJson(d.child("episode.json"));
            if(ep == null) continue;
            Entry e = new Entry();
            e.id = d.name();
            e.scenario = EpisodeLog.str(ep.get("scenario"), "id", "?");
            e.agent = EpisodeLog.str(ep, "model", EpisodeLog.str(ep, "bot", EpisodeLog.str(ep, "harness", "unknown")));
            e.created = EpisodeLog.num(ep, "created_at", d.lastModified() / 1000.0);
            Jval metrics = EpisodeLog.readJson(d.child("metrics.json"));
            if(metrics != null){
                Jval outcome = metrics.get("outcome");
                e.wave = (int)EpisodeLog.num(outcome, "wave", 0);
                e.tick = (long)EpisodeLog.num(outcome, "tick", 0);
                String why = EpisodeLog.str(metrics, "finish_reason", "finished");
                boolean won = outcome != null && outcome.isObject() && outcome.has("won") && outcome.get("won").isBoolean() && outcome.get("won").asBool();
                e.status = "finished (" + (won ? "won" : why) + ")";
            }else{
                Fi actions = d.child("actions.jsonl");
                long idleMs = Time.millis() - Math.max(actions.exists() ? actions.lastModified() : 0, d.child("episode.json").lastModified());
                e.running = idleMs < 15 * 60_000L;
                e.status = e.running ? "running" : "stalled";
                e.wave = liveWave(d);
            }
            out.add(e);
        }
        out.sort((a, b) -> Double.compare(b.created, a.created));
        if(out.size > max) out.truncate(max);
        return out;
    }

    /** Wave from the last transcript lines (the {@code wait} result carries the status digest). */
    static int liveWave(Fi dir){
        Fi f = dir.child("transcript.jsonl");
        if(!f.exists()) return 0;
        try(RandomAccessFile raf = new RandomAccessFile(f.file(), "r")){
            long len = raf.length();
            int n = (int)Math.min(len, 96 * 1024);
            byte[] buf = new byte[n];
            raf.seek(len - n);
            raf.readFully(buf);
            String[] lines = new String(buf, StandardCharsets.UTF_8).split("\n");
            for(int i = lines.length - 1; i >= 0; i--){
                if(!lines[i].contains("\"wave\"")) continue;
                try{
                    Jval j = Jval.read(lines[i]);
                    Jval r = j.get("result");
                    if(r != null && r.isObject() && r.has("wave")) return r.get("wave").asInt();
                }catch(Throwable ignored){}
            }
        }catch(IOException ignored){}
        return 0;
    }

    // ------------------------------------------------------------------ mirrors

    Proc ensureMirror(String episode) throws IOException{
        Proc existing = procs.get(episode);
        if(existing != null && !existing.dead) return existing;
        Fi run = runsDir.child(episode);
        if(!run.child("episode.json").exists()) throw new IOException("no such episode");
        Proc p = new Proc();
        p.episode = episode;
        p.port = freePort();
        Fi base = dataDir.child("mirrors").child(episode);
        base.mkdirs();
        String java = new File(System.getProperty("java.home"), "bin/java").getPath();
        List<String> cmd = new ArrayList<>(List.of(java, "-XX:+UseSerialGC", "-Xmx" + mirrorXmx, "-Xss4m", "-cp", System.getProperty("java.class.path"),
            "mdb.worker.spectate.SpectateMain", "mirror", "--run-dir", run.absolutePath(), "--data-dir", base.child("data").absolutePath(),
            "--port", String.valueOf(p.port), "--speed", String.valueOf(mirrorSpeed), "--idle-exit", String.valueOf(idleExitSeconds),
            "--status-file", base.child("status.json").absolutePath(), "--watch-stdin", "--lobby", publicHost + ":" + port));
        ProcessBuilder pb = new ProcessBuilder(cmd);
        pb.redirectError(ProcessBuilder.Redirect.appendTo(base.child("mirror.log").file()));
        Log.info("starting mirror for @ on port @", episode, p.port);
        p.process = pb.start();
        p.stdin = new OutputStreamWriter(p.process.getOutputStream(), StandardCharsets.UTF_8);
        procs.put(episode, p);
        Thread t = new Thread(() -> {
            try(BufferedReader r = new BufferedReader(new InputStreamReader(p.process.getInputStream(), StandardCharsets.UTF_8))){
                String line;
                while((line = r.readLine()) != null){
                    try{
                        Jval j = Jval.read(line);
                        String ev = EpisodeLog.str(j, "event", "");
                        if(ev.equals("ready")) p.ready = true;
                        else if(ev.equals("error")) p.failure = EpisodeLog.str(j, "message", "error");
                    }catch(Throwable ignored){}
                }
            }catch(IOException ignored){
            }
            p.dead = true;
            Log.info("mirror for @ exited", episode);
        }, "mirror-out-" + episode);
        t.setDaemon(true);
        t.start();
        return p;
    }

    void reap(){
        for(Proc p : procs.values()){
            if(p.dead || !p.process.isAlive()){
                p.dead = true;
                procs.remove(p.episode, p);
            }
        }
    }

    void stop(Proc p){
        try{
            p.stdin.write("{\"cmd\":\"quit\"}\n");
            p.stdin.flush();
        }catch(Throwable ignored){}
        try{
            if(!p.process.waitFor(3, TimeUnit.SECONDS)) p.process.destroyForcibly();
        }catch(InterruptedException e){
            p.process.destroyForcibly();
        }
    }

    @SuppressWarnings("try")
    int freePort(){
        for(int candidate = mirrorPortBase; candidate < mirrorPortBase + 200; candidate++){
            boolean used = false;
            for(Proc p : procs.values()) if(!p.dead && p.port == candidate) used = true;
            if(used) continue;
            try(ServerSocket s = new ServerSocket(candidate); DatagramSocket u = new DatagramSocket(candidate)){
                return candidate;
            }catch(IOException ignored){}
        }
        throw new IllegalStateException("no free port for a mirror in " + mirrorPortBase + ".." + (mirrorPortBase + 199));
    }

    /** Best guess of an address other machines on the LAN reach this host at (site-local IPv4, else loopback). */
    public static String detectHost(){
        try{
            for(NetworkInterface ni : Collections.list(NetworkInterface.getNetworkInterfaces())){
                if(!ni.isUp() || ni.isLoopback() || ni.isVirtual()) continue;
                for(InetAddress a : Collections.list(ni.getInetAddresses())){
                    if(a instanceof Inet4Address && a.isSiteLocalAddress()) return a.getHostAddress();
                }
            }
        }catch(Exception ignored){}
        return "127.0.0.1";
    }
}
