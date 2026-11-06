package mdb.worker.observe;

import arc.util.serialization.*;
import mdb.worker.*;

import static mindustry.Vars.*;

/** Observation RPC methods; see docs/worker-rpc.md. */
public final class QueryMethods{
    private QueryMethods(){}

    public static void register(Rpc rpc, Engine engine){
        rpc.register("digest", p -> {
            engine.requireGame();
            return Digest.digest(p);
        });
        rpc.register("map_info", p -> {
            engine.requireGame();
            int cols = (int)p.integer("cols", 40);
            if(cols < 8 || cols > 128) throw RpcException.invalidParams("'cols' must be 8..128");
            return MapInfo.info(engine, cols, p.bool("overview", true));
        });
        rpc.register("observe_region", p -> {
            engine.requireGame();
            return Region.observe(p);
        });
        rpc.register("find_ores", p -> {
            engine.requireGame();
            return Region.findOres(p);
        });
        rpc.register("list_buildings", p -> {
            engine.requireGame();
            return Listing.listBuildings(p);
        });
        rpc.register("list_units", p -> {
            engine.requireGame();
            return Listing.listUnits(p);
        });
        rpc.register("inspect", p -> {
            engine.requireGame();
            return Listing.inspect(p);
        });
        rpc.register("power_graphs", p -> {
            engine.requireGame();
            return Listing.powerGraphs(p);
        });
        rpc.register("team_plans", p -> {
            engine.requireGame();
            return Listing.teamPlans(p);
        });
        rpc.register("wave_info", p -> {
            engine.requireGame();
            int n = (int)p.integer("n", 3);
            if(n < 1 || n > 50) throw RpcException.invalidParams("'n' must be 1..50");
            return Waves.info(n);
        });
        rpc.register("minimap", p -> {
            engine.requireGame();
            return MapInfo.minimap(p);
        });
    }
}
