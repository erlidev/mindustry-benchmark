package mdb.worker.render;

import arc.*;
import arc.graphics.*;
import arc.graphics.g2d.*;
import arc.math.*;
import arc.struct.*;
import arc.util.*;
import mindustry.content.*;
import mindustry.entities.*;
import mindustry.entities.units.*;
import mindustry.game.*;
import mindustry.gen.*;
import mindustry.graphics.*;
import mindustry.world.*;
import mindustry.world.blocks.environment.*;

import java.util.*;

import static mindustry.Vars.*;

/**
 * Draws a rectangle of the loaded world the way {@code Renderer.draw} does (floor, shadows, static walls, blocks, entities,
 * map darkness), with the game's own draw code, into a {@link SoftBatch}. Everything runs on the thread that owns the world.
 */
final class SceneRenderer{
    private SceneRenderer(){}

    /** Outcome counters for the caller. */
    static final class Stats{
        int blocks, units, bullets, drawErrors;
        final Set<String> errorKinds = new TreeSet<>();
        final java.util.Map<String, Double> ms = new java.util.LinkedHashMap<>();
        void time(String k, long t0){ ms.merge(k, (System.nanoTime() - t0) / 1e6, Double::sum); }
    }

    static SoftBatch render(int tx0, int ty0, int tw, int th, int scale, Team viewer, List<PlanDraw> plans, Stats stats){
        float k = scale / (float)tilesize;
        float ox = tx0 * tilesize - tilesize / 2f, oy = ty0 * tilesize - tilesize / 2f;
        SoftBatch batch = new SoftBatch(tw * scale, th * scale, ox, oy, k, 0x0d0d12);
        Batch prevBatch = Core.batch;
        Core.batch = batch;
        Core.camera.position.set(ox + tw * tilesize / 2f, oy + th * tilesize / 2f);
        Core.camera.width = tw * tilesize;
        Core.camera.height = th * tilesize;
        try{
            Draw.reset();
            long t0 = System.nanoTime();
            drawFloor(tx0, ty0, tw, th, stats);
            stats.time("floor", t0);
            Draw.sort(true);
            Draw.draw(Layer.block - 1f, () -> { long t = System.nanoTime(); drawShadows(batch, tx0, ty0, tw, th); stats.time("shadows", t); });
            Draw.draw(Layer.block - 0.09f, () -> { long t = System.nanoTime(); drawWalls(tx0, ty0, tw, th, stats); stats.time("walls", t); });
            t0 = System.nanoTime();
            drawBlocks(tx0, ty0, tw, th, viewer, stats);
            stats.time("blocks", t0);
            t0 = System.nanoTime();
            drawEntities(ox, oy, tw, th, stats);
            stats.time("entities", t0);
            for(PlanDraw p : plans) drawPlan(p, stats);
            Draw.draw(Layer.darkness, () -> { long t = System.nanoTime(); drawDarkness(batch); stats.time("darkness", t); });
            Draw.reset();
            t0 = System.nanoTime();
            Draw.flush();
            stats.time("flush_total", t0);
            Draw.sort(false);
        }finally{
            Core.batch = prevBatch;
        }
        return batch;
    }

    // ---------------------------------------------------------------- floor and walls (FloorRenderer.cacheChunkLayer)

    private static void drawFloor(int x0, int y0, int w, int h, Stats stats){
        int ax = Math.max(0, x0 - 1), ay = Math.max(0, y0 - 1), bx = Math.min(world.width() - 1, x0 + w), by = Math.min(world.height() - 1, y0 + h);
        for(CacheLayer layer : CacheLayer.all){
            if(layer == CacheLayer.walls) continue;
            for(int x = ax; x <= bx; x++){
                for(int y = ay; y <= by; y++){
                    Tile tile = world.tile(x, y);
                    if(tile == null) continue;
                    Floor floor = tile.floor();
                    try{
                        if(floor.cacheLayer == layer && (world.isAccessible(x, y) || tile.block().cacheLayer != CacheLayer.walls || !tile.block().fillsTile)){
                            floor.drawBase(tile);
                        }else if(floor.cacheLayer != layer){
                            floor.drawNonLayer(tile, layer);
                        }
                    }catch(Throwable t){
                        fail(stats, "floor " + floor.name, t);
                    }
                }
            }
        }
        Draw.reset();
    }

