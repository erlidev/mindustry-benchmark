package mdb.worker.observe;

import arc.math.geom.*;
import arc.struct.*;
import arc.util.serialization.*;
import mdb.worker.*;
import mindustry.ai.*;
import mindustry.ai.types.*;
import mindustry.entities.units.*;
import mindustry.game.*;
import mindustry.gen.*;
import mindustry.logic.*;
import mindustry.type.*;
import mindustry.world.*;
import mindustry.world.blocks.ConstructBlock.*;
import mindustry.world.blocks.logic.LogicBlock.*;
import mindustry.world.blocks.payloads.*;
import mindustry.world.blocks.power.*;
import mindustry.world.blocks.production.*;
import mindustry.world.blocks.storage.CoreBlock.*;

import static mindustry.Vars.*;

/** list_buildings, list_units, inspect, power_graphs, team_plans. */
final class Listing{
    private Listing(){}

    // ------------------------------------------------------------------ buildings

    static Jval buildingBrief(Building b, boolean full){
        Jval o = Jx.obj("block", b.block.name, "x", b.tileX(), "y", b.tileY(), "rot", b.block.rotate ? b.rotation : null, "hp", Common.hp(b));
        if(b instanceof ConstructBuild cb){
            o.put("building", cb.current.name);
            o.put("progress", Jx.r2(cb.progress));
        }
        if(full || b.block.hasPower == false && b.block.hasItems == false) {}
        Jval cfg = Common.config(b);
        if(cfg != null) o.add("cfg", cfg);
        if(full){
            o.put("health", Jx.r2(b.health));
            o.put("max_health", Jx.r2(b.maxHealth));
            if(!b.enabled) o.put("enabled", false);
            if(b.block.update) o.put("status", b.status().name());
            if(b.items != null && b.items.total() > 0) o.add("items", Common.items(b.items));
            if(b.liquids != null && b.liquids.currentAmount() > 0.01f){
                o.add("liquids", Jx.obj(b.liquids.current().name, Jx.r2(b.liquids.currentAmount())));
            }
            if(b.power != null){
                Jval pw = Jx.obj("satisfaction", Jx.r2(b.power.status));
                if(b.power.graph != null) pw.put("graph", b.power.graph.getID());
                if(b.power.links.size > 0) pw.put("links", b.power.links.size);
                o.add("power", pw);
            }
            if(b.block.size > 1) o.put("size", b.block.size);
            if(b instanceof LogicBuild lb) o.put("statements", lb.executor.instructions.length);
        }else{
            if(b.block.update && b.items != null && b.items.total() > 0 && !(b instanceof CoreBuild)) o.put("items", b.items.total());
        }
        return o;
    }

    static Jval listBuildings(Params p){
        Team team = Common.team(p);
        String blockName = p.str("block", null);
        Block blockFilter = null;
        if(blockName != null){
            try{
                blockFilter = Names.block(blockName);
            }catch(mdb.worker.actions.ActionError e){
                throw RpcException.app(e.code, e.getMessage());
            }
        }
        int[] rect = Common.rect(p, "rect");
        int[] near = Common.point(p, "near");
        double radius = p.has("radius") ? p.integer("radius", 0) : -1;
        if(near != null && radius < 0) radius = 10;
        String detail = p.str("detail", "brief");
        if(!Seq.with("brief", "full", "count").contains(detail)) throw RpcException.invalidParams("detail must be brief, full or count");
        int limit = Common.limit(p, 50, 500);
        int cursor = (int)p.integer("cursor", 0);
        String status = p.str("status", null);

        Seq<Building> list = new Seq<>();
        for(Building b : team.data().buildings){
            if(b.block.privileged) continue; // world processors are scenario scripting, not part of the agent's world
            if(blockFilter != null && b.block != blockFilter) continue;
            if(rect != null && (b.tileX() < rect[0] || b.tileY() < rect[1] || b.tileX() >= rect[0] + rect[2] || b.tileY() >= rect[1] + rect[3])) continue;
            if(near != null && Common.dist(b.tileX(), b.tileY(), near[0], near[1]) > radius) continue;
            if(status != null && !(b.block.update && b.status().name().equalsIgnoreCase(status))) continue;
            list.add(b);
        }
        final int[] nearF = near;
        list.sort((a, b) -> nearF != null
            ? Float.compare(Common.dist(a.tileX(), a.tileY(), nearF[0], nearF[1]), Common.dist(b.tileX(), b.tileY(), nearF[0], nearF[1]))
            : Integer.compare(a.tileY() * world.width() + a.tileX(), b.tileY() * world.width() + b.tileX()));
        if(detail.equals("count")){
            ObjectIntMap<String> counts = new ObjectIntMap<>();
            for(Building b : list) counts.increment(b.block.name, 0, 1);
            Seq<String> keys = new Seq<>();
            for(var e : counts) keys.add(e.key);
            keys.sort((a, b) -> Integer.compare(counts.get(b, 0), counts.get(a, 0)));
            Jval by = Jval.newObject();
            for(String k : keys) by.put(k, counts.get(k, 0));
            return Jx.obj("team", team.name, "total", list.size, "by_block", by);
        }
        int total = list.size;
        Jval items = Jval.newArray();
        int end = Math.min(total, cursor + limit);
        for(int i = Math.max(0, cursor); i < end; i++) items.add(buildingBrief(list.get(i), detail.equals("full")));
        return Jx.obj("team", team.name, "total", total, "buildings", items, "next", end < total ? end : null);
    }

