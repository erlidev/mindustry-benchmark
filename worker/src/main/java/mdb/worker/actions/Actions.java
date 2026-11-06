package mdb.worker.actions;

import arc.*;
import arc.math.*;
import arc.math.geom.*;
import arc.struct.*;
import arc.util.*;
import arc.util.serialization.*;
import mdb.worker.*;
import mdb.worker.net.*;
import mdb.worker.net.PlayerManager.*;
import mindustry.ai.*;
import mindustry.ai.types.*;
import mindustry.content.*;
import mindustry.entities.units.*;
import mindustry.game.*;
import mindustry.game.EventType.*;
import mindustry.game.Schematic.*;
import mindustry.gen.*;
import mindustry.input.*;
import mindustry.net.*;
import mindustry.type.*;
import mindustry.world.*;
import mindustry.world.blocks.distribution.*;
import mindustry.world.blocks.logic.*;
import mindustry.world.blocks.logic.LogicBlock.*;
import mindustry.world.blocks.power.*;
import mindustry.world.blocks.storage.CoreBlock.*;

import static mindustry.Vars.*;

/**
 * Validates and applies agent actions as a slot's real {@link Player}. Each action type has one code path used by both
 * {@code validate_actions} (no world effect) and {@code apply_actions}: checks run first, then the effect happens only
 * when {@link Ctx#apply} is set. Engine handlers ({@code InputHandler.tileConfig} etc.) are called directly with
 * {@link ValidateException} caught, never through {@code Call.*} (spec "Player representation").
 */
public class Actions{
    private final PlayerManager players;
    private final MessageLog messages;
    private Schematics schematicsInstance;

    public Actions(PlayerManager players, MessageLog messages){
        this.players = players;
        this.messages = messages;
    }

    /** Per-batch state. */
    static final class Ctx{
        final Slot slot;
        final boolean apply;
        boolean strictRange, checkResources = true;
        float ux, uy;
        /** The stack the unit would carry after the transfers queued earlier in this batch (null = nothing). */
        Item carryItem;
        int carryAmount;
        /** Items earlier takes of this batch will remove, keyed by building position and item id. */
        final IntMap<ObjectIntMap<Item>> taken = new IntMap<>();
        final ObjectIntMap<Item> reserved = new ObjectIntMap<>();
        /** Footprint tile -> plan (block + origin) claimed by earlier actions of this batch. */
        final IntMap<BuildPlan> claimed = new IntMap<>();
        Jval warnings;

        Ctx(Slot slot, boolean apply){
            this.slot = slot;
            this.apply = apply;
        }

        Unit unit(){
            return slot.player.unit();
        }

        Team team(){
            return slot.team;
        }

        void warn(String code, String msg){
            if(warnings == null) warnings = Jval.newArray();
            warnings.add(Jx.obj("code", code, "msg", msg));
        }
    }

    // ------------------------------------------------------------------ entry point

    /**
     * @param opts optional: {@code range: "warn"|"strict"} (build range check, default warn), {@code resources: "strict"|"off"},
     *             {@code assume: {x,y}} (tile position to assume the unit is at when the batch starts)
     */
    public Jval run(Slot slot, Jval actions, Jval opts, boolean apply){
        if(actions == null || !actions.isArray()) throw RpcException.invalidParams("'actions' must be an array of action objects");
        Ctx c = new Ctx(slot, apply);
        String range = Jx.str(opts, "range", "warn");
        if(!range.equals("warn") && !range.equals("strict")) throw RpcException.invalidParams("opts.range must be 'warn' or 'strict'");
        c.strictRange = range.equals("strict");
        String res = Jx.str(opts, "resources", "strict");
        if(!res.equals("strict") && !res.equals("off")) throw RpcException.invalidParams("opts.resources must be 'strict' or 'off'");
        c.checkResources = res.equals("strict");
        Unit u = slot.player.unit();
        if(u != null){
            c.ux = u.x;
            c.uy = u.y;
            if(u.stack.amount > 0){
                c.carryItem = u.item();
                c.carryAmount = u.stack.amount;
            }
        }
        if(Jx.has(opts, "assume")){
            int[] p = ConfigValues.point(opts.get("assume"));
            if(p == null) throw RpcException.invalidParams("opts.assume must be {x,y}");
            c.ux = p[0] * tilesize;
            c.uy = p[1] * tilesize;
        }

        Jval results = Jval.newArray();
        int ok = 0, bad = 0;
        int i = 0;
        for(Jval a : actions.asArray()){
            Jval r = Jval.newObject();
            r.put("i", i);
            c.warnings = null;
            try{
                if(a == null || !a.isObject()) throw new ActionError("invalid_params", "each action must be an object with a 'type'");
                Jval extra = execute(c, a);
                r.put("ok", true);
                if(apply) r.put("status", "applied");
                if(extra != null && extra.isObject()) for(var e : extra.asObject()) r.add(e.key, e.value);
                if(c.warnings != null) r.add("warnings", c.warnings);
                ok++;
            }catch(ActionError e){
                r.put("ok", false);
                if(apply) r.put("status", "dropped");
                r.put("code", e.code);
                r.put("msg", e.getMessage());
                for(var en : e.extra.asObject()) r.add(en.key, en.value);
                bad++;
            }catch(ValidateException e){
                r.put("ok", false);
                if(apply) r.put("status", "dropped");
                r.put("code", "not_permitted");
                r.put("msg", e.getMessage());
                bad++;
            }catch(RpcException e){
                throw e;
            }catch(RuntimeException e){
                Log.err("action " + i + " failed unexpectedly", e);
                r.put("ok", false);
                if(apply) r.put("status", "dropped");
                r.put("code", "internal_error");
                r.put("msg", e.getClass().getSimpleName() + ": " + e.getMessage());
                bad++;
            }
            results.add(r);
            i++;
        }
        Jval out = Jval.newObject();
        out.put("tick", (long)state.tick);
        out.put("ok", ok);
        out.put("failed", bad);
        out.add("results", results);
        return out;
    }