    private static void drawWalls(int x0, int y0, int w, int h, Stats stats){
        FloorRenderer.growSprites = true;
        int ax = Math.max(0, x0 - 1), ay = Math.max(0, y0 - 1), bx = Math.min(world.width() - 1, x0 + w), by = Math.min(world.height() - 1, y0 + h);
        for(int x = ax; x <= bx; x++){
            for(int y = ay; y <= by; y++){
                Tile tile = world.tile(x, y);
                if(tile == null) continue;
                if(tile.block().cacheLayer == CacheLayer.walls && !(tile.isDarkened() && tile.data >= 5)){
                    try{
                        tile.block().drawBase(tile);
                    }catch(Throwable t){
                        fail(stats, "wall " + tile.block().name, t);
                    }
                }
            }
        }
        FloorRenderer.growSprites = false;
        Draw.reset();
    }

    // ---------------------------------------------------------------- shadows and darkness (BlockRenderer)

    /** Per-tile shadow value, bilinearly filtered like the game's linear-filtered 1 px/tile shadow texture. */
    private static void drawShadows(SoftBatch batch, int x0, int y0, int w, int h){
        int ww = world.width(), wh = world.height();
        boolean[] shadow = new boolean[ww * wh];
        int ax = Math.max(0, x0 - 2), ay = Math.max(0, y0 - 2), bx = Math.min(ww - 1, x0 + w + 1), by = Math.min(wh - 1, y0 + h + 1);
        for(int x = ax; x <= bx; x++){
            for(int y = ay; y <= by; y++){
                Tile t = world.rawTile(x, y);
                shadow[y * ww + x] = t.block().displayShadow(t);
            }
        }
        final float a = BlockRenderer.shadowColor.a;
        batch.darken((wx, wy) -> {
            // tile centres are at integer tile coordinates; texture texel centres sit at +0.5
            float fx = wx / tilesize, fy = wy / tilesize;
            int ix = (int)Math.floor(fx), iy = (int)Math.floor(fy);
            float tx = fx - ix, ty = fy - iy;
            float v00 = at(shadow, ww, wh, ix, iy), v10 = at(shadow, ww, wh, ix + 1, iy), v01 = at(shadow, ww, wh, ix, iy + 1), v11 = at(shadow, ww, wh, ix + 1, iy + 1);
            return a * ((v00 * (1 - tx) + v10 * tx) * (1 - ty) + (v01 * (1 - tx) + v11 * tx) * ty);
        });
        Draw.reset();
    }

    private static float at(boolean[] s, int w, int h, int x, int y){
        if(x < 0 || y < 0 || x >= w || y >= h) return 0f;
        return s[y * w + x] ? 1f : 0f;
    }

    private static void drawDarkness(SoftBatch batch){
        int ww = world.width(), wh = world.height();
        float[] dark = new float[ww * wh];
        boolean any = false;
        for(int x = 0; x < ww; x++){
            for(int y = 0; y < wh; y++){
                float d = world.getDarkness(x, y);
                if(d > 0){
                    dark[y * ww + x] = 1f - Math.min((d + 0.5f) / 4f, 1f) ; // texture value r; alpha = 1 - r
                    any = true;
                }else{
                    dark[y * ww + x] = 1f;
                }
            }
        }
        if(!any) return;
        batch.darken((wx, wy) -> {
            float fx = wx / tilesize, fy = wy / tilesize;
            int ix = (int)Math.floor(fx), iy = (int)Math.floor(fy);
            float tx = fx - ix, ty = fy - iy;
            float v00 = dk(dark, ww, wh, ix, iy), v10 = dk(dark, ww, wh, ix + 1, iy), v01 = dk(dark, ww, wh, ix, iy + 1), v11 = dk(dark, ww, wh, ix + 1, iy + 1);
            float r = (v00 * (1 - tx) + v10 * tx) * (1 - ty) + (v01 * (1 - tx) + v11 * tx) * ty;
            return 1f - r;
        });
    }

    private static float dk(float[] d, int w, int h, int x, int y){
        x = Mathf.clamp(x, 0, w - 1);
        y = Mathf.clamp(y, 0, h - 1);
        return d[y * w + x];
    }

    // ---------------------------------------------------------------- buildings (BlockRenderer.drawBlocks / cacheChunk)