    // ------------------------------------------------------------------ units

    static Jval unitJson(Unit u, boolean full, Team own){
        Jval o = Jx.obj("id", u.id, "type", u.type.name, "x", Common.t1(u.x / tilesize), "y", Common.t1(u.y / tilesize), "hp", Jx.r2(u.health / u.maxHealth),
            "team", u.team == own ? null : u.team.name);
        String ctrl = Common.controller(u);
        o.put("ctrl", ctrl);
        if(u.controller() instanceof CommandAI ai){
            o.put("cmd", ai.currentCommand().name);
            if(full){
                Jval st = Jval.newArray();
                for(UnitStance s : content.unitStances()) if(ai.hasStance(s)) st.add(s.name);
                if(st.asArray().size > 0) o.add("stances", st);
                if(ai.targetPos != null) o.add("target", Jx.obj("x", Common.t1(ai.targetPos.x / tilesize), "y", Common.t1(ai.targetPos.y / tilesize)));
            }
        }
        if(u.stack.amount > 0) o.add("carry", Jx.obj("item", u.item().name, "n", u.stack.amount));
        if(u.shield > 0) o.put("shield", Jx.r2(u.shield));
        if(u.isFlying()) o.put("air", true);
        if(full){
            o.put("health", Jx.r2(u.health));
            o.put("max_health", Jx.r2(u.maxHealth));
            if(u.plans().size > 0) o.put("plans", u.plans().size);
            if(u instanceof Payloadc pl && pl.payloads().size > 0){
                Jval a = Jval.newArray();
                for(var pay : pl.payloads()) a.add(pay instanceof UnitPayload up ? up.unit.type.name : pay.content().name);
                o.add("payload", a);
            }
            Jval se = Jval.newArray();
            for(var eff : content.statusEffects()) if(eff != mindustry.content.StatusEffects.none && u.hasEffect(eff)) se.add(eff.name);
            if(se.asArray().size > 0) o.add("status", se);
            o.put("rotation", Jx.r2(u.rotation));
        }
        return o;
    }