    private Jval execute(Ctx c, Jval a){
        String type = Jx.str(a, "type", null);
        if(type == null) throw new ActionError("invalid_params", "action has no 'type'");
        return switch(type){
            case "move_unit" -> moveUnit(c, a);
            case "build" -> build(c, a);
            case "build_line" -> buildLine(c, a);
            case "build_schematic" -> buildSchematic(c, a);
            case "deconstruct" -> deconstruct(c, a);
            case "cancel_plans" -> cancelPlans(c, a);
            case "rotate" -> rotate(c, a);
            case "configure" -> configure(c, a);
            case "command_units" -> commandUnits(c, a);
            case "set_stance" -> setStance(c, a);
            case "transfer_items" -> transferItems(c, a);
            case "team_chat" -> teamChat(c, a);
            case "ping" -> ping(c, a);
            case "clear_team_plans" -> clearTeamPlans(c, a);
            case "write_processor" -> writeProcessor(c, a);
            case "link_processor" -> linkProcessor(c, a);
            default -> {
                Seq<String> known = Seq.with("move_unit", "build", "build_line", "build_schematic", "deconstruct", "cancel_plans", "rotate",
                    "configure", "command_units", "set_stance", "transfer_items", "team_chat", "ping", "clear_team_plans", "write_processor", "link_processor");
                throw new ActionError("unknown_action", "unknown action type '" + type + "'; valid: " + String.join(", ", known)).with("valid", Jx.strs(known));
            }
        };
    }

    // ------------------------------------------------------------------ helpers

    private static int[] pt(Jval a, String key){
        Jval v = Jx.get(a, key);
        if(v == null) throw new ActionError("invalid_params", "missing '" + key + "' ({x,y})");
        return ConfigValues.requirePoint(v, "'" + key + "'");
    }

    /** Point from x,y fields on the action itself. */
    private static int[] xy(Jval a){
        if(!Jx.has(a, "x") || !Jx.has(a, "y")) throw new ActionError("invalid_params", "missing 'x' and 'y' (tile coordinates)");
        return new int[]{Jx.integer(a, "x", 0), Jx.integer(a, "y", 0)};
    }

    private static void inBounds(int x, int y){
        if(world.tile(x, y) == null){
            int cx = Mathf.clamp(x, 0, world.width() - 1), cy = Mathf.clamp(y, 0, world.height() - 1);
            throw new ActionError("out_of_bounds", "(" + x + "," + y + ") is outside the map (" + world.width() + "x" + world.height() + ")")
                .with("nearest", Jx.obj("x", cx, "y", cy));
        }
    }

    private static Unit requireUnit(Ctx c){
        Unit u = c.unit();
        if(u == null || !u.isValid()){
            throw new ActionError("unit_dead", "the builder unit is dead; it respawns from the core about 60 ticks after dying");
        }
        return u;
    }

    private Player player(Ctx c){
        return c.slot.player;
    }

    private static Building requireBuilding(Ctx c, int x, int y, boolean ours){
        inBounds(x, y);
        Building b = world.build(x, y);
        if(b == null) throw new ActionError("no_building", "no building at (" + x + "," + y + ")");
        if(ours && b.team != c.team()) throw new ActionError("not_yours", "building at (" + x + "," + y + ") belongs to team " + b.team.name);
        return b;
    }

    private static Jval pos(int x, int y){
        return Jx.obj("x", x, "y", y);
    }

    // ------------------------------------------------------------------ move_unit

    private Jval moveUnit(Ctx c, Jval a){
        if(!Jx.has(a, "x") || !Jx.has(a, "y")) throw new ActionError("invalid_params", "move_unit needs x and y (tiles)");
        double x = Jx.num(a, "x", 0), y = Jx.num(a, "y", 0);
        if(x < 0 || y < 0 || x > world.width() - 1 || y > world.height() - 1){
            throw new ActionError("out_of_bounds", "(" + x + "," + y + ") is outside the map (" + world.width() + "x" + world.height() + ")")
                .with("nearest", Jx.obj("x", Mathf.clamp((int)Math.round(x), 0, world.width() - 1), "y", Mathf.clamp((int)Math.round(y), 0, world.height() - 1)));
        }
        Unit u = requireUnit(c);
        float tx = (float)(x * tilesize), ty = (float)(y * tilesize);
        if(c.apply){
            c.slot.moveTarget.set(tx, ty);
            c.slot.moving = true;
        }
        float dist = Mathf.dst(c.ux, c.uy, tx, ty) / tilesize;
        c.ux = tx;
        c.uy = ty;
        return Jx.obj("dist", dist, "eta_ticks", Mathf.ceil(dist * tilesize / Math.max(u.speed(), 0.01f)));
    }

    // ------------------------------------------------------------------ build

    /** Block-level checks: banned, locked, hidden. */
    private static void checkBlock(Block b){
        if(state.rules.isBanned(b)) throw new ActionError("banned", b.name + " is banned in this scenario").with("block", b.name);
        if(!b.unlockedNowHost()) throw new ActionError("not_unlocked", b.name + " is not unlocked (research it first)").with("block", b.name);
        if(!b.isPlaceable() || b.isFloor() || b instanceof mindustry.world.blocks.ConstructBlock){
            throw new ActionError("not_buildable", b.name + " cannot be built here (hidden, sandbox-only or unsupported in this environment)").with("block", b.name);
        }
    }