    private static void drawBlocks(int x0, int y0, int w, int h, Team viewer, Stats stats){
        int margin = 9; // blocks up to 16x16 hang over their origin tile
        int ax = Math.max(0, x0 - margin), ay = Math.max(0, y0 - margin), bx = Math.min(world.width() - 1, x0 + w + margin), by = Math.min(world.height() - 1, y0 + h + margin);
        IntSet seen = new IntSet();
        for(int x = ax; x <= bx; x++){
            for(int y = ay; y <= by; y++){
                Tile tile = world.rawTile(x, y);
                Block block = tile.block();
                if(block == Blocks.air || block.cacheLayer == CacheLayer.walls) continue;
                Building build = tile.build;
                if(build != null){
                    if(build.tile != tile || !seen.add(build.id)) continue;
                }
                stats.blocks++;
                try{
                    if(block.drawCached){
                        Draw.z(BuildingCacheLayer.layers[block.buildingCacheLayer.ordinal()]);
                        block.drawBaseCached(tile);
                        Draw.reset();
                    }
                    if(block.drawDynamic){
                        Draw.z(Layer.block);
                        block.drawBase(tile);
                        Draw.reset();
                        Draw.z(Layer.block);
                        if(block.customShadow){
                            Draw.z(Layer.block - 1);
                            block.drawShadow(tile);
                            Draw.z(Layer.block);
                        }
                    }
                    if(build != null){
                        if(build.damaged()){
                            Draw.z(Layer.blockCracks);
                            build.drawCracks();
                            Draw.z(Layer.block);
                        }
                        if(build.team != viewer && build.block.drawTeamOverlay){
                            build.drawTeam();
                            Draw.z(Layer.block);
                        }
                    }
                }catch(Throwable t){
                    fail(stats, "block " + block.name, t);
                }
                Draw.reset();
            }
        }
    }

    // ---------------------------------------------------------------- entities (Groups.draw)

    private static void drawEntities(float ox, float oy, int tw, int th, Stats stats){
        float pad = 12 * tilesize; // large units, ranges drawn around them
        float minX = ox - pad, minY = oy - pad, maxX = ox + tw * tilesize + pad, maxY = oy + th * tilesize + pad;
        Groups.draw.each(d -> {
            if(!(d instanceof Unit || d instanceof Bullet || d instanceof Puddle || d instanceof Fire || d instanceof Decal)) return;
            if(((Object)d) instanceof Posc p && (p.getX() < minX || p.getX() > maxX || p.getY() < minY || p.getY() > maxY)) return;
            try{
                if(d instanceof Unit) stats.units++;
                if(d instanceof Bullet) stats.bullets++;
                d.draw();
            }catch(Throwable t){
                fail(stats, d.getClass().getSimpleName(), t);
            }
            Draw.reset();
        });
    }

    // ---------------------------------------------------------------- build plans (what BuilderComp.drawPlan draws)

    static final class PlanDraw{
        final BuildPlan plan;
        final float alpha;

        PlanDraw(BuildPlan plan, float alpha){
            this.plan = plan;
            this.alpha = alpha;
        }
    }

    private static final Seq<BuildPlan> noPlans = new Seq<>();

    private static void drawPlan(PlanDraw pd, Stats stats){
        BuildPlan plan = pd.plan;
        Draw.reset();
        Draw.z(Layer.plans);
        try{
            plan.animScale = 1f;
            if(plan.breaking){
                Tile t = plan.tile();
                int size = t == null ? 1 : t.block().size;
                float tx = plan.drawx(), ty = plan.drawy();
                Draw.color(Pal.remove);
                Lines.stroke(1.5f);
                Lines.square(tx, ty, size * tilesize / 2f);
                Lines.line(tx - size * 4f, ty - size * 4f, tx + size * 4f, ty + size * 4f);
                Lines.line(tx - size * 4f, ty + size * 4f, tx + size * 4f, ty - size * 4f);
            }else{
                plan.block.drawPlan(plan, noPlans, true, pd.alpha);
            }
        }catch(Throwable t){
            fail(stats, "plan " + plan.block, t);
            // fall back to the block icon with the accent tint
            Draw.reset();
            Draw.z(Layer.plans);
            Draw.alpha(pd.alpha);
            Draw.rect(plan.block.fullIcon, plan.drawx(), plan.drawy(), plan.block.rotate ? plan.rotation * 90f : 0f);
        }
        Draw.reset();
    }

    private static void fail(Stats stats, String what, Throwable t){
        stats.drawErrors++;
        if(stats.errorKinds.size() < 12){
            StackTraceElement[] st = t.getStackTrace();
            stats.errorKinds.add(what + ": " + t + (st.length > 0 ? " @ " + st[0] : "") + (st.length > 1 ? " < " + st[1] : ""));
        }
        if(Log.level == Log.LogLevel.debug) Log.err("render: " + what, t);
        Draw.reset();
    }
}