    static Jval listUnits(Params p){
        Team team = Common.team(p);
        boolean anyTeam = p.str("team", "").equals("all");
        String typeName = p.str("type", null);
        UnitType typeFilter = null;
        if(typeName != null){
            try{
                typeFilter = Names.unit(typeName);
            }catch(mdb.worker.actions.ActionError e){
                throw RpcException.app(e.code, e.getMessage());
            }
        }
        int[] rect = Common.rect(p, "rect");
        int[] near = Common.point(p, "near");
        double radius = p.has("radius") ? p.integer("radius", 0) : -1;
        if(near != null && radius < 0) radius = 10;
        String detail = p.str("detail", "brief");
        if(!Seq.with("brief", "full", "count").contains(detail)) throw RpcException.invalidParams("detail must be brief, full or count");
        int limit = Common.limit(p, 50, 500);
        int cursor = (int)p.integer("cursor", 0);
        IntSet ids = null;
        if(p.raw("ids") != null){
            ids = new IntSet();
            for(Jval v : p.raw("ids").asArray()) ids.add(v.asInt());
        }
        Team own = p.has("slot") ? team : state.rules.defaultTeam;
        Seq<Unit> list = new Seq<>();
        for(Unit u : Groups.unit){
            if(!anyTeam && u.team != team) continue;
            if(typeFilter != null && u.type != typeFilter) continue;
            if(ids != null && !ids.contains(u.id)) continue;
            float tx = u.x / tilesize, ty = u.y / tilesize;
            if(rect != null && (tx < rect[0] || ty < rect[1] || tx >= rect[0] + rect[2] || ty >= rect[1] + rect[3])) continue;
            if(near != null && Common.dist(tx, ty, near[0], near[1]) > radius) continue;
            list.add(u);
        }
        final int[] nearF = near;
        list.sort((a, b) -> nearF != null
            ? Float.compare(Common.dist(a.x / tilesize, a.y / tilesize, nearF[0], nearF[1]), Common.dist(b.x / tilesize, b.y / tilesize, nearF[0], nearF[1]))
            : Integer.compare(a.id, b.id));
        if(detail.equals("count")){
            ObjectIntMap<String> counts = new ObjectIntMap<>();
            for(Unit u : list) counts.increment(u.type.name, 0, 1);
            Jval by = Jval.newObject();
            Seq<String> keys = new Seq<>();
            for(var e : counts) keys.add(e.key);
            keys.sort((a, b) -> Integer.compare(counts.get(b, 0), counts.get(a, 0)));
            for(String k : keys) by.put(k, counts.get(k, 0));
            return Jx.obj("team", anyTeam ? "all" : team.name, "total", list.size, "by_type", by);
        }
        int total = list.size;
        Jval arr = Jval.newArray();
        int end = Math.min(total, cursor + limit);
        for(int i = Math.max(0, cursor); i < end; i++) arr.add(unitJson(list.get(i), detail.equals("full"), anyTeam ? Team.derelict : own));
        return Jx.obj("team", anyTeam ? "all" : team.name, "total", total, "units", arr, "next", end < total ? end : null);
    }

    // ------------------------------------------------------------------ inspect

    static Jval inspect(Params p){
        if(p.has("unit")){
            Unit u = Groups.unit.getByID((int)p.integer("unit", -1));
            if(u == null) throw RpcException.app("no_unit", "no unit with id " + p.integer("unit", -1));
            Jval o = unitJson(u, true, Team.derelict);
            o.put("size_hitbox", Jx.r2(u.hitSize / tilesize));
            o.put("speed", Jx.r2(u.speed() * 60f / tilesize));
            return o;
        }
        if(!p.has("x") || !p.has("y")) throw RpcException.invalidParams("give x and y (tile), or unit (id)");
        int x = (int)p.integer("x", 0), y = (int)p.integer("y", 0);
        Tile t = world.tile(x, y);
        if(t == null) throw RpcException.app("out_of_bounds", "(" + x + "," + y + ") is outside the map (" + world.width() + "x" + world.height() + ")");
        Jval o = Jx.obj("x", x, "y", y, "floor", t.floor().name, "overlay", t.overlay() == mindustry.content.Blocks.air ? null : t.overlay().name);
        Item drop = t.drop();
        if(drop != null) o.put("drop", drop.name);
        if(t.wallDrop() != null) o.put("wall_drop", t.wallDrop().name);
        if(t.floor().isDeep()) o.put("deep", true);
        else if(t.floor().isLiquid) o.put("shallow_liquid", true);
        if(!t.floor().placeableOn) o.put("unbuildable_floor", true);
        o.put("solid", t.solid());
        Building b = t.build;
        if(b == null){
            if(t.block() != mindustry.content.Blocks.air) o.put("block", t.block().isStatic() ? "wall" : t.block().name);
            return o;
        }
        o.put("origin", Jx.obj("x", b.tileX(), "y", b.tileY()));
        o.add("building", buildingBrief(b, true));
        o.put("team", b.team.name);
        Jval sense = Jval.newObject();
        for(LAccess a : LAccess.senseable){
            if(a.isObj || a.params.length > 0 && !a.params[0].equals("to")) continue;
            if(a == LAccess.x || a == LAccess.y || a == LAccess.health || a == LAccess.maxHealth || a == LAccess.team || a == LAccess.id || a == LAccess.name
                || a == LAccess.type || a == LAccess.size || a == LAccess.rotation || a == LAccess.dead || a == LAccess.solid) continue;
            double v;
            try{
                v = b.sense(a);
            }catch(Throwable ex){
                continue;
            }
            if(Double.isNaN(v) || v == 0) continue;
            sense.put(a.name(), Jx.r2(v));
        }
        if(sense.asObject().size > 0) o.add("sense", sense);
        // type-specific extras
        if(b instanceof Drill.DrillBuild d){
            if(d.dominantItem != null) o.add("drill", Jx.obj("item", d.dominantItem.name, "ore_tiles", d.dominantItems, "warmup", Jx.r2(d.warmup)));
            else o.add("drill", Jx.obj("item", null, "ore_tiles", 0));
        }
        if(b instanceof ConstructBuild cb){
            o.add("construct", Jx.obj("block", cb.current.name, "progress", Jx.r2(cb.progress), "deconstructing", cb.current == mindustry.content.Blocks.air ? null : (cb.wasConstructing ? null : true)));
        }
        if(b instanceof CoreBuild core){
            o.put("storage_capacity", core.storageCapacity);
        }
        if(b instanceof PowerNode.PowerNodeBuild){
            Jval links = Jval.newArray();
            for(int i = 0; i < b.power.links.size; i++){
                int pos = b.power.links.get(i);
                links.add(Jx.arr(Point2.x(pos), Point2.y(pos)));
            }
            if(links.asArray().size > 0) o.add("links", links);
        }
        if(b instanceof LogicBuild lb){
            o.add("processor", Jx.obj("ipt", lb.ipt, "statements", lb.executor.instructions.length, "links", lb.links.size));
        }
        return o;
    }