    /** @return null when the plan can be queued; otherwise why not. On success the cost is reserved for this batch. */
    private ActionError planProblem(Ctx c, Block b, int x, int y, int rot, boolean reserve){
        try{
            checkBlock(b);
        }catch(ActionError e){
            return e;
        }
        Tile t = world.tile(x, y);
        if(t == null){
            return new ActionError("out_of_bounds", "(" + x + "," + y + ") is outside the map (" + world.width() + "x" + world.height() + ")");
        }
        PlaceCheck.Result r = PlaceCheck.diagnose(b, c.team(), x, y, rot);
        if(r != null){
            return new ActionError("invalid_placement", r.message).with("reason", r.reason).with("block", b.name).with("x", x).with("y", y);
        }
        // Earlier actions of this batch have queued plans that are not built yet, so the world cannot show the clash.
        int off = -(b.size - 1) / 2;
        for(int dx = 0; dx < b.size; dx++){
            for(int dy = 0; dy < b.size; dy++){
                BuildPlan other = c.claimed.get(Point2.pack(x + off + dx, y + off + dy));
                if(other != null && !(other.block == b && other.x == x && other.y == y && other.rotation == b.planRotation(rot))){
                    return new ActionError("invalid_placement", "overlaps the " + other.block.name + " plan at (" + other.x + "," + other.y + ") queued earlier in this batch")
                        .with("reason", "plan_overlap").with("block", b.name).with("x", x).with("y", y);
                }
            }
        }
        boolean infinite = state.rules.infiniteResources || c.team().rules().infiniteResources;
        boolean charge = c.checkResources && !infinite;
        if(charge){
            CoreBuild core = c.team().core();
            if(core == null) return new ActionError("insufficient_resources", "team has no core to take resources from");
            Jval need = Jval.newObject(), missing = Jval.newObject();
            boolean short_ = false;
            for(ItemStack s : b.requirements){
                int amt = Math.round(s.amount * state.rules.buildCostMultiplier);
                if(amt <= 0) continue;
                int have = core.items.get(s.item) - c.reserved.get(s.item, 0);
                need.put(s.item.name, amt);
                if(have < amt){
                    short_ = true;
                    missing.put(s.item.name, amt - Math.max(have, 0));
                }
            }
            if(short_){
                return new ActionError("insufficient_resources", b.name + " costs " + costString(need) + "; missing " + costString(missing))
                    .with("need", need).with("missing", missing);
            }
        }
        // range
        float range = state.rules.infiniteResources ? Float.MAX_VALUE : (c.unit() != null ? c.unit().type.buildRange : buildingRange);
        float wx = x * tilesize + b.offset, wy = y * tilesize + b.offset;
        float dst = Mathf.dst(c.ux, c.uy, wx, wy);
        String rangeWarning = null;
        if(dst > range){
            String msg = "(" + x + "," + y + ") is " + Mathf.round(dst / tilesize) + " tiles from the builder unit; build range is " + Mathf.round(range / tilesize)
                + " tiles. Use move_unit first (plans out of range wait in the queue until the unit is near)";
            if(c.strictRange){
                return new ActionError("out_of_range", msg).with("distance", Mathf.round(dst / tilesize)).with("range", Mathf.round(range / tilesize));
            }
            rangeWarning = msg;
        }
        if(reserve){
            if(charge) for(ItemStack s : b.requirements) c.reserved.increment(s.item, 0, Math.round(s.amount * state.rules.buildCostMultiplier));
            BuildPlan claim = new BuildPlan(x, y, rot, b);
            for(int dx = 0; dx < b.size; dx++) for(int dy = 0; dy < b.size; dy++) c.claimed.put(Point2.pack(x + off + dx, y + off + dy), claim);
            if(rangeWarning != null) c.warn("out_of_range", rangeWarning);
        }
        return null;
    }

    private static String costString(Jval items){
        StringBuilder sb = new StringBuilder();
        for(var e : items.asObject()){
            if(sb.length() > 0) sb.append(' ');
            sb.append(e.value.asInt()).append(' ').append(e.key);
        }
        return sb.toString();
    }

    private Object planConfig(Block b, Jval a, int x, int y){
        if(!Jx.has(a, "config")) return null;
        return ConfigValues.convert(b, a.get("config"), x, y);
    }

    private static int rotationOf(Jval a, int def){
        int r = Jx.integer(a, "rotation", def);
        if(r < 0 || r > 3) throw new ActionError("invalid_params", "rotation must be 0..3 (0=+x, 1=+y, 2=-x, 3=-y)");
        return r;
    }

    private Jval build(Ctx c, Jval a){
        Block b = Names.block(Jx.str(a, "block", null));
        int[] p = xy(a);
        int rot = rotationOf(a, 0);
        Unit u = requireUnit(c);
        if(!u.canBuild()) throw new ActionError("cannot_build", u.type.name + " cannot build");
        Object config = planConfig(b, a, p[0], p[1]);
        ActionError e = planProblem(c, b, p[0], p[1], rot, true);
        if(e != null) throw e;
        if(c.apply) u.addBuild(new BuildPlan(p[0], p[1], rot, b, config));
        return Jx.obj("n", 1);
    }

    /** Points along an axis-aligned line, as {x,y} int pairs (Placement.normalizeLine copies are pooled, so copy them). */
    private static Seq<int[]> linePoints(int x1, int y1, int x2, int y2){
        Seq<int[]> out = new Seq<>();
        for(Point2 p : Placement.normalizeLine(x1, y1, x2, y2)) out.add(new int[]{p.x, p.y});
        return out;
    }

