package mdb.worker;

import arc.math.geom.*;
import arc.struct.*;
import arc.util.serialization.*;
import mindustry.content.*;
import mindustry.entities.units.*;
import mindustry.game.*;
import mindustry.gen.*;
import mindustry.input.*;
import mindustry.type.*;
import mindustry.world.*;

import static mindustry.Vars.*;

/**
 * TEST-ONLY RPC methods used by the determinism suite ({@code engine/scripts/determinism_check.py}). They bypass all
 * gameplay rules (cost, range, validity) and mutate the world directly between ticks. They are registered only when the
 * worker is started with {@code -Dmdb.debug.rpc=true}; the game API service never sets it, so agents cannot reach them.
 *
 * <ul>
 * <li>{@code debug_scan {cx, cy, r}}: free-buildable tiles, overlays (ores) and static info in a window.</li>
 * <li>{@code debug_place {placements: [{block, x, y, rotation?, team?, config?}]}}: instant placement (no builder).</li>
 * <li>{@code debug_build {team?, unit?, x, y, plans: [{block, x, y, rotation?, config?}]}}: spawns a builder unit holding
 *     build plans, so real {@code ConstructBuild} construction runs.</li>
 * <li>{@code debug_spawn {unit, x, y, team?, count?}}: spawns units at tile coordinates (deterministic grid offsets).</li>
 * <li>{@code debug_command {team?, x, y, unit?}}: right-click style command of all matching units of a team to a tile
 *     (goes through {@code InputHandler.commandUnits} and so exercises ControlPathfinder and UnitGroup formations).</li>
 * <li>{@code debug_give {x, y, item, amount}} / {@code debug_core {team?, item, amount}}: items into a building / the core.</li>
 * </ul>
 * {@code config} is {@code {"item": name}}, {@code {"liquid": name}}, {@code {"int": n}}, {@code {"link": [x, y]}} (power node).
 */
public final class DebugMethods{
    private DebugMethods(){}

