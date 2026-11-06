package mdb.worker.spectate.client;

import arc.*;
import arc.struct.*;
import arc.util.*;
import arc.util.serialization.*;
import mdb.worker.*;
import mindustry.core.*;
import mindustry.game.*;
import mindustry.gen.*;
import mindustry.net.*;
import mindustry.net.Net.*;
import mindustry.net.Packets.*;
import mindustry.ui.*;
import mindustry.ui.fragments.*;
import mindustry.ui.dialogs.*;

import java.io.*;
import java.lang.reflect.*;
import java.nio.charset.*;
import java.util.*;

import static mindustry.Vars.*;

/**
 * Headless test client for the spectating servers. It is a real v160.7 client as far as the network is concerned: the engine's own
 * {@link NetClient} and {@link ArcNetProvider} connect, send the {@code ConnectPacket} (build 160, type official), receive and load
 * the world stream, confirm the connection and handle the entity snapshots. Only the UI is replaced: {@link Vars#ui} is a shell of
 * stub fragments (see {@link StubUi}) and the server-driven UI packets (menus, HUD text, labels, camera, redirects) are recorded
 * instead of drawn. The scripted steps follow what a person does: look at the Join list, open the lobby menu, pick an episode, get
 * redirected, wait for the world, and press controls.
 *
 * <pre>
 *   --host H --port P            server to join (default 127.0.0.1:6567)
 *   --discover                   run LAN discovery first and report the hosts found
 *   --menu-pick TEXT             in the first menu titled "Episodes", press the first button containing TEXT
 *   --controls-pick N            in the menu titled "Replay controls", press option N
 *   --hash-after-load            record the state-hash sections of every world received
 *   --worlds N                   number of worlds to wait for (default 1, or 2 with --menu-pick)
 *   --steps S                    after the last world arrived, run "a|b|c": say:TEXT (chat line), wait:N (until N worlds were received),
 *                                report (record entity counts), sleep:SECONDS, menu:TITLE:OPTION (press an option of the next menu with that title), hud:TEXT (wait for a HUD containing TEXT)
 *   --spam                       after joining a mirror, send actions a spectator must not be able to send
 *   --stay S                     seconds to stay on the final server after the scripted steps (default 3)
 *   --timeout S                  overall limit (default 120)
 * </pre>
 * Prints one JSON object (the observations) on stdout when done; exit code 0 unless the script could not complete.
 */
public class SpectateClient{
    static final String[] SKIP_HASH_PARTS = {"globals"};

    // recorded observations
    static final Jval out = Jval.newObject();
    static final Jval worlds = Jval.newArray(), menus = Jval.newArray(), redirects = Jval.newArray(), huds = Jval.newArray(), notes = Jval.newArray();
    static int labels, cameraPackets, snapshots;
    static float camX, camY;
    static volatile boolean worldLoaded, awaitWorld;
    static int worldCount;
    static String hostNow;
    static int portNow;

    static String pick, hashAfterLoad, steps;
    static long lastPump;
    static volatile boolean everConnected, disconnected, expectedDisconnect;
    static String disconnectNote = "";
    static final java.util.List<Jval> menuQueue = new java.util.ArrayList<>();
    static int controlsPick = Integer.MIN_VALUE;
    static boolean spam, doHash;
    static int pickedLobby, pickedControls, wantWorlds;

