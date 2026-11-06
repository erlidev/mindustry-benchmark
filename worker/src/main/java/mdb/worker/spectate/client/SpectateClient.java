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

    static String pick, hashAfterLoad;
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
        out.put("ok", ok);
        stdout.println(out.toString(Jval.Jformat.plain));
        stdout.flush();
        try{ net.disconnect(); }catch(Throwable ignored){}
        System.exit(ok ? 0 : 1);
    }

    // ------------------------------------------------------------------ the script

    static boolean script(Engine engine, long deadline, double stay) throws Exception{
        boolean spammed = false;
        int seen = 0;
        long lastWorldAt = 0;
        while(System.currentTimeMillis() < deadline){
            pump(engine);
            Thread.sleep(10);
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
                if(System.currentTimeMillis() - lastWorldAt > stay * 1000 && (!spam || spammed) && menuScriptDone()) return true;
            }
        }
        notes.add("timed out; worlds=" + worldCount + " redirects=" + redirects.asArray().size);
        return false;
    }

    static boolean menuScriptDone(){
        return controlsPick == Integer.MIN_VALUE || pickedControls > 0;
    }

    static void pump(Engine engine){
        engine.app.drainPosts();
        Time.update();
    }

    static void connect(String host, int port){
        worldLoaded = false;
        awaitWorld = true;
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
            menus.add(Jx.obj("id", p.menuId, "title", p.title, "message", p.message, "options", options));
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