    // ------------------------------------------------------------------ power

    static Jval powerGraphs(Params p){
        Team team = Common.team(p);
        boolean full = p.str("detail", "brief").equals("full");
        Seq<PowerGraph> graphs = new Seq<>();
        for(var u : Groups.powerGraph){
            PowerGraph g = u.graph();
            if(g == null || g.all.isEmpty()) continue;
            if(g.all.first().team != team) continue;
            graphs.add(g);
        }
        graphs.sort((a, b) -> Integer.compare(a.getID(), b.getID()));
        Jval arr = Jval.newArray();
        for(PowerGraph g : graphs) arr.add(graphJson(g, full));
        return Jx.obj("team", team.name, "graphs", arr);
    }

    static Jval graphJson(PowerGraph g, boolean full){
        float needed = g.getLastPowerNeeded() * 60f, produced = g.getLastPowerProduced() * 60f;
        Building first = g.all.first();
        Jval o = Jx.obj("id", g.getID(), "x", first.tileX(), "y", first.tileY(), "n", g.all.size,
            "produced", produced, "needed", needed, "balance", g.getPowerBalance() * 60f,
            "satisfaction", needed <= 0 ? 1.0 : Math.min(1.0, produced / needed),
            "stored", g.getLastPowerStored(), "capacity", g.getLastCapacity());
        o.add("producers", countBlocks(g.producers));
        o.add("consumers", countBlocks(g.consumers));
        if(g.batteries.size > 0) o.add("batteries", countBlocks(g.batteries));
        if(full){
            Jval members = Jval.newArray();
            for(Building b : g.all) members.add(Jx.obj("block", b.block.name, "x", b.tileX(), "y", b.tileY()));
            o.add("members", members);
        }
        return o;
    }

    static Jval countBlocks(Seq<Building> list){
        ObjectIntMap<String> counts = new ObjectIntMap<>();
        for(Building b : list) counts.increment(b.block.name, 0, 1);
        Seq<String> keys = new Seq<>();
        for(var e : counts) keys.add(e.key);
        keys.sort();
        Jval o = Jval.newObject();
        for(String k : keys) o.put(k, counts.get(k, 0));
        return o;
    }

    // ------------------------------------------------------------------ rebuild plans

    static Jval teamPlans(Params p){
        Team team = Common.team(p);
        int limit = Common.limit(p, 50, 500);
        int cursor = (int)p.integer("cursor", 0);
        var plans = team.data().plans;
        Jval arr = Jval.newArray();
        int end = Math.min(plans.size, cursor + limit);
        for(int i = Math.max(0, cursor); i < end; i++){
            var bp = plans.get(i);
            arr.add(Jx.obj("block", bp.block.name, "x", (int)bp.x, "y", (int)bp.y, "rot", bp.block.rotate ? (int)bp.rotation : null));
        }
        return Jx.obj("team", team.name, "total", plans.size, "plans", arr, "next", end < plans.size ? end : null,
            "note", plans.size > 0 && !state.rules.ghostBlocks ? "ghostBlocks is off; these are stale" : null);
    }
}