    public static void register(Rpc rpc, Engine engine){
        rpc.register("debug_scan", p -> {
            engine.requireGame();
            int cx = (int)p.integer("cx", world.width() / 2), cy = (int)p.integer("cy", world.height() / 2), r = (int)p.integer("r", 20);
            Jval out = Jval.newObject();
            Jval tiles = Jval.newArray();
            for(int y = Math.max(0, cy - r); y <= Math.min(world.height() - 1, cy + r); y++){
                for(int x = Math.max(0, cx - r); x <= Math.min(world.width() - 1, cx + r); x++){
                    Tile t = world.tile(x, y);
                    Jval e = Jval.newObject();
                    e.put("x", x);
                    e.put("y", y);
                    // free = a ground unit-free, buildable, empty tile
                    e.put("free", t.block() == Blocks.air && !t.floor().isDeep() && !t.floor().isLiquid && t.floor().placeableOn);
                    e.put("ore", t.overlay() == Blocks.air ? "" : t.overlay().name);
                    e.put("wall", t.block() != Blocks.air && t.build == null);
                    tiles.add(e);
                }
            }
            out.add("tiles", tiles);
            Jval spawns = Jval.newArray();
            for(Tile s : spawner.getSpawns()){
                Jval e = Jval.newObject();
                e.put("x", s.x);
                e.put("y", s.y);
                spawns.add(e);
            }
            out.add("spawns", spawns);
            return out;
        });

        rpc.register("debug_place", p -> {
            engine.requireGame();
            Jval list = p.raw("placements");
            if(list == null || !list.isArray()) throw RpcException.invalidParams("'placements' must be an array");
            int n = 0;
            for(Jval pl : list.asArray()){
                place(pl);
                n++;
            }
            Jval r = Jval.newObject();
            r.put("placed", n);
            return r;
        });

        rpc.register("debug_build", p -> {
            engine.requireGame();
            Team team = team(p.str("team", "sharded"));
            UnitType type = unitType(p.str("unit", "poly"));
            Unit u = type.spawn(team, (int)p.integer("x", 0) * tilesize, (int)p.integer("y", 0) * tilesize);
            u.controller(new mindustry.ai.types.BuilderAI());
            Jval plans = p.raw("plans");
            if(plans == null || !plans.isArray()) throw RpcException.invalidParams("'plans' must be an array");
            for(Jval pl : plans.asArray()){
                Block b = block(pl.get("block").asString());
                int rot = pl.has("rotation") ? pl.get("rotation").asInt() : 0;
                Object cfg = pl.has("config") ? config(pl.get("config")) : null;
                u.addBuild(new BuildPlan(pl.get("x").asInt(), pl.get("y").asInt(), rot, b, cfg));
            }
            Jval r = Jval.newObject();
            r.put("unit_id", u.id);
            return r;
        });

        rpc.register("debug_spawn", p -> {
            engine.requireGame();
            Team team = team(p.str("team", "sharded"));
            UnitType type = unitType(p.requireStr("unit"));
            int count = (int)p.integer("count", 1);
            float x = (float)p.integer("x", 0) * tilesize, y = (float)p.integer("y", 0) * tilesize;
            int side = (int)Math.ceil(Math.sqrt(count));
            Jval ids = Jval.newArray();
            for(int i = 0; i < count; i++){
                float ox = (i % side - side / 2f) * type.hitSize * 1.1f, oy = (i / side - side / 2f) * type.hitSize * 1.1f;
                ids.add(type.spawn(team, x + ox, y + oy).id);
            }
            Jval r = Jval.newObject();
            r.add("ids", ids);
            return r;
        });

        rpc.register("debug_command", p -> {
            engine.requireGame();
            Team team = team(p.str("team", "sharded"));
            String only = p.str("unit", null);
            IntSeq ids = new IntSeq();
            Seq<Unit> units = Groups.unit.copy(new Seq<>());
            units.sort((a, b) -> Integer.compare(a.id, b.id));
            for(Unit u : units){
                if(u.team == team && u.controller() instanceof mindustry.ai.types.CommandAI && (only == null || u.type.name.equals(only))) ids.add(u.id);
            }
            Player pl = Player.create();
            pl.team(team);
            pl.name = "dbg";
            InputHandler.commandUnits(pl, ids.toArray(), null, null,
                new Vec2((float)p.integer("x", 0) * tilesize, (float)p.integer("y", 0) * tilesize), p.bool("queue", false), true);
            Jval r = Jval.newObject();
            r.put("commanded", ids.size);
            return r;
        });

        rpc.register("debug_stats", p -> {
            engine.requireGame();
            Jval r = Jval.newObject();
            OrderedMap<String, Integer> units = new OrderedMap<>();
            for(Unit u : Groups.unit) units.put(u.team.name + ":" + u.type.name, units.get(u.team.name + ":" + u.type.name, 0) + 1);
            units.orderedKeys().sort();
            Jval ju = Jval.newObject();
            for(String k : units.orderedKeys()) ju.put(k, units.get(k));
            r.add("units", ju);
            Jval jb = Jval.newObject();
            for(Teams.TeamData td : state.teams.getActive()) jb.put(td.team.name, td.buildings.size);
            r.add("buildings", jb);
            r.put("bullets", Groups.bullet.size());
            r.put("last_id", mindustry.entities.EntityGroup.lastId);
            r.put("update_id", state.updateId);
            r.put("rts_ai_crux", Team.crux.rules().rtsAi);
            r.put("build_ai_crux", Team.crux.rules().buildAi);
            return r;
        });

        rpc.register("debug_heal_cores", p -> {
            engine.requireGame();
            Team team = team(p.str("team", "sharded"));
            for(Building core : team.data().cores) core.health = core.maxHealth;
            return Jval.newObject();
        });

        rpc.register("debug_units", p -> {
            engine.requireGame();
            Seq<Unit> units = Groups.unit.copy(new Seq<>());
            units.sort((a, b) -> Integer.compare(a.id, b.id));
            Jval arr = Jval.newArray();
            for(Unit u : units){
                Jval e = Jval.newObject();
                e.put("id", u.id);
                e.put("type", u.type.name);
                e.put("team", u.team.name);
                e.put("x", (double)u.x);
                e.put("y", (double)u.y);
                e.put("rot", (double)u.rotation);
                e.put("hp", (double)u.health);
                e.put("vx", (double)u.vel.x);
                e.put("vy", (double)u.vel.y);
                e.put("ai", u.controller().getClass().getSimpleName());
                arr.add(e);
            }
            return arr;
        });

        rpc.register("debug_bullets", p -> {
            engine.requireGame();
            Seq<Bullet> bullets = Groups.bullet.copy(new Seq<>());
            bullets.sort((a, b) -> Integer.compare(a.id, b.id));
            Jval arr = Jval.newArray();
            for(Bullet b : bullets){
                Jval e = Jval.newObject();
                e.put("id", b.id);
                e.put("type", b.type.toString());
                e.put("team", b.team.name);
                e.put("x", (double)b.x);
                e.put("y", (double)b.y);
                e.put("time", (double)b.time);
                e.put("owner", b.owner == null ? "" : b.owner.getClass().getSimpleName());
                arr.add(e);
            }
            return arr;
        });

        rpc.register("debug_give", p -> {
            engine.requireGame();
            Building b = world.build((int)p.integer("x", 0), (int)p.integer("y", 0));
            Item item = content.item(p.requireStr("item"));
            if(item == null) throw RpcException.invalidParams("unknown item");
            Jval r = Jval.newObject();
            r.put("given", b != null);
            if(b != null) b.handleStack(item, (int)p.integer("amount", 1), null);
            return r;
        });

        // Turret diagnostics: ammo, target, shooting, reload, health, power for every turret of a team (docs/scenarios.md, enemy combat).
        rpc.register("debug_turrets", p -> {
            engine.requireGame();
            Team team = p.str("team", "").isEmpty() ? null : team(p.str("team", ""));
            Jval arr = Jval.newArray();
            Seq<mindustry.world.blocks.defense.turrets.Turret.TurretBuild> list = new Seq<>();
            for(Building b : Groups.build){
                if(b instanceof mindustry.world.blocks.defense.turrets.Turret.TurretBuild tb && (team == null || b.team == team)) list.add(tb);
            }
            list.sort((a, b) -> Integer.compare(a.pos(), b.pos()));
            for(var tb : list){
                Jval e = Jval.newObject();
                e.put("block", tb.block.name);
                e.put("team", tb.team.name);
                e.put("x", tb.tileX());
                e.put("y", tb.tileY());
                e.put("hp", (double)tb.health);
                e.put("max_hp", (double)tb.maxHealth);
                e.put("cheating", tb.cheating());
                e.put("total_ammo", tb.totalAmmo);
                e.put("has_ammo", tb.hasAmmo());
                e.put("efficiency", (double)tb.efficiency);
                e.put("reload", (double)tb.reloadCounter);
                e.put("shooting", tb.isShooting());
                e.put("enabled", tb.enabled);
                e.put("valid", tb.isValid());
                e.put("active", tb.isActive());
                e.put("target", tb.target == null ? "" : tb.target.getClass().getSimpleName() + "@" + (int)(tb.target.getX() / tilesize) + "," + (int)(tb.target.getY() / tilesize));
                e.put("range", (double)tb.range() / tilesize);
                arr.add(e);
            }
            return arr;
        });

        rpc.register("debug_damage", p -> {
            engine.requireGame();
            Building b = world.build((int)p.integer("x", 0), (int)p.integer("y", 0));
            Jval r = Jval.newObject();
            r.put("hit", b != null);
            if(b != null) b.damage((float)p.integer("amount", 1));
            return r;
        });

        rpc.register("debug_building", p -> {
            engine.requireGame();
            Building b = world.build((int)p.integer("x", 0), (int)p.integer("y", 0));
            Jval r = Jval.newObject();
            if(b == null) return r;
            r.put("block", b.block.name);
            r.put("team", b.team.name);
            r.put("hp", (double)b.health);
            r.put("max_hp", (double)b.maxHealth);
            return r;
        });

        rpc.register("debug_core", p -> {
            engine.requireGame();
            Team team = team(p.str("team", "sharded"));
            Item item = content.item(p.requireStr("item"));
            if(item == null) throw RpcException.invalidParams("unknown item");
            if(team.core() == null) throw RpcException.app("no_game", "team has no core");
            team.core().items.add(item, (int)p.integer("amount", 1));
            return Jval.newObject();
        });
    }