    public static void main(String[] args) throws Exception{
        PrintStream stdout = new PrintStream(new FileOutputStream(FileDescriptor.out), false, StandardCharsets.UTF_8);
        System.setOut(System.err);
        Log.useColors = false;
        if(Boolean.getBoolean("mdb.spectate.debug")) Log.level = Log.LogLevel.debug;
        Log.logger = (lvl, text) -> System.err.println("[client " + lvl.name().toUpperCase() + "] " + Log.removeColors(text));

        String host = "127.0.0.1";
        int port = 6567;
        boolean discover = false;
        double stay = 3, timeout = 120;
        for(int i = 0; i < args.length; i++){
            switch(args[i]){
                case "--host" -> host = args[++i];
                case "--port" -> port = Integer.parseInt(args[++i]);
                case "--discover" -> discover = true;
                case "--menu-pick" -> pick = args[++i];
                case "--controls-pick" -> controlsPick = Integer.parseInt(args[++i]);
                case "--hash-after-load" -> doHash = true;
                case "--spam" -> spam = true;
                case "--steps" -> steps = args[++i];
                case "--worlds" -> wantWorlds = Integer.parseInt(args[++i]);
                case "--stay" -> stay = Double.parseDouble(args[++i]);
                case "--timeout" -> timeout = Double.parseDouble(args[++i]);
                default -> throw new IllegalArgumentException("unknown argument " + args[i]);
            }
        }

        Engine.netProvider = ArcNetProvider::new;
        Engine engine = new Engine(new arc.files.Fi(java.nio.file.Files.createTempDirectory("mdb-client").toFile()));
        engine.boot();
        player = Player.create();
        player.name = "mdb-test-client";
        player.color.set(0x44aaffff);
        Core.settings.put("name", "mdb-test-client"); // NetClient restores the name from settings on every disconnect
        Core.settings.put("color-0", 0x44aaffff);
        installStubUi();
        netClient = new NetClient();
        hookPackets();
        hookWorldStream();

        long deadline = System.currentTimeMillis() + (long)(timeout * 1000);
        boolean ok = true;
        try{
            if(discover) discover(engine, port);
            hostNow = host;
            portNow = port;
            connect(host, port);
            // the script: wait for the first world, act on the menus, follow redirects, wait for the final world
            ok = script(engine, deadline, stay);
        }catch(Throwable t){
            Log.err("client script failed", t);
            out.put("error", String.valueOf(t));
            ok = false;
        }
        out.add("worlds", worlds);
        out.add("menus", menus);
        out.add("redirects", redirects);
        out.add("hud", huds);
        out.put("labels", labels);
        out.put("camera_packets", cameraPackets);
        out.put("camera_x", camX);
        out.put("camera_y", camY);
        out.put("entity_snapshots", snapshots);
        out.add("notes", notes);
        out.add("reports", reports);
        out.put("ok", ok);
        out.put("connected_at_end", net.active() && !disconnected);
        out.put("disconnected", disconnected);
        out.put("last_hud", lastHud);
        stdout.println(out.toString(Jval.Jformat.plain));
        stdout.flush();
        try{ net.disconnect(); }catch(Throwable ignored){}
        System.exit(ok ? 0 : 1);
    }

    // ------------------------------------------------------------------ the script

    static boolean script(Engine engine, long deadline, double stay) throws Exception{
        boolean spammed = false, stepsDone = steps == null;
        int seen = 0;
        long lastWorldAt = 0;
        while(System.currentTimeMillis() < deadline){
            pump(engine);
            Thread.sleep(10);
            if(disconnected){
                notes.add("disconnected unexpectedly: " + disconnectNote);
                return false;
            }
            if(worldCount > seen){
                seen = worldCount;
                lastWorldAt = System.currentTimeMillis();
            }
            int want = wantWorlds > 0 ? wantWorlds : (pick != null ? 2 : 1);
            if(worldCount >= want && (pick == null || redirects.asArray().size > 0)){
                if(spam && !spammed){
                    spammed = true;
                    spamActions();
                }
                if(!stepsDone && (!spam || spammed) && menuScriptDone() && System.currentTimeMillis() - lastWorldAt > 1000){
                    stepsDone = true;
                    if(!runSteps(engine, deadline)) return false;
                    lastWorldAt = System.currentTimeMillis();
                    seen = worldCount;
                }
                if(stepsDone && System.currentTimeMillis() - lastWorldAt > stay * 1000 && (!spam || spammed) && menuScriptDone()) return !disconnected;
            }
        }
        notes.add("timed out; worlds=" + worldCount + " redirects=" + redirects.asArray().size);
        return false;
    }

    static int menuSeq, menuMark;
    static final Jval reports = Jval.newArray();

