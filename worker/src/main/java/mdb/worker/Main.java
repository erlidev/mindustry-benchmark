package mdb.worker;

import arc.files.*;
import arc.util.*;

import java.io.*;
import java.nio.charset.*;

/**
 * Engine worker entry point: {@code java -cp mdb-worker.jar:mindustry-server.jar:engine/dist/assets mdb.worker.Main
 * --data-dir DIR [--log-level info]}. Speaks newline-delimited JSON-RPC 2.0 on stdin/stdout; all logging goes to stderr.
 */
public class Main{
    public static void main(String[] args) throws Exception{
        // Keep the real stdout for RPC only; anything else printed to System.out lands on stderr.
        PrintStream rpcOut = new PrintStream(new FileOutputStream(FileDescriptor.out), false, StandardCharsets.UTF_8);
        System.setOut(System.err);

        String dataDir = null;
        boolean campaign = false, renderWorker = false;
        Log.LogLevel level = Log.LogLevel.info;
        for(int i = 0; i < args.length; i++){
            switch(args[i]){
                case "--data-dir" -> dataDir = args[++i];
                case "--log-level" -> level = Log.LogLevel.valueOf(args[++i]);
                case "--campaign" -> campaign = true;
                case "--render" -> renderWorker = true; // screenshot worker: answers `render` (mdb.worker.render)
                default -> usage("unknown argument " + args[i]);
            }
        }
        if(dataDir == null) usage("--data-dir is required");

        Log.level = level;
        Log.useColors = false;
        Log.logger = (lvl, text) -> System.err.println("[" + lvl.name().toUpperCase() + "] " + Log.removeColors(text));

        Engine.campaignMode = campaign; // keep settings.bin and saves/ in the data directory (mdb.worker.campaign)
        Engine engine = new Engine(new Fi(new File(dataDir).getAbsoluteFile()));
        try{
            engine.boot();
        }catch(Throwable t){
            Log.err("worker failed to start: @", t.getMessage());
            Log.err(t);
            System.exit(3);
        }

        if(campaign) mdb.worker.campaign.Campaign.init(engine);

        Rpc rpc = new Rpc(rpcOut);
        mdb.worker.campaign.CampaignMethods.register(rpc, engine);
        CoreMethods.register(rpc, engine);
        GameplayMethods.register(rpc, engine);
        ContentMethods.register(rpc, engine);
        mdb.worker.render.RenderMethods.register(rpc, engine, renderWorker);
        if(Boolean.getBoolean("mdb.debug.rpc")) DebugMethods.register(rpc, engine); // TEST-ONLY, never set by the game API
        // Other modules register their methods here, e.g. PlayerMethods.register(rpc, engine);

        Log.info("worker ready (@ methods)", rpc.methodNames().size);
        try{
            rpc.serve(System.in);
        }finally{
            engine.shutdown();
        }
        System.exit(0);
    }

    private static void usage(String msg){
        System.err.println(msg);
        System.err.println("usage: mdb.worker.Main --data-dir DIR [--campaign] [--render] [--log-level debug|info|warn|err]");
        System.exit(2);
    }
}