    private Jval buildLine(Ctx c, Jval a){
        Block b = Names.block(Jx.str(a, "block", null));
        int[] from = pt(a, "from"), to = pt(a, "to");
        inBounds(from[0], from[1]);
        inBounds(to[0], to[1]);
        int dx = to[0] - from[0], dy = to[1] - from[1];
        int rot = Jx.has(a, "rotation") ? rotationOf(a, 0)
            : (dx == 0 && dy == 0 ? 0 : Math.abs(dx) > Math.abs(dy) ? (dx > 0 ? 0 : 2) : (dy > 0 ? 1 : 3));
        Unit u = requireUnit(c);
        if(!u.canBuild()) throw new ActionError("cannot_build", u.type.name + " cannot build");
        Seq<int[]> pts = linePoints(from[0], from[1], to[0], to[1]);
        Object config = Jx.has(a, "config") ? ConfigValues.convert(b, a.get("config"), from[0], from[1]) : null;
        boolean autoBridge = Jx.bool(a, "auto_bridge", true) && b instanceof Conveyor && Blocks.itemBridge.isPlaceable() && Blocks.itemBridge.unlockedNowHost();
        try{
            checkBlock(b);
        }catch(ActionError e){
            throw e;
        }

        int n = pts.size;
        ActionError[] problems = new ActionError[n];
        boolean[] placeable = new boolean[n];
        for(int i = 0; i < n; i++){
            int[] q = pts.get(i);
            problems[i] = lineProblem(c, b, q[0], q[1], rot, false);
            placeable[i] = problems[i] == null;
        }

        Seq<BuildPlan> plans = new Seq<>();
        Seq<Jval> skipped = new Seq<>();
        int bridges = 0;
        int bridgeRange = Blocks.itemBridge instanceof ItemBridge ib ? ib.range : 4;
        boolean[] asBridge = new boolean[n];
        Point2[] bridgeTo = new Point2[n];
        if(autoBridge){
            int i = 0, last = -1;
            while(i < n){
                if(placeable[i]){
                    last = i;
                    i++;
                    continue;
                }
                // blocked run starting at i: find the nearest placeable tile within bridge range of the last placeable one
                int j = i;
                while(j < n && !placeable[j]) j++;
                boolean sameAxis = pts.get(0)[0] == pts.get(n - 1)[0] || pts.get(0)[1] == pts.get(n - 1)[1];
                if(last >= 0 && j < n && j - last <= bridgeRange && sameAxis
                    && lineProblem(c, Blocks.itemBridge, pts.get(last)[0], pts.get(last)[1], 0, false) == null
                    && lineProblem(c, Blocks.itemBridge, pts.get(j)[0], pts.get(j)[1], 0, false) == null){
                    asBridge[last] = true;
                    asBridge[j] = true;
                    bridgeTo[last] = new Point2(pts.get(j)[0] - pts.get(last)[0], pts.get(j)[1] - pts.get(last)[1]);
                    for(int k = i; k < j; k++) problems[k] = null; // bridged over
                    bridges++;
                    for(int k = i; k < j; k++) placeable[k] = false;
                    last = j;
                    i = j + 1;
                    continue;
                }
                last = -1;
                i = j;
            }
        }

        int queued = 0;
        for(int i = 0; i < n; i++){
            int[] q = pts.get(i);
            if(asBridge[i]){
                ActionError e = lineProblem(c, Blocks.itemBridge, q[0], q[1], 0, true);
                if(e != null){
                    skipped.add(skipEntry(q, e));
                    continue;
                }
                plans.add(new BuildPlan(q[0], q[1], 0, Blocks.itemBridge, bridgeTo[i]));
                queued++;
            }else if(placeable[i]){
                ActionError e = lineProblem(c, b, q[0], q[1], rot, true);
                if(e != null){
                    skipped.add(skipEntry(q, e));
                    continue;
                }
                plans.add(new BuildPlan(q[0], q[1], rot, b, config));
                queued++;
            }else if(problems[i] != null){
                skipped.add(skipEntry(q, problems[i]));
            }
        }
        if(queued == 0){
            ActionError first = null;
            for(int i = 0; i < n && first == null; i++) first = problems[i];
            if(first == null && skipped.size > 0) first = new ActionError("invalid_placement", "no tile on the line can be built");
            ActionError err = new ActionError(first == null ? "invalid_placement" : first.code, "nothing can be built on the line: " + (first == null ? "unknown" : first.getMessage()));
            if(first != null) for(var en : first.extra.asObject()) err.extra.add(en.key, en.value);
            throw err;
        }
        if(c.apply) for(BuildPlan p : plans) u.addBuild(p);
        Jval r = Jx.obj("n", queued, "bridges", bridges > 0 ? bridges : null);
        if(skipped.size > 0){
            Jval arr = Jval.newArray();
            for(int i = 0; i < Math.min(skipped.size, 8); i++) arr.add(skipped.get(i));
            r.add("skipped", arr);
            r.put("skipped_n", skipped.size);
            c.warn("partial", skipped.size + " of " + n + " tiles skipped");
        }
        return r;
    }

    private ActionError lineProblem(Ctx c, Block b, int x, int y, int rot, boolean reserve){
        // Replacing a tile with the same block/rotation is not an error on a line: the engine skips completed plans.
        Tile t = world.tile(x, y);
        if(t != null && t.block() == b && t.team() == c.team() && t.build != null && (!b.rotate || t.build.rotation == rot)){
            return new ActionError("already_built", b.name + " already at (" + x + "," + y + ")").with("reason", "already_built").with("x", x).with("y", y);
        }
        return planProblem(c, b, x, y, rot, reserve);
    }

    private static Jval skipEntry(int[] q, ActionError e){
        return Jx.obj("x", q[0], "y", q[1], "code", e.code, "reason", Jx.str(e.extra, "reason", null), "msg", e.getMessage());
    }

    private Jval buildSchematic(Ctx c, Jval a){
        if(!state.rules.schematicsAllowed){
            throw new ActionError("schematics_disabled", "schematics are not allowed in this scenario (rules.schematicsAllowed=false)");
        }
        String data = Jx.str(a, "data", Jx.str(a, "base64", null));
        if(data == null) throw new ActionError("invalid_params", "missing 'data' (base64 schematic string as exported by the game)");
        int[] p = xy(a);
        int rot = rotationOf(a, 0);
        Schematic s;
        try{
            s = Schematics.readBase64(data);
        }catch(Throwable t){
            throw new ActionError("invalid_schematic", "could not read schematic: " + Strings.getSimpleMessage(t));
        }
        if(rot != 0) s = Schematics.rotate(s, rot);
        Unit u = requireUnit(c);
        if(!u.canBuild()) throw new ActionError("cannot_build", u.type.name + " cannot build");
        Seq<Stile> tiles = new Seq<>();
        for(Stile t : s.tiles){
            Stile copy = new Stile();
            copy.block = t.block;
            copy.x = t.x;
            copy.y = t.y;
            copy.rotation = t.rotation;
            copy.config = t.config;
            tiles.add(copy);
        }
        int w = s.width, h = s.height;
        tiles.sort(Structs.comparingInt(t -> -t.block.schematicPriority));
        Seq<BuildPlan> plans = new Seq<>();
        Seq<Jval> skipped = new Seq<>();
        for(Stile t : tiles){
            int x = t.x + p[0] - w / 2, y = t.y + p[1] - h / 2;
            ActionError e = planProblem(c, t.block, x, y, t.rotation, true);
            if(e != null){
                skipped.add(Jx.obj("x", x, "y", y, "block", t.block.name, "code", e.code, "reason", Jx.str(e.extra, "reason", null)));
                continue;
            }
            plans.add(new BuildPlan(x, y, t.rotation, t.block, t.config));
        }
        if(plans.isEmpty()){
            ActionError err = new ActionError("invalid_placement", "no block of the schematic can be placed at (" + p[0] + "," + p[1] + ")");
            if(skipped.size > 0) err.with("first_problem", skipped.first());
            throw err;
        }
        if(c.apply) for(BuildPlan bp : plans) u.addBuild(bp);
        Jval r = Jx.obj("n", plans.size, "size", Jx.arr(w, h));
        if(skipped.size > 0){
            Jval arr = Jval.newArray();
            for(int i = 0; i < Math.min(skipped.size, 8); i++) arr.add(skipped.get(i));
            r.add("skipped", arr);
            r.put("skipped_n", skipped.size);
            c.warn("partial", skipped.size + " of " + tiles.size + " blocks skipped");
        }
        return r;
    }

    // ------------------------------------------------------------------ deconstruct / cancel