    /** What this client's world holds right now: entity counts per group and units per type (to compare with the mirror's own world). */
    static Jval report(){
        Jval o = Jval.newObject();
        o.put("tick", (long)state.tick);
        o.put("wave", state.wave);
        o.add("groups", groupCounts());
        return o;
    }

    public static Jval groupCounts(){
        Jval g = Jval.newObject();
        g.put("unit", Groups.unit.size());
        g.put("bullet", Groups.bullet.size());
        g.put("build", Groups.build.size());
        g.put("all", Groups.all.size());
        g.put("draw", Groups.draw.size());
        g.put("sync", Groups.sync.size());
        g.put("player", Groups.player.size());
        Jval types = Jval.newObject();
        for(Unit u : Groups.unit){
            String key = u.team.name + ":" + u.type.name;
            types.put(key, types.has(key) ? types.get(key).asInt() + 1 : 1);
        }
        g.add("unit_types", types);
        return g;
    }

    /** Runs the --steps script: what a person does after joining (chat commands, menu buttons, waiting for a reload). */
    static boolean runSteps(Engine engine, long deadline) throws Exception{
        for(String step : steps.split("\\|")){
            String[] kv = step.split(":", 3);
            String arg = kv.length > 1 ? kv[1] : "";
            long end;
            switch(kv[0]){
                case "say" -> {
                    String text = step.substring(4);
                    notes.add("say: " + text);
                    Call.sendChatMessage(text);
                }
                case "sleep" -> {
                    end = System.currentTimeMillis() + (long)(Double.parseDouble(arg) * 1000);
                    while(System.currentTimeMillis() < end && !disconnected){
                        pump(engine);
                        Thread.sleep(10);
                    }
                }
                case "wait" -> {
                    int n = Integer.parseInt(arg);
                    end = Math.min(deadline, System.currentTimeMillis() + 30_000);
                    while(worldCount < n && System.currentTimeMillis() < end && !disconnected){
                        pump(engine);
                        Thread.sleep(10);
                    }
                    if(worldCount < n){
                        notes.add("step '" + step + "' timed out (worlds=" + worldCount + (disconnected ? ", disconnected" : "") + ")");
                        return false;
                    }
                }
                case "report" -> reports.add(report());
                case "hud" -> {
                    end = System.currentTimeMillis() + 15_000;
                    while(!lastHud.contains(arg) && System.currentTimeMillis() < end && !disconnected){
                        pump(engine);
                        Thread.sleep(10);
                    }
                    if(!lastHud.contains(arg)){
                        notes.add("step '" + step + "' timed out; last hud: " + lastHud.replace('\n', '/'));
                        return false;
                    }
                }
                case "menu" -> {
                    String title = arg;
                    int option = Integer.parseInt(kv[2]);
                    end = System.currentTimeMillis() + 10_000;
                    Jval found = null;
                    while(found == null && System.currentTimeMillis() < end && !disconnected){
                        pump(engine);
                        Thread.sleep(10);
                        synchronized(menuQueue){
                            for(Jval m : menuQueue) if(m.getInt("seq", 0) > menuMark && title.equals(m.getString("title", ""))) found = m;
                        }
                    }
                    if(found == null){
                        notes.add("step '" + step + "': no menu titled '" + title + "'");
                        return false;
                    }
                    Call.menuChoose(player, found.getInt("id", 0), option);
                }
                default -> throw new IllegalArgumentException("unknown step " + step);
            }
            if(kv[0].equals("say") || kv[0].equals("menu")) synchronized(menuQueue){ menuMark = menuSeq; }
            if(disconnected){
                notes.add("disconnected unexpectedly during '" + step + "': " + disconnectNote);
                return false;
            }
        }
        return true;
    }

    static boolean menuScriptDone(){
        return controlsPick == Integer.MIN_VALUE || pickedControls > 0;
    }

