package mdb.worker.campaign;

import arc.struct.*;
import arc.util.serialization.*;
import mdb.worker.*;
import mindustry.content.*;
import mindustry.content.TechTree.*;
import mindustry.type.*;

import static mindustry.Vars.*;

/** Campaign RPC methods (docs/worker-rpc.md, "Campaign"). All of them require the worker to run with {@code --campaign}. */
public final class CampaignMethods{
    private CampaignMethods(){}

    private static void require(){
        if(!Campaign.enabled) throw RpcException.app("not_campaign", "the worker was not started with --campaign");
    }

    public static void register(Rpc rpc, Engine engine){
        rpc.register("campaign_start", p -> {
            require();
            long seed = p.integer("seed", 0);
            Planet planet = Planets.serpulo;
            String id = p.str("sector", null);
            Sector s = id != null ? CampaignJson.resolve(id) : planet.getLastSector();
            if(s == null) throw RpcException.app("unknown_sector", "planet has no sectors");
            if(Launch.gate(s) != null && !s.hasBase()) s = planet.getStartSector();
            long t0 = System.nanoTime();
            Campaign.Entered e = Campaign.enterSector(s, null, seed);
            engine.seed = seed;
            engine.modeName = "campaign";
            Jval r = entered(e);
            r.put("load_ms", (System.nanoTime() - t0) / 1_000_000.0);
            return r;
        });

        rpc.register("campaign_overview", p -> {
            require();
            return CampaignJson.overview();
        });

        rpc.register("sector_info", p -> {
            require();
            return CampaignJson.sectorInfo(CampaignJson.resolve(p.requireStr("sector")));
        });

        rpc.register("tech_tree", p -> {
            require();
            return CampaignJson.techTree(p.str("filter", "researchable"), p.str("node", null), (int)p.integer("limit", 40));
        });

        rpc.register("research", p -> {
            require();
            String name = p.requireStr("node");
            TechNode node = Research.find(name);
            if(node == null){
                throw RpcException.app("unknown_content", "'" + name + "' is not in the Serpulo tech tree" + CampaignJson.closest(Research.serpuloNodes().map(n -> n.content.name), name));
            }
            Research.Result res = Research.research(node);
            Jval spent = Jval.newObject();
            for(var e : res.spent) spent.put(e.key.name, e.value);
            Jval r = Jx.obj("node", node.content.name, "unlocked", res.unlocked);
            r.add("spent", spent);
            if(!res.unlocked){
                Jval left = Jval.newObject();
                for(int i = 0; i < node.requirements.length; i++){
                    int rem = node.requirements[i].amount - node.finishedRequirements[i].amount;
                    if(rem > 0) left.put(node.requirements[i].item.name, rem);
                }
                r.add("remaining", left);
            }else{
                Jval unlocks = Jval.newArray();
                for(TechNode k : node.children) if(Research.researchable(k)) unlocks.add(k.content.name);
                if(unlocks.asArray().size > 0) r.add("now_researchable", unlocks);
            }
            return r;
        });

        rpc.register("launch", p -> {
            require();
            Sector to = CampaignJson.resolve(p.requireStr("sector"));
            Sector from = p.has("from") ? CampaignJson.resolve(p.requireStr("from")) : null;
            ObjectIntMap<Item> items = null;
            Jval itemsJ = p.object("items");
            if(itemsJ != null){
                items = new ObjectIntMap<>();
                for(var e : itemsJ.asObject()){
                    Item item = content.item(e.key);
                    if(item == null) throw RpcException.app("invalid_loadout", "unknown item '" + e.key + "'");
                    if(!e.value.isNumber()) throw RpcException.invalidParams("items." + e.key + " must be a number");
                    items.put(item, e.value.asInt());
                }
            }
            Launch.Plan plan = Launch.plan(to, from, p.str("core", null), items);
            long seed = p.integer("seed", engine.seed);
            Campaign.Entered e = Launch.execute(plan, seed);
            Jval r = entered(e);
            if(plan.from != null){
                r.put("from", CampaignJson.sid(plan.from));
                r.put("core", plan.core.name);
                r.add("loadout", CampaignJson.items(plan.resources));
            }
            return r;
        });

        rpc.register("campaign_flush", p -> {
            require();
            engine.requireGame();
            Campaign.flush();
            return Jx.obj("sector", CampaignJson.sid(Campaign.currentSector()), "data_dir", engine.dataDir.absolutePath());
        });

        if(Boolean.getBoolean("mdb.debug.rpc")){
            // TEST-ONLY: capture the played sector now (the same call Logic.checkGameState makes).
            rpc.register("debug_capture", p -> {
                require();
                engine.requireGame();
                mindustry.core.Logic.sectorCapture();
                return Jx.obj("captured", CampaignJson.sid(Campaign.currentSector()));
            });
        }

        rpc.register("campaign_score", p -> {
            require();
            return CampaignJson.score();
        });
    }

    static Jval entered(Campaign.Entered e){
        Sector s = e.sector;
        Jval r = Jx.obj("sector", CampaignJson.sid(s), "id", s.id, "from_save", e.fromSave, "tick", (long)state.tick + Engine.tickOffset,
            "width", world.width(), "height", world.height(), "wave", state.wave, "win_wave", state.rules.winWave > 0 ? state.rules.winWave : null,
            "attack", state.rules.attackMode ? true : null);
        r.add("rules", CoreMethods.rulesSummary());
        return r;
    }
}