    private Jval deconstruct(Ctx c, Jval a){
        int[] p = xy(a);
        int[] p2 = Jx.has(a, "x2") ? new int[]{Jx.integer(a, "x2", p[0]), Jx.integer(a, "y2", p[1])} : p;
        Unit u = requireUnit(c);
        inBounds(p[0], p[1]);
        inBounds(p2[0], p2[1]);
        IntSet seen = new IntSet();
        Seq<BuildPlan> plans = new Seq<>();
        ActionError last = null;
        for(int x = Math.min(p[0], p2[0]); x <= Math.max(p[0], p2[0]); x++){
            for(int y = Math.min(p[1], p2[1]); y <= Math.max(p[1], p2[1]); y++){
                Tile t = world.tile(x, y);
                if(t == null) continue;
                Tile origin = t.build != null ? t.build.tile : t;
                if(t.block() == Blocks.air) continue;
                if(!seen.add(origin.pos())) continue;
                if(!Build.validBreak(c.team(), origin.x, origin.y)){
                    String why = origin.team() != c.team() && origin.team() != Team.derelict ? "belongs to team " + origin.team().name
                        : !origin.block().canBreak(origin) ? origin.block().name + " cannot be deconstructed" : origin.block().name + " is not breakable";
                    last = new ActionError("invalid_deconstruct", "(" + origin.x + "," + origin.y + "): " + why).with("x", origin.x).with("y", origin.y);
                    continue;
                }
                plans.add(new BuildPlan(origin.x, origin.y));
            }
        }
        if(plans.isEmpty()){
            if(last != null) throw last;
            throw new ActionError("invalid_deconstruct", "nothing to deconstruct at (" + p[0] + "," + p[1] + ")" + (p == p2 ? "" : " .. (" + p2[0] + "," + p2[1] + ")"));
        }
        for(BuildPlan bp : plans){
            Block blk = bp.block;
            float wx = bp.x * tilesize + blk.offset, wy = bp.y * tilesize + blk.offset;
            float dst = Mathf.dst(c.ux, c.uy, wx, wy);
            float range = state.rules.infiniteResources ? Float.MAX_VALUE : u.type.buildRange;
            if(dst > range){
                String msg = "(" + bp.x + "," + bp.y + ") is " + Mathf.round(dst / tilesize) + " tiles away; build range is " + Mathf.round(range / tilesize);
                if(c.strictRange) throw new ActionError("out_of_range", msg);
                c.warn("out_of_range", msg);
                break;
            }
        }
        if(c.apply) for(BuildPlan bp : plans) u.addBuild(bp);
        return Jx.obj("n", plans.size);
    }

    private Jval cancelPlans(Ctx c, Jval a){
        Unit u = requireUnit(c);
        int removed = 0;
        if(!Jx.has(a, "x")){
            removed = u.plans().size;
            if(c.apply) u.clearBuilding();
        }else{
            int[] p = xy(a);
            int[] p2 = Jx.has(a, "x2") ? new int[]{Jx.integer(a, "x2", p[0]), Jx.integer(a, "y2", p[1])} : p;
            for(BuildPlan bp : new Seq<>(u.plans().toArray(BuildPlan.class))){
                int bx = bp.x, by = bp.y;
                if(bx >= Math.min(p[0], p2[0]) && bx <= Math.max(p[0], p2[0]) && by >= Math.min(p[1], p2[1]) && by <= Math.max(p[1], p2[1])){
                    removed++;
                    if(c.apply) u.plans().remove(bp);
                }
            }
        }
        return Jx.obj("n", removed);
    }

    // ------------------------------------------------------------------ rotate / configure

    private Jval rotate(Ctx c, Jval a){
        int[] p = xy(a);
        Building b = requireBuilding(c, p[0], p[1], true);
        if(!b.block.rotate) throw new ActionError("not_rotatable", b.block.name + " cannot be rotated");
        int steps;
        if(Jx.has(a, "rotation")){
            int target = rotationOf(a, 0);
            steps = Mathf.mod(target - b.rotation, 4);
            if(steps == 0) c.warn("noop", b.block.name + " already has rotation " + target);
        }else{
            steps = 1;
            String dir = Jx.str(a, "direction", "ccw");
            if(dir.equals("cw")) steps = 3;
            else if(!dir.equals("ccw")) throw new ActionError("invalid_params", "direction must be 'cw' or 'ccw' (or pass rotation 0..3)");
        }
        int finalRotation = Mathf.mod(b.rotation + steps, 4);
        if(c.apply){
            Player pl = player(c);
            try{
                if(steps == 3){
                    InputHandler.rotateBlock(pl, b, false);
                }else{
                    for(int i = 0; i < steps; i++) InputHandler.rotateBlock(pl, b, true);
                }
            }catch(ValidateException e){
                throw new ActionError("not_permitted", e.getMessage());
            }
        }
        return Jx.obj("rotation", finalRotation);
    }

    private Jval configure(Ctx c, Jval a){
        int[] p = xy(a);
        Building b = requireBuilding(c, p[0], p[1], true);
        if(b.block instanceof LogicBlock) throw new ActionError("invalid_config", "use write_processor / link_processor for processors");
        Object value = ConfigValues.convert(b.block, a.has("value") ? a.get("value") : null, b.tileX(), b.tileY());
        // Link validity: the engine silently ignores bad links, so check them.
        if(value instanceof Point2 rel){
            Tile target = world.tile(b.tileX() + rel.x, b.tileY() + rel.y);
            if(b.block instanceof ItemBridge ib){
                if(!ib.linkValid(b.tile, target)){
                    throw new ActionError("invalid_link", linkWhy(b, target) + "; " + ib.name + " links straight along x or y within " + ib.range + " tiles to another " + ib.name)
                        .with("range", ib.range);
                }
            }else if(b.block instanceof MassDriver md){
                if(target == null || !(target.build instanceof MassDriver.MassDriverBuild) || target.team() != b.team
                    || !b.within(target.build, md.range)){
                    throw new ActionError("invalid_link", "target must be a friendly " + md.name + " within " + (int)(md.range / tilesize) + " tiles");
                }
            }
        }else if(value instanceof Point2[] rels && b.block instanceof PowerNode pn){
            Seq<Jval> bad = new Seq<>();
            for(Point2 r : rels){
                Building other = world.build(b.tileX() + r.x, b.tileY() + r.y);
                if(other == null || !pn.linkValid(b, other, false)){
                    bad.add(Jx.obj("x", b.tileX() + r.x, "y", b.tileY() + r.y, "why", other == null ? "no building" : "out of laser range or not a power block"));
                }
            }
            if(rels.length > pn.maxNodes) throw new ActionError("invalid_link", pn.name + " supports at most " + pn.maxNodes + " links");
            if(bad.size > 0){
                throw new ActionError("invalid_link", bad.size + " power link target(s) invalid, e.g. (" + bad.first().getInt("x", 0) + "," + bad.first().getInt("y", 0) + "): " + bad.first().getString("why", ""))
                    .with("bad", Jx.arr(bad)).with("laser_range", pn.laserRange);
            }
        }else if(value instanceof Integer pos && b.block instanceof PowerNode pn){
            // The engine toggles on an integer position; a single target means "make sure it is linked".
            Building other = world.build(pos);
            if(other == null || !pn.linkValid(b, other)){
                throw new ActionError("invalid_link", "cannot link " + pn.name + " to " + (other == null ? "an empty tile" : other.block.name + " at (" + other.tileX() + "," + other.tileY() + ")")
                    + " (out of laser range " + pn.laserRange + " tiles, not a power block, or the other node is full); use a list of targets to replace all links")
                    .with("laser_range", pn.laserRange);
            }
            if(b.power.links.contains(pos)){
                c.warn("noop", "already linked");
                return null;
            }
        }else if(value instanceof Integer idx && b.block instanceof mindustry.world.blocks.units.UnitFactory uf && (idx < 0 || idx >= uf.plans.size)){
            throw new ActionError("invalid_config", uf.name + " plan index must be 0.." + (uf.plans.size - 1));
        }
        if(c.apply){
            try{
                InputHandler.tileConfig(player(c), b, value);
            }catch(ValidateException e){
                throw new ActionError("not_permitted", e.getMessage());
            }
        }
        return null;
    }