    static final Timekeeper syncTime = Timekeeper.ofMillis(66), planTime = Timekeeper.ofSeconds(0.5f), pingTime = Timekeeper.ofSeconds(1f);
    static int lastSent;
    static float timeoutLeft = 60 * 30;

    /**
     * One iteration of the client's game loop: posted tasks, the clock, and what {@code NetClient.update} / {@code sync} do for a
     * client that is not walking a unit (the real {@code sync} needs the input handler, which a headless client does not have):
     * the client snapshot, the ping, the plan snapshot, the "no entity snapshots for 20 s" timeout and the 30 s world-data timeout.
     */
    static void pump(Engine engine){
        engine.app.drainPosts();
        Time.update();
        long now = System.currentTimeMillis();
        if(now - lastPump < 16) return;
        float dt = Math.min((now - lastPump) / 16.67f, 5f);
        lastPump = now;
        try{
            if(!net.client()) return;
            if(state.isGame()){
                if(!netClient.isConnecting()){
                    if(syncTime.poll()){
                        Call.clientSnapshot(lastSent++, -1, true, player.x, player.y, 0f, 0f, 0f, 0f, 0f, 0f, null, false, false, false, false,
                            null, 0, null, camX, camY, 1920f / 4f, 1080f / 4f);
                    }
                    if(pingTime.poll()) Call.ping(Time.millis());
                    if(planTime.poll()) Call.clientPlanSnapshot(++player.lastPreviewPlanGroup, (mindustry.io.TypeIO.ClientBuildPlans)null);
                    Field f = NetClient.class.getDeclaredField("lastSnapshotTimestamp");
                    f.setAccessible(true);
                    long last = f.getLong(netClient);
                    if(last > 0 && Time.timeSinceMillis(last) > 20_000){
                        failDisconnect("timed out after not receiving entity snapshots for 20 s");
                    }
                    timeoutLeft = 60 * 30;
                }
            }else if(!netClient.isConnecting()){
                failDisconnect("not in a game and not connecting");
            }else{
                timeoutLeft -= dt;
                if(timeoutLeft < 0) failDisconnect("world data did not arrive in 30 s");
            }
        }catch(Throwable t){
            notes.add("client loop failed: " + t);
        }
    }

    static void failDisconnect(String why){
        Log.err("client would disconnect: @", why);
        disconnected = true;
        disconnectNote = why;
        notes.add("disconnect: " + why);
        expectedDisconnect = true;
        netClient.disconnectQuietly();
    }

    static void connect(String host, int port){
        worldLoaded = false;
        awaitWorld = true;
        timeoutLeft = 60 * 30;
        netClient.beginConnecting();
        net.connect(host, port, () -> {});
    }

    static void discover(Engine engine, int port) throws Exception{
        Jval hosts = Jval.newArray();
        boolean[] done = {false};
        net.discoverServers(h -> hosts.add(Jx.obj("name", h.name, "address", h.address, "port", h.port, "map", h.mapname, "wave", h.wave,
            "players", h.players, "version", h.version, "type", h.versionType, "mode", h.mode == null ? "" : h.mode.name())), () -> done[0] = true);
        long end = System.currentTimeMillis() + 5000;
        while(!done[0] && System.currentTimeMillis() < end){
            pump(engine);
            Thread.sleep(20);
        }
        out.add("discovered", hosts);
    }

    static void spamActions(){
        // Everything a spectator could try: ping the map, chat, command units, configure/rotate a building, place a block.
        notes.add("spam: sending actions");
        Call.pingLocation(player, 100f, 100f, "spam");
        Call.sendChatMessage("hello from a spectator");
        for(Building b : Groups.build){
            Call.tileConfig(player, b, 1);
            Call.rotateBlock(player, b, true);
            break;
        }
        Call.commandUnits(player, new int[]{0}, null, null, new arc.math.geom.Vec2(10, 10), false, false);
    }

    // ------------------------------------------------------------------ packet hooks

