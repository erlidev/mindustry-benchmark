package mdb.worker.render;

import arc.graphics.*;
import arc.struct.*;
import arc.util.*;
import arc.util.serialization.*;
import mdb.worker.*;
import mdb.worker.actions.*;
import mindustry.entities.units.*;
import mindustry.game.*;
import mindustry.type.*;
import mindustry.world.*;

import javax.imageio.*;
import java.awt.image.*;
import java.io.*;
import java.util.*;
import java.util.List;

import static mindustry.Vars.*;

/**
 * RPC methods of the render worker (docs/worker-rpc.md, "Render"). {@code render} draws a tile rectangle of the loaded
 * world to a PNG. It is read-only on the world, but it installs the client atlas into this JVM, so it is only available
 * in a worker started with {@code --render}; the live episode worker never answers it. {@code slot_plans} (any worker)
 * reads the slot's build queue.
 */
public final class RenderMethods{
    private RenderMethods(){}

    public static final int MAX_TILES = 64;
    /** Longest image side of the plot area; keeps images below what vision models downscale (~1568 px) and context-cheap. */
    public static final int MAX_PIXELS = 1280;

    public static void register(Rpc rpc, Engine engine, boolean renderEnabled){
        rpc.register("slot_plans", p -> {
            engine.requireGame();
            return slotPlans(p);
        });
        if(!renderEnabled) return;
        rpc.register("render", p -> {
            engine.requireGame();
            return render(p);
        });
    }

    /** The slot builder's queued build/break plans (not saved in snapshots). */
    private static Jval slotPlans(Params p){
        Jval out = Jval.newObject();
        Jval arr = Jval.newArray();
        var slot = GameplayMethods.players.require((int)p.integer("slot", 0));
        mindustry.gen.Unit u = slot.player.unit();
        var core = slot.team.core();
        if(core != null) out.add("core", Jx.obj("x", core.tileX(), "y", core.tileY()));
        if(u != null && u.isValid()){
            out.add("unit", Jx.obj("x", (int)(u.x / tilesize), "y", (int)(u.y / tilesize)));
            int n = 0;
            for(BuildPlan bp : u.plans()){
                if(n++ >= 400) break;
                Jval o = Jx.obj("x", bp.x, "y", bp.y, "rotation", bp.rotation);
                if(bp.breaking) o.put("breaking", true); else o.put("block", bp.block.name);
                arr.add(o);
            }
        }
        out.add("plans", arr);
        return out;
    }

    private static Jval msObj(SceneRenderer.Stats st){
        Jval o = Jval.newObject();
        for(var e : st.ms.entrySet()) o.put(e.getKey(), Jx.r2(e.getValue()));
        return o;
    }

