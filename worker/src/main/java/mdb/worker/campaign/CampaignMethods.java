package mdb.worker.campaign;

import arc.struct.*;
import arc.util.serialization.*;
import mdb.worker.*;
import mindustry.content.*;
import mindustry.content.TechTree.*;
import mindustry.type.*;
import mindustry.gen.*;
import mindustry.world.*;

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
            Campaign.settle();
            return CampaignJson.overview();
        });

        rpc.register("sector_info", p -> {
            require();
            Campaign.settle();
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

        // Manual mining with the player's unit (a human taps an ore tile; the game has no other way to get the first copper).
        rpc.register("mine", p -> {
            require();
            engine.requireGame();
            var slot = GameplayMethods.players.require((int)p.integer("slot", 0));
            Unit u = slot.player.unit();
            if(u == null || !u.isValid()) throw RpcException.app("unit_dead", "your builder is dead; wait for it to respawn");
            if(!p.has("x") || !p.has("y")){
                u.mineTile = null;
                return Jx.obj("mining", false);
            }
            int x = (int)p.integer("x", 0), y = (int)p.integer("y", 0);
            Tile t = world.tile(x, y);
            if(t == null) throw RpcException.app("out_of_bounds", "(" + x + "," + y + ") is outside the map");
            if(!u.canMine()) throw RpcException.app("not_permitted", u.type.name + " cannot mine");
            Item item = u.getMineResult(t);
            if(item == null){
                Item drop = t.block() == Blocks.air ? t.drop() : null;
                String why = drop != null && !u.canMine(drop) ? drop.name + " is too hard for " + u.type.name + " (mine tier " + u.type.mineTier + ", hardness " + drop.hardness + ")"
                    : t.block() != Blocks.air ? "there is a " + t.block().name + " on that tile" : "no ore on that tile";
                throw RpcException.app("not_mineable", "(" + x + "," + y + "): " + why + "; find_ores shows ore tiles");
            }
            float dist = u.dst(t.worldx(), t.worldy()) / tilesize;
            if(!u.within(t.worldx(), t.worldy(), u.type.mineRange)){
                throw RpcException.app("out_of_range", "(" + x + "," + y + ") is " + Jx.r2(dist) + " tiles away; mining reach is " + Jx.r2(u.type.mineRange / tilesize) + " tiles: move_unit closer first");
            }
            u.mineTile = t;
            float perItem = (50f + (u.type.mineHardnessScaling ? item.hardness * 15f : 15f)) / (u.type.mineSpeed * state.rules.unitMineSpeed(u.team()));
            return Jx.obj("mining", true, "item", item.name, "per_min", Jx.r2(3600f / perItem));
        });

        rpc.register("mine_status", p -> {
            if(!engine.hasGame()) return Jx.obj("mining", false);
            var slot = GameplayMethods.players.get((int)p.integer("slot", 0));
            Unit u = slot == null ? null : slot.player.unit();
            if(u == null || u.mineTile == null) return Jx.obj("mining", false);
            return Jx.obj("mining", true, "item", u.getMineResult(u.mineTile) == null ? null : u.getMineResult(u.mineTile).name, "x", u.mineTile.x, "y", u.mineTile.y);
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
                long in = p.integer("in", 0);
                if(in > 0){ //capture inside a later step (tests that a wait stops on it)
                    Campaign.debugCaptureTick = (long)state.tick + in;
                    return Jx.obj("capture_at", Campaign.debugCaptureTick);
                }
                mindustry.core.Logic.sectorCapture();
                return Jx.obj("captured", CampaignJson.sid(Campaign.currentSector()));
            });
        }

        if(Boolean.getBoolean("mdb.debug.rpc")){
            // TEST-ONLY: destroy the played sector's cores (sector loss).
            rpc.register("debug_lose", p -> {
                require();
                engine.requireGame();
                for(var core : state.rules.defaultTeam.cores().copy()) core.kill();
                return Jx.obj("cores_left", state.rules.defaultTeam.cores().size);
            });
        }

        rpc.register("campaign_score", p -> {
            require();
            Campaign.settle();
            Jval r = CampaignJson.score();
            Jval nodes = p.raw("nodes");
            if(nodes != null && nodes.isArray()){
                Jval u = Jval.newObject();
                for(Jval n : nodes.asArray()){
                    TechNode node = Research.find(n.asString());
                    u.put(n.asString(), node != null && node.content.unlockedHost());
                }
                r.add("nodes", u);
            }
            return r;
        });

        // unlocked / researchable names for the reference tools (lookup, list_content)
        rpc.register("tech_flags", p -> {
            require();
            Jval unlocked = Jval.newArray(), researchable = Jval.newArray();
            for(var type : new mindustry.ctype.ContentType[]{mindustry.ctype.ContentType.block, mindustry.ctype.ContentType.unit, mindustry.ctype.ContentType.item, mindustry.ctype.ContentType.liquid, mindustry.ctype.ContentType.sector}){
                for(mindustry.ctype.Content c : content.getBy(type)){
                    if(c instanceof mindustry.ctype.UnlockableContent u && u.unlockedHost()) unlocked.add(u.name);
                }
            }
            for(TechNode n : Research.serpuloNodes()){
                if(!n.content.unlockedHost() && Research.researchable(n)) researchable.add(n.content.name);
            }
            return Jx.obj("unlocked", unlocked, "researchable", researchable);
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