    private static String linkWhy(Building b, Tile target){
        if(target == null) return "target tile is outside the map";
        if(target.build == null) return "no building at (" + target.x + "," + target.y + ")";
        if(target.x != b.tileX() && target.y != b.tileY()) return "target is not in line (same x or same y)";
        return "target (" + target.x + "," + target.y + ") is not a valid link partner";
    }

    // ------------------------------------------------------------------ units

    private IntSeq unitIds(Jval a, String key){
        Jval v = Jx.get(a, key);
        if(v == null) v = Jx.get(a, "ids");
        if(v == null || !v.isArray()) throw new ActionError("invalid_params", "'" + key + "' must be an array of unit ids (see list_units)");
        IntSeq ids = new IntSeq();
        for(Jval e : v.asArray()){
            if(!e.isNumber()) throw new ActionError("invalid_params", "unit ids must be numbers");
            ids.add(e.asInt());
        }
        if(ids.size == 0) throw new ActionError("invalid_params", "'" + key + "' is empty");
        return ids;
    }

    /** Splits ids into commandable units (ours, CommandAI) and skipped entries. */
    private IntSeq commandable(Ctx c, IntSeq ids, Jval skipped){
        IntSeq ok = new IntSeq();
        for(int i = 0; i < ids.size; i++){
            Unit u = Groups.unit.getByID(ids.get(i));
            if(u == null) skipped.add(Jx.obj("id", ids.get(i), "why", "no such unit"));
            else if(u.team != c.team()) skipped.add(Jx.obj("id", ids.get(i), "why", "not your team"));
            else if(!(u.controller() instanceof CommandAI)) skipped.add(Jx.obj("id", ids.get(i), "why", "not commandable (" + (u.isPlayer() ? "player-controlled" : "no CommandAI") + ")"));
            else ok.add(ids.get(i));
        }
        return ok;
    }

    private Jval commandUnits(Ctx c, Jval a){
        IntSeq ids = unitIds(a, "units");
        Jval skipped = Jval.newArray();
        IntSeq ok = commandable(c, ids, skipped);
        UnitCommand command = Jx.has(a, "command") ? Names.command(Jx.str(a, "command", null)) : null;
        Jval target = Jx.get(a, "target");
        if(command == null && target == null) throw new ActionError("invalid_params", "give a 'command' (" + commandNames() + ") and/or a 'target' {x,y}|{unit:id}|{build:{x,y}}");
        Vec2 posTarget = null;
        Building buildTarget = null;
        Unit unitTarget = null;
        if(target != null){
            if(Jx.has(target, "unit")){
                unitTarget = Groups.unit.getByID(Jx.integer(target, "unit", -1));
                if(unitTarget == null) throw new ActionError("invalid_target", "no unit with id " + Jx.integer(target, "unit", -1));
            }else if(Jx.has(target, "build")){
                int[] bp = ConfigValues.requirePoint(target.get("build"), "target.build");
                buildTarget = requireBuilding(c, bp[0], bp[1], false);
            }else{
                int[] tp = ConfigValues.requirePoint(target, "target");
                inBounds(tp[0], tp[1]);
                posTarget = new Vec2(tp[0] * tilesize, tp[1] * tilesize);
            }
        }
        if(ok.size == 0){
            throw new ActionError("no_commandable_units", "none of the units can be commanded").with("skipped", skipped);
        }
        if(command != null){
            for(int i = 0; i < ok.size; i++){
                Unit u = Groups.unit.getByID(ok.get(i));
                if(!u.type.allowCommand(u, command)){
                    throw new ActionError("invalid_command", u.type.name + " (#" + u.id + ") cannot use command '" + command.name + "'; it supports: "
                        + commandNames(u.type.commands));
                }
            }
        }
        if(c.apply){
            try{
                int[] arr = ok.toArray();
                if(command != null) InputHandler.setUnitCommand(player(c), arr, command);
                if(target != null) InputHandler.commandUnits(player(c), arr, buildTarget, unitTarget, posTarget, Jx.bool(a, "queue", false), true);
            }catch(ValidateException e){
                throw new ActionError("not_permitted", e.getMessage());
            }
        }
        Jval r = Jx.obj("n", ok.size);
        if(skipped.asArray().size > 0) r.add("skipped", skipped);
        return r;
    }

    private static String commandNames(Seq<UnitCommand> cmds){
        Seq<String> out = new Seq<>();
        for(UnitCommand cm : cmds) out.add(cm.name);
        return String.join(", ", out);
    }

    private static String commandNames(){
        Seq<String> out = new Seq<>();
        for(UnitCommand cm : content.unitCommands()) out.add(cm.name);
        return String.join(", ", out);
    }