    private static Jval render(Params p){
        long t0 = System.nanoTime();
        RenderSetup.init();
        long tSetup = System.nanoTime();

        int ww = world.width(), wh = world.height();
        int scale = (int)p.integer("scale", 16);
        if(scale < 4 || scale > 32) throw RpcException.invalidParams("'scale' must be 4..32 pixels per tile (8, 16 or 32 recommended)");
        int x = (int)p.integer("x", 0), y = (int)p.integer("y", 0);
        int w = (int)p.integer("w", 32), h = (int)p.integer("h", 32);
        if(w < 1 || h < 1) throw RpcException.invalidParams("'w' and 'h' must be at least 1 tile");
        if(w > MAX_TILES || h > MAX_TILES) throw RpcException.invalidParams("at most " + MAX_TILES + "x" + MAX_TILES + " tiles per screenshot; split the area");
        if(Math.max(w, h) * scale > MAX_PIXELS){
            throw RpcException.invalidParams("a " + w + "x" + h + " region at " + scale + " px per tile is over " + MAX_PIXELS + " px; use at most " + (MAX_PIXELS / scale) + " tiles per side at this scale, or a smaller scale");
        }
        List<String> notes = new ArrayList<>();
        int cx0 = Math.max(0, x), cy0 = Math.max(0, y), cx1 = Math.min(ww, x + w), cy1 = Math.min(wh, y + h);
        if(cx0 >= cx1 || cy0 >= cy1) throw RpcException.app("out_of_bounds", "region " + x + "," + y + " " + w + "x" + h + " is outside the " + ww + "x" + wh + " map");
        if(cx0 != x || cy0 != y || cx1 != x + w || cy1 != y + h) notes.add("clipped to the map: x " + cx0 + ".." + (cx1 - 1) + ", y " + cy0 + ".." + (cy1 - 1));
        x = cx0; y = cy0; w = cx1 - cx0; h = cy1 - cy0;

        Team viewer = state.rules.defaultTeam;
        if(p.has("team")){
            try{
                viewer = Names.team(p.requireStr("team"));
            }catch(ActionError e){
                throw RpcException.invalidParams(e.getMessage());
            }
        }

        // plans to show
        Highlights.Ctx ctx = new Highlights.Ctx();
        ctx.x0 = x; ctx.y0 = y; ctx.w = w; ctx.h = h; ctx.viewer = viewer;
        List<SceneRenderer.PlanDraw> planDraws = new ArrayList<>();
        Jval plans = p.raw("plans");
        if(plans != null && plans.isArray()){
            for(Jval pj : plans.asArray()){
                Highlights.PlanInfo pi = new Highlights.PlanInfo();
                pi.x = Jx.integer(pj, "x", 0);
                pi.y = Jx.integer(pj, "y", 0);
                pi.rotation = Jx.integer(pj, "rotation", 0);
                pi.breaking = Jx.bool(pj, "breaking", false);
                pi.pending = Jx.bool(pj, "pending", false);
                if(!pi.breaking){
                    try{
                        pi.block = Names.block(Jx.str(pj, "block", ""));
                    }catch(ActionError e){
                        continue;
                    }
                }else{
                    Tile t = world.tile(pi.x, pi.y);
                    pi.block = t == null ? mindustry.content.Blocks.air : t.block();
                }
                int half = pi.block.size / 2 + 1;
                if(pi.x + half < x || pi.x - half >= x + w || pi.y + half < y || pi.y - half >= y + h) continue;
                ctx.plans.add(pi);
                BuildPlan bp = new BuildPlan(pi.x, pi.y, pi.rotation, pi.block);
                bp.breaking = pi.breaking;
                planDraws.add(new SceneRenderer.PlanDraw(bp, pi.pending ? 0.45f : 0.7f));
            }
        }

        SceneRenderer.Stats stats = new SceneRenderer.Stats();
        SoftBatch batch = SceneRenderer.render(x, y, w, h, scale, viewer, planDraws, stats);
        long tScene = System.nanoTime();

        // highlights
        List<Annotate.Layer> layers = new ArrayList<>();
        Jval legend = Jval.newArray();
        Jval hl = p.raw("highlight");
        if(hl != null && hl.isArray()){
            int id = 0;
            for(Jval s : hl.asArray()){
                if(!s.isString()) continue;
                if(id >= Annotate.COLORS.length){
                    notes.add("at most " + Annotate.COLORS.length + " highlights; ignored '" + s.asString() + "'");
                    continue;
                }
                Annotate.Layer l = Highlights.resolve(s.asString(), ctx);
                if(l == null) continue;
                l.id = ++id;
                l.color = Annotate.COLORS[id - 1];
                layers.add(l);
                legend.add(Jx.obj("n", id, "color", Annotate.COLOR_NAMES[id - 1], "what", l.label, "count", l.markers.size()));
            }
        }
        notes.addAll(ctx.notes);

        Annotate.View view = new Annotate.View();
        view.x0 = x; view.y0 = y; view.w = w; view.h = h; view.s = scale;
        int grid = (int)p.integer("grid", 0);
        BufferedImage img = Annotate.compose(batch.pixels, view, layers, Math.max(0, Math.min(grid, 64)));
        long tAnn = System.nanoTime();

        byte[] png;
        try{
            ByteArrayOutputStream bos = new ByteArrayOutputStream(1 << 18);
            ImageIO.write(img, "png", bos);
            png = bos.toByteArray();
        }catch(IOException e){
            throw RpcException.app("internal_error", "png encode failed: " + e.getMessage());
        }
        long tEnd = System.nanoTime();

        Jval r = Jval.newObject();
        r.put("png", Base64.getEncoder().encodeToString(png));
        r.put("width", img.getWidth());
        r.put("height", img.getHeight());
        r.put("bytes", png.length);
        r.add("view", Jx.obj("x", x, "y", y, "w", w, "h", h, "scale", scale, "tick", (long)state.tick,
            "plot_left", Annotate.GUTTER_LEFT, "plot_top", 0, "plot_w", w * scale, "plot_h", h * scale));
        if(legend.asArray().size > 0) r.add("legend", legend);
        if(!notes.isEmpty()) r.add("notes", Jx.strs(new Seq<>(notes.toArray(new String[0]))));
        r.add("stats", Jx.obj("ms", msObj(stats), "blocks", stats.blocks, "units", stats.units, "bullets", stats.bullets, "sprites", batch.spritesDrawn, "skipped", batch.spritesSkipped, "atlas_regions", arc.Core.atlas.getRegions().size, "stone", String.valueOf(mindustry.content.Blocks.stone.region),
            "draw_errors", stats.drawErrors > 0 ? stats.drawErrors : null,
            "setup_ms", Jx.r2((tSetup - t0) / 1e6), "scene_ms", Jx.r2((tScene - tSetup) / 1e6), "overlay_ms", Jx.r2((tAnn - tScene) / 1e6), "png_ms", Jx.r2((tEnd - tAnn) / 1e6)));
        if(!stats.errorKinds.isEmpty()) r.add("draw_error_kinds", Jx.strs(new Seq<>(stats.errorKinds.toArray(new String[0]))));
        return r;
    }
}