    static void hookPackets(){
        net.handleClient(MenuCallPacket.class, p -> {
            Jval options = Jval.newArray();
            for(String[] row : p.options){
                Jval r = Jval.newArray();
                for(String s : row) r.add(s == null ? "" : s);
                options.add(r);
            }
            synchronized(menuQueue){
                Jval rec = Jx.obj("id", p.menuId, "title", p.title, "message", p.message, "options", options, "seq", ++menuSeq);
                menus.add(rec);
                menuQueue.add(rec);
            }
            Log.info("menu '@' (@ rows)", p.title, p.options.length);
            if(p.title != null && p.title.equals("Episodes") && pick != null && pickedLobby == 0){
                int index = 0;
                for(String[] row : p.options){
                    for(String s : row){
                        if(s != null && Strings.stripColors(s).contains(pick)){
                            pickedLobby++;
                            Log.info("pressing option @ ('@')", index, s);
                            Call.menuChoose(player, p.menuId, index);
                            return;
                        }
                        index++;
                    }
                }
                notes.add("no episode button contains '" + pick + "'");
            }else if(p.title != null && p.title.equals("Replay controls") && controlsPick != Integer.MIN_VALUE && pickedControls == 0){
                pickedControls++;
                Call.menuChoose(player, p.menuId, controlsPick);
            }
        });
        net.handleClient(ConnectCallPacket.class, p -> {
            Log.info("redirect to @:@", p.ip, p.port);
            redirects.add(Jx.obj("ip", p.ip, "port", p.port));
            // NetClient.connect(ip, port): drop the connection and join the new server
            expectedDisconnect = true;
            netClient.disconnectQuietly();
            worldLoaded = false;
            awaitWorld = false;
            Core.app.post(() -> {
                try{
                    Thread.sleep(200);
                }catch(InterruptedException ignored){}
                hostNow = p.ip;
                portNow = p.port;
                Groups.clear();
                expectedDisconnect = false;
                connect(p.ip, p.port);
            });
        });
        net.handleClient(SetHudTextCallPacket.class, p -> hud(p.message));
        net.handleClient(SetHudTextReliableCallPacket.class, p -> hud(p.message));
        net.handleClient(LabelReliableCallPacket3.class, p -> labels++);
        net.handleClient(LabelCallPacket3.class, p -> labels++);
        net.handleClient(SetCameraPositionCallPacket.class, p -> {
            cameraPackets++;
            camX = p.x;
            camY = p.y;
        });
        net.handleClient(InfoToastCallPacket.class, p -> notes.add("toast: " + p.message));
        net.handleClient(SendMessageCallPacket.class, p -> notes.add("chat: " + p.message));
        net.handleClient(SendMessageCallPacket2.class, p -> notes.add("chat: " + p.message));
        net.handleClient(EntitySnapshotCallPacket.class, p -> {
            snapshots++;
            p.handleClient();
        });
        Events.on(EventType.WorldLoadEndEvent.class, e -> {});
    }

    /**
     * Replaces NetClient's WorldStream handler by the same two calls it makes ({@code NetworkIO.loadWorld}, then the private
     * {@code finishConnecting}) with the observation in between: the hash of exactly the world the server serialised. After
     * {@code finishConnecting} the client replays packets queued while it was loading (block and state snapshots from later
     * ticks), which would move the state on.
     */
    @SuppressWarnings("unchecked")
    static void hookWorldStream() throws Exception{
        Field f = Net.class.getDeclaredField("clientListeners");
        f.setAccessible(true);
        ObjectMap<Class<?>, arc.func.Cons<Object>> listeners = (ObjectMap<Class<?>, arc.func.Cons<Object>>)f.get(net);
        Method finish = NetClient.class.getDeclaredMethod("finishConnecting");
        finish.setAccessible(true);
        arc.func.Cons<Object> origDisconnect = listeners.get(Disconnect.class);
        listeners.put(Disconnect.class, o -> {
            if(!expectedDisconnect){
                disconnected = true;
                disconnectNote = "Disconnect event" + (o instanceof Disconnect d && d.reason != null ? " (" + d.reason + ")" : "");
            }
            if(origDisconnect != null) origDisconnect.get(o);
        });
        listeners.put(WorldStream.class, o -> {
            WorldStream data = (WorldStream)o;
            Log.info("Received world data: @", Strings.formatByteCount(data.stream.available()));
            NetworkIO.loadWorld(new java.util.zip.InflaterInputStream(data.stream));
            worldReceived();
            try{
                finish.invoke(netClient);
            }catch(ReflectiveOperationException e){
                throw new RuntimeException(e);
            }
        });
    }