    private Jval setStance(Ctx c, Jval a){
        IntSeq ids = unitIds(a, "units");
        Jval skipped = Jval.newArray();
        IntSeq ok = commandable(c, ids, skipped);
        UnitStance stance = Names.stance(Jx.str(a, "stance", null));
        boolean enable = Jx.bool(a, "enable", true);
        if(ok.size == 0) throw new ActionError("no_commandable_units", "none of the units can be commanded").with("skipped", skipped);
        if(stance != UnitStance.stop){
            for(int i = 0; i < ok.size; i++){
                Unit u = Groups.unit.getByID(ok.get(i));
                if(!u.type.allowStance(u, stance)){
                    throw new ActionError("invalid_stance", u.type.name + " (#" + u.id + ") cannot use stance '" + stance.name + "' with its current command");
                }
            }
        }
        if(c.apply){
            try{
                InputHandler.setUnitStance(player(c), ok.toArray(), stance, enable);
            }catch(ValidateException e){
                throw new ActionError("not_permitted", e.getMessage());
            }
        }
        Jval r = Jx.obj("n", ok.size);
        if(skipped.asArray().size > 0) r.add("skipped", skipped);
        return r;
    }

    // ------------------------------------------------------------------ items, chat, ping

    /**
     * Hand transfer with human costs (human parity): validated against the unit's capacity and stack as it will be after the
     * earlier transfers of the batch, and against the range from where the unit will be (a move_unit queued earlier counts).
     * Applying only queues it: {@link Transfers} runs it during the advance at the pace of itemDepositCooldown, waiting for the unit to arrive.
     */
    private Jval transferItems(Ctx c, Jval a){
        int[] p = xy(a);
        Building b = requireBuilding(c, p[0], p[1], true);
        Unit u = requireUnit(c);
        String mode = Jx.str(a, "mode", "take");
        float dst = Mathf.dst(c.ux, c.uy, b.x, b.y);
        if(dst > itemTransferRange){
            throw new ActionError("out_of_range", "building is " + Mathf.round(dst / tilesize) + " tiles away; item transfer range is " + (int)(itemTransferRange / tilesize) + " tiles (" + (int)itemTransferRange + " world units). Use move_unit first (a move queued before the transfer counts)")
                .with("distance", Mathf.round(dst / tilesize)).with("range", (int)(itemTransferRange / tilesize));
        }
        if(b.items == null) throw new ActionError("invalid_transfer", b.block.name + " holds no items");
        if(mode.equals("take")){
            Item item = Names.item(Jx.str(a, "item", null));
            int amount = Jx.integer(a, "amount", 0);
            if(amount <= 0) throw new ActionError("invalid_params", "amount must be a positive integer");
            ObjectIntMap<Item> already = c.taken.get(b.pos());
            int have = b.items.get(item) - (already == null ? 0 : already.get(item, 0));
            if(have <= 0) throw new ActionError("invalid_transfer", b.block.name + " has no " + item.name);
            int fit;
            if(c.carryItem != null && c.carryAmount > 0 && c.carryItem != item){
                fit = 0;
            }else{
                int have0 = c.carryItem == item ? c.carryAmount : 0;
                fit = Math.max(0, u.type.itemCapacity - have0);
            }
            if(fit <= 0){
                throw new ActionError("unit_full", "the unit already carries " + (c.carryAmount > 0 ? c.carryAmount + " " + c.carryItem.name : "a full stack")
                    + " and cannot take " + item.name + " (one item type, up to " + u.type.itemCapacity + "); give it away first")
                    .with("carrying", c.carryAmount > 0 ? c.carryItem.name : null);
            }
            int moved = Math.min(Math.min(fit, amount), have);
            if(c.apply){
                c.slot.transfers.addLast(new Transfers.Transfer(false, p[0], p[1], item, amount));
            }
            if(already == null) c.taken.put(b.pos(), already = new ObjectIntMap<>());
            already.increment(item, 0, moved);
            c.carryItem = item;
            c.carryAmount += moved;
            return Jx.obj("moved", moved, "item", item.name, "carrying", c.carryAmount);
        }else if(mode.equals("give")){
            if(c.carryAmount <= 0 || c.carryItem == null) throw new ActionError("invalid_transfer", "the unit will carry nothing; take items first (take and give can be queued in the same turn, in order)");
            if(!b.allowDeposit()) throw new ActionError("invalid_transfer", b.block.name + " does not accept deposits in this scenario (rules.onlyDepositCore)");
            int accepted = b.acceptStack(c.carryItem, c.carryAmount, u);
            if(accepted <= 0){
                throw new ActionError("invalid_transfer", b.block.name + " does not accept " + c.carryItem.name + " right now");
            }
            if(c.apply) c.slot.transfers.addLast(new Transfers.Transfer(true, p[0], p[1], null, 0));
            int moved = accepted;
            c.carryAmount -= moved;
            if(c.carryAmount <= 0) c.carryItem = null;
            return Jx.obj("moved", moved, "cooldown_ticks", Transfers.cooldownTicks(b));
        }
        throw new ActionError("invalid_params", "mode must be 'take' (building -> unit) or 'give' (unit -> building)");
    }

    private Jval teamChat(Ctx c, Jval a){
        String text = Jx.str(a, "text", null);
        if(text == null || text.isBlank()) throw new ActionError("invalid_params", "missing 'text'");
        if(text.length() > maxTextLength){
            throw new ActionError("text_too_long", "chat messages are at most " + maxTextLength + " characters (got " + text.length() + ")");
        }
        if(c.apply){
            String clean = text.replace("\n", " ");
            messages.add(c.slot, clean);
            Events.fire(new PlayerChatEvent(player(c), clean));
        }
        return null;
    }

    private Jval ping(Ctx c, Jval a){
        if(!Jx.has(a, "x") || !Jx.has(a, "y")) throw new ActionError("invalid_params", "ping needs x and y (tiles)");
        double x = Jx.num(a, "x", 0), y = Jx.num(a, "y", 0);
        String text = Jx.str(a, "text", null);
        if(text != null && text.length() > maxTextLength) throw new ActionError("text_too_long", "ping text is at most " + maxTextLength + " characters");
        if(c.apply){
            try{
                InputHandler.pingLocation(player(c), (float)(x * tilesize), (float)(y * tilesize), text);
            }catch(ValidateException e){
                throw new ActionError("not_permitted", e.getMessage());
            }
            messages.ping(c.slot, (int)Math.round(x), (int)Math.round(y), text);
        }
        return null;
    }