    private static void place(Jval pl){
        Block b = block(pl.get("block").asString());
        Tile t = world.tile(pl.get("x").asInt(), pl.get("y").asInt());
        if(t == null) throw RpcException.app("invalid_placement", "off the map");
        Team team = team(pl.has("team") ? pl.get("team").asString() : "sharded");
        int rot = pl.has("rotation") ? pl.get("rotation").asInt() : 0;
        if(!(pl.has("only_config") && pl.get("only_config").asBool())) t.setBlock(b, team, rot);
        if(pl.has("config") && t.build != null){
            t.build.configured(null, config(pl.get("config")));
        }
    }

    private static Object config(Jval c){
        if(c.has("item")) return content.item(c.get("item").asString());
        if(c.has("liquid")) return content.liquid(c.get("liquid").asString());
        if(c.has("int")) return c.get("int").asInt();
        if(c.has("link")){
            Jval l = c.get("link");
            return Point2.pack(l.asArray().get(0).asInt(), l.asArray().get(1).asInt());
        }
        throw RpcException.invalidParams("unsupported config " + c);
    }

    private static Block block(String name){
        Block b = content.block(name);
        if(b == null) throw RpcException.invalidParams("unknown block '" + name + "'");
        return b;
    }

    private static UnitType unitType(String name){
        UnitType t = content.unit(name);
        if(t == null) throw RpcException.invalidParams("unknown unit '" + name + "'");
        return t;
    }

    private static Team team(String name){
        for(Team t : Team.all){
            if(t.name.equals(name)) return t;
        }
        throw RpcException.invalidParams("unknown team '" + name + "'");
    }
}