    static String lastHud = "";

    static void hud(String text){
        lastHud = text;
        if(huds.asArray().size < 40) huds.add(text);
    }

    // ------------------------------------------------------------------ stubs

    /** Called by the {@link StubNetHook} once the world is in: record what was received. */
    static void worldReceived(){
        worldCount++;
        Jval w = Jx.obj("host", hostNow, "port", portNow, "map", state.map == null ? "" : state.map.name(), "tick", (long)state.tick,
            "wave", state.wave, "units", Groups.unit.size(), "buildings", Groups.build.size(), "player_team", player.team().name,
            "player_has_unit", !player.dead(), "my_id", player.id);
        StateHash.Result h = StateHash.compute();
        Jval parts = Jval.newObject();
        for(var e : h.parts){
            boolean skip = false;
            for(String s : SKIP_HASH_PARTS) if(s.equals(e.key)) skip = true;
            if(!skip) parts.put(e.key, e.value);
        }
        w.add("hash_parts", parts);
        worlds.add(w);

        worldLoaded = true;
        Log.info("world loaded from @:@ ('@', tick @)", hostNow, portNow, w.get("map").asString(), (long)state.tick);
    }

    static void installStubUi() throws Exception{
        Field uf = sun.misc.Unsafe.class.getDeclaredField("theUnsafe");
        uf.setAccessible(true);
        sun.misc.Unsafe unsafe = (sun.misc.Unsafe)uf.get(null);
        StubUi stub = (StubUi)unsafe.allocateInstance(StubUi.class);
        stub.loadfrag = (LoadingFragment)unsafe.allocateInstance(StubLoading.class);
        stub.chatfrag = (ChatFragment)unsafe.allocateInstance(StubChat.class);
        stub.join = (JoinDialog)unsafe.allocateInstance(StubJoin.class);
        mindustry.Vars.ui = stub;
    }

    public static class StubUi extends UI{
        @Override public void showErrorMessage(String text){ Log.err("ui error: @", text); notes.add("error: " + text); }
        @Override public void showException(String text, Throwable exc){ Log.err("ui exception: @", text, exc); notes.add("exception: " + text + " " + exc); }
        @Override public void showText(String titleText, String text){ notes.add("text: " + titleText + " / " + text); }
        @Override public void showText(String titleText, String text, int align){ notes.add("text: " + titleText + " / " + text); }
        @Override public void showSmall(String titleText, String text){ notes.add("small: " + titleText + " / " + text); }
        @Override public void showInfoToast(String info, float duration){}
        @Override public void showLabel(String info, int id, float duration, float worldx, float worldy, int flags){}
        @Override public void announce(String text){}
        @Override public void showInfo(String info){}
    }

    public static class StubLoading extends LoadingFragment{
        @Override public void show(){}
        @Override public void show(String text){}
        @Override public void hide(){}
        @Override public void setProgress(float progress){}
        @Override public void setProgress(arc.func.Floatp progress){}
        @Override public void snapProgress(){}
        @Override public void showProgressBar(){}
        @Override public boolean showingProgress(){ return false; }
        @Override public void setButton(Runnable listener){}
        @Override public void setText(String text){}
        @Override public boolean shown(){ return false; }
    }

    public static class StubChat extends ChatFragment{
        @Override public void clearMessages(){}
        @Override public void addMessage(String message){}
        @Override public boolean shown(){ return false; }
    }

    public static class StubJoin extends JoinDialog{
        @Override public void hide(){}
        @Override public void connect(String ip, int port){}
        @Override public void reconnect(){}
    }
}