    private Jval clearTeamPlans(Ctx c, Jval a){
        Queue<Teams.BlockPlan> plans = c.team().data().plans;
        IntSeq positions = new IntSeq();
        if(Jx.has(a, "x")){
            int[] p = xy(a);
            int[] p2 = Jx.has(a, "x2") ? new int[]{Jx.integer(a, "x2", p[0]), Jx.integer(a, "y2", p[1])} : p;
            for(Teams.BlockPlan bp : plans){
                if(bp.x >= Math.min(p[0], p2[0]) && bp.x <= Math.max(p[0], p2[0]) && bp.y >= Math.min(p[1], p2[1]) && bp.y <= Math.max(p[1], p2[1])){
                    positions.add(Point2.pack(bp.x, bp.y));
                }
            }
        }else{
            for(Teams.BlockPlan bp : plans) positions.add(Point2.pack(bp.x, bp.y));
        }
        if(c.apply && positions.size > 0){
            try{
                InputHandler.deletePlans(player(c), positions.toArray());
            }catch(ValidateException e){
                throw new ActionError("not_permitted", e.getMessage());
            }
        }
        return Jx.obj("n", positions.size);
    }

    // ------------------------------------------------------------------ processors

    private LogicBuild requireProcessor(Ctx c, int x, int y){
        Building b = requireBuilding(c, x, y, true);
        if(!(b instanceof LogicBuild lb)) throw new ActionError("not_a_processor", b.block.name + " at (" + x + "," + y + ") is not a processor");
        if(lb.block.privileged) throw new ActionError("not_permitted", "world processors cannot be programmed by agents");
        return lb;
    }

    private Jval writeProcessor(Ctx c, Jval a){
        int[] p = xy(a);
        String code = Jx.str(a, "code", null);
        if(code == null) throw new ActionError("invalid_params", "missing 'code' (mlog source text)");
        LogicBuild lb = requireProcessor(c, p[0], p[1]);
        int ox = lb.tileX(), oy = lb.tileY();

        // Links: explicit list replaces the current links; otherwise keep them.
        Seq<LogicLink> links = new Seq<>();
        Jval linkWarnings = Jval.newArray();
        if(Jx.has(a, "links")){
            Seq<Building> targets = new Seq<>();
            for(Jval l : a.get("links").asArray()){
                int[] lp = ConfigValues.requirePoint(l, "each link");
                Building tb = world.build(lp[0], lp[1]);
                if(tb == null){
                    throw new ActionError("invalid_link", "no building at link target (" + lp[0] + "," + lp[1] + ")");
                }
                why(lb, tb, true);
                if(!targets.contains(tb)) targets.add(tb);
            }
            links = Mlog.makeLinks(targets, ox, oy);
        }else{
            for(LogicLink l : lb.links) links.add(new LogicLink(l.x - ox, l.y - oy, l.name, true));
        }
        Mlog.Validation v = Mlog.validate(code, links);
        if(!v.ok()){
            Jval first = v.errors.asArray().first();
            ActionError e = new ActionError("invalid_mlog", "line " + first.getInt("line", 0) + ": " + first.getString("msg", "")).with("errors", v.errors);
            if(v.warnings.asArray().size > 0) e.with("warnings", v.warnings);
            throw e;
        }
        if(v.warnings.asArray().size > 0){
            for(Jval w : v.warnings.asArray()) c.warn("noop", "line " + w.getInt("line", 0) + ": " + w.getString("msg", ""));
        }
        if(c.apply){
            try{
                InputHandler.tileConfig(player(c), lb, v.compressed);
            }catch(ValidateException e){
                throw new ActionError("not_permitted", e.getMessage());
            }
            if(!v.canonical.equals(lb.code)){
                throw new ActionError("apply_failed", "the engine did not accept the program (its parser replaced it with empty code)");
            }
        }
        return Jx.obj("statements", v.statements, "bytes", v.compressed.length, "links", links.size);
    }

    /** Throws when {@code target} cannot be linked to {@code lb}. */
    private static void why(LogicBuild lb, Building target, boolean throwIt){
        if(lb.validLink(target)) return;
        String why;
        if(target.team != lb.team) why = "belongs to team " + target.team.name;
        else if(target.block.privileged) why = "is a privileged block";
        else if(target instanceof mindustry.world.blocks.ConstructBlock.ConstructBuild) why = "is still under construction";
        else{
            float limit = lb.block instanceof LogicBlock l ? l.range + target.block.size * tilesize / 2f : 0;
            why = "is out of range (" + Mathf.round(lb.dst(target) / tilesize * 10) / 10f + " tiles; " + lb.block.name + " reaches " + Mathf.round(limit / tilesize * 10) / 10f + " tiles)";
        }
        throw new ActionError("invalid_link", target.block.name + " at (" + target.tileX() + "," + target.tileY() + ") " + why).with("x", target.tileX()).with("y", target.tileY());
    }

    private Jval linkProcessor(Ctx c, Jval a){
        int[] p = xy(a);
        LogicBuild lb = requireProcessor(c, p[0], p[1]);
        Seq<Building> add = new Seq<>(), remove = new Seq<>();
        Jval addJ = Jx.has(a, "add") ? a.get("add") : Jx.get(a, "targets");
        if(addJ != null){
            for(Jval l : addJ.asArray()){
                int[] lp = ConfigValues.requirePoint(l, "each link target");
                Building tb = requireBuilding(c, lp[0], lp[1], false);
                why(lb, tb, true);
                add.add(tb);
            }
        }
        if(Jx.has(a, "remove")){
            for(Jval l : a.get("remove").asArray()){
                int[] lp = ConfigValues.requirePoint(l, "each link target");
                remove.add(requireBuilding(c, lp[0], lp[1], false));
            }
        }
        if(add.isEmpty() && remove.isEmpty()) throw new ActionError("invalid_params", "give 'add' and/or 'remove' lists of {x,y} targets");
        int changed = 0;
        for(Building tb : add){
            boolean linked = lb.links.contains(l -> world.build(l.x, l.y) == tb);
            if(linked) continue;
            changed++;
            if(c.apply) tileConfigSafe(c, lb, tb.pos());
        }
        for(Building tb : remove){
            boolean linked = lb.links.contains(l -> world.build(l.x, l.y) == tb);
            if(!linked){
                c.warn("not_linked", "(" + tb.tileX() + "," + tb.tileY() + ") was not linked");
                continue;
            }
            changed++;
            if(c.apply) tileConfigSafe(c, lb, tb.pos());
        }
        return Jx.obj("changed", changed);
    }

    private void tileConfigSafe(Ctx c, Building b, Object value){
        try{
            InputHandler.tileConfig(player(c), b, value);
        }catch(ValidateException e){
            throw new ActionError("not_permitted", e.getMessage());
        }
    }
}
