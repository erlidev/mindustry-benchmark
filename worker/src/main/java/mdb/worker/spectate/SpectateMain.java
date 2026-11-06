package mdb.worker.spectate;

import arc.files.*;
import arc.util.*;

import java.io.*;
import java.nio.charset.*;

/**
 * Entry point of the spectating JVMs.
 * <pre>
 *   java -cp mdb-worker.jar:mindustry-server.jar:engine/dist/assets mdb.worker.spectate.SpectateMain lobby --runs-dir runs --data-dir runs/.spectate --port 6567
 *   java -cp ... mdb.worker.spectate.SpectateMain mirror --run-dir runs/EP --data-dir DIR --port 6568 [--speed 1] [--start-paused] [--status-file F]
 * </pre>
 * Machine-readable events ({@code {"event":"ready",...}}) go to the real stdout, one JSON object per line; logs go to stderr.
 * A mirror started with {@code --watch-stdin} reads control commands from stdin ({@code {"cmd":"speed","value":2}},
 * {@code {"cmd":"pause"}}, {@code {"cmd":"live"}}, {@code {"cmd":"seek","tick":N}}, {@code {"cmd":"seek_turn","turn":N}}, {@code {"cmd":"quit"}}) and exits when stdin closes.
 */
public class SpectateMain{
    public static void main(String[] args) throws Exception{
        PrintStream out = new PrintStream(new FileOutputStream(FileDescriptor.out), false, StandardCharsets.UTF_8);
        System.setOut(System.err);
        Log.level = Log.LogLevel.info;
        Log.useColors = false;
        if(Boolean.getBoolean("mdb.spectate.debug")) Log.level = Log.LogLevel.debug;
        Log.logger = (lvl, text) -> System.err.println("[" + lvl.name().toUpperCase() + "] " + Log.removeColors(text));

        if(args.length == 0) usage("missing mode (lobby|mirror)");
        String mode = args[0];
        java.util.Map<String, String> o = new java.util.HashMap<>();
        for(int i = 1; i < args.length; i++){
            if(!args[i].startsWith("--")) usage("unexpected argument " + args[i]);
            String k = args[i].substring(2);
            if(k.equals("start-paused") || k.equals("watch-stdin") || k.equals("exit-at-end")) o.put(k, "true");
            else if(i + 1 < args.length) o.put(k, args[++i]);
            else usage("missing value for --" + k);
        }
        int code;
        switch(mode){
            case "mirror" -> {
                String lobby = o.get("lobby");
                String speed = o.getOrDefault("speed", "1");
                Mirror m = new Mirror(new Fi(new File(req(o, "run-dir")).getAbsoluteFile()), new Fi(new File(req(o, "data-dir")).getAbsoluteFile()), Integer.parseInt(req(o, "port")),
                    speed.equals("max") ? 0 : Double.parseDouble(speed), o.containsKey("start-paused"), o.get("status-file"),
                    Double.parseDouble(o.getOrDefault("idle-exit", "30")), o.containsKey("watch-stdin"), out);
                m.exitAtEnd = o.containsKey("exit-at-end");
                m.start = o.getOrDefault("start", "begin");
                m.snapshotMs = Integer.parseInt(o.getOrDefault("snapshot-ms", "60"));
                m.seekBudget = Double.parseDouble(o.getOrDefault("seek-budget", "6"));
                if(lobby != null){
                    // set after construction: the HUD reads them when it is created
                    m.lobbyHost = lobby.substring(0, lobby.lastIndexOf(':'));
                    m.lobbyPort = Integer.parseInt(lobby.substring(lobby.lastIndexOf(':') + 1));
                }
                code = m.run();
            }
            case "lobby" -> {
                int port = Integer.parseInt(o.getOrDefault("port", "6567"));
                Lobby l = new Lobby(new Fi(new File(req(o, "runs-dir")).getAbsoluteFile()), new Fi(new File(req(o, "data-dir")).getAbsoluteFile()), port,
                    o.getOrDefault("public-host", Lobby.detectHost()), Integer.parseInt(o.getOrDefault("mirror-port-base", String.valueOf(port + 1))),
                    o.getOrDefault("mirror-xmx", "512m"), Double.parseDouble(o.getOrDefault("mirror-speed", "1")),
                    Double.parseDouble(o.getOrDefault("idle-exit", "30")), Double.parseDouble(o.getOrDefault("seek-budget", "6")),
                    o.getOrDefault("name", "Mindustry benchmark (spectate)"), out);
                code = l.run();
            }
            default -> {
                usage("unknown mode " + mode);
                code = 2;
            }
        }
        System.exit(code);
    }

    private static String req(java.util.Map<String, String> o, String k){
        String v = o.get(k);
        if(v == null) usage("--" + k + " is required");
        return v;
    }

    private static void usage(String msg){
        System.err.println(msg);
        System.err.println("usage: SpectateMain lobby --runs-dir D --data-dir D [--port 6567] [--public-host H] [--mirror-port-base P] [--mirror-xmx 512m] [--mirror-speed 1] [--idle-exit 30]");
        System.err.println("       SpectateMain mirror --run-dir D --data-dir D --port P [--speed 1|2|4|max] [--start-paused] [--status-file F] [--idle-exit S] [--start begin|live] [--snapshot-ms 60] [--seek-budget S] [--watch-stdin] [--lobby host:port]");
        System.exit(2);
    }
}
